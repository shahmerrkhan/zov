"""Offline tests for the follow-up fixes: named timeout logs, the race's stray request,
and fast-first Write drafts. Fakes only, no network."""
import asyncio, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

from clicky.writing import fields as F

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))


class Logs(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, record): self.lines.append(record.getMessage())

LOGS = Logs()
logging.getLogger().addHandler(LOGS)
logging.getLogger().setLevel(logging.INFO)


class Limits:
    def __init__(self): self.limited = set()
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)


def read_any(reply):
    return F.CheckResult(F.GO) if reply == "ok" else None


# ---------- 1. timeouts and empty errors are named in the log
async def named_logs():
    LOGS.lines.clear()
    async def slow(): await asyncio.sleep(5)
    r = await F._single(slow, read_any, "fast-m", 0.1, Limits())
    check("a timeout gives no plan", r is None)
    check("timeout logged by name", any("fast-m failed: timed out after 0.1 s" in l for l in LOGS.lines), LOGS.lines)

    LOGS.lines.clear()
    async def blank(): raise RuntimeError()
    await F._single(blank, read_any, "fast-m", 1.0, Limits())
    check("an error with no message logged by its type", any(l.endswith("fast-m failed: RuntimeError") for l in LOGS.lines), LOGS.lines)

    LOGS.lines.clear()
    async def said(): raise RuntimeError("503 UNAVAILABLE")
    await F._single(said, read_any, "fast-m", 1.0, Limits())
    check("an error with a message keeps the message", any(l.endswith("fast-m failed: 503 UNAVAILABLE") for l in LOGS.lines), LOGS.lines)

    LOGS.lines.clear()
    r = await F._text_only(slow, [], True, "fast-m", 0.1, Limits())
    check("text-only timeout logged by name", r is None and any("(text only) failed: timed out after 0.1 s" in l for l in LOGS.lines), LOGS.lines)

    check("no blank 'failed: ' line anywhere", not any(l.rstrip().endswith("failed:") for l in LOGS.lines))
    check("describe_error: plain timeout without a number", F.describe_error(TimeoutError()) == "timed out")


# ---------- 2. the race never sends a third request (the deadline timer waking a hair early)
async def stray_request():
    real_wait = asyncio.wait
    async def early_wait(fs, timeout=None, return_when=asyncio.ALL_COMPLETED):
        # Every timed wait wakes 5 ms early, as the event loop sometimes does.
        return await real_wait(fs, timeout=None if timeout is None else max(0.0, timeout - 0.005), return_when=return_when)
    sent = []
    async def never():
        sent.append(time.monotonic()); await asyncio.sleep(5)
    asyncio.wait = early_wait
    LOGS.lines.clear()
    try:
        t0 = time.monotonic()
        r = await F._race(never, read_any, "fast-m", 0.3, 0.18, Limits())
        dt = time.monotonic() - t0
    finally:
        asyncio.wait = real_wait
    check("early wake-up: exactly 2 requests sent", len(sent) == 2, len(sent))
    check("early wake-up: 'sent again' logged once", sum("sent again" in l for l in LOGS.lines) == 1, LOGS.lines)
    check("early wake-up: the stage ends as a timeout at the deadline", r is None and 0.27 < dt < 0.4
          and any("no usable plan within 0.3 s" in l for l in LOGS.lines), f"{dt:.3f}s")

    # Normal timing still: request 2 at the second mark, plan from whichever answers.
    sent.clear()
    async def second_answers():
        n = len(sent); sent.append(n)
        await asyncio.sleep(5 if n == 0 else 0.02)
        return "ok"
    r = await F._race(second_answers, read_any, "fast-m", 0.3, 0.1, Limits())
    check("request 2 still sent at its mark and can win", r is not None and len(sent) == 2)

    # No room for a second request: one request, then the timeout.
    sent.clear()
    r = await F._race(never, read_any, "fast-m", 0.1, 0.2, Limits())
    check("no room for request 2: only one request", r is None and len(sent) == 1, len(sent))


# ---------- 3. Write drafts: fast, fast, strong (strong button unchanged)
async def draft_order():
    from google.genai import errors, types
    from clicky.llm import gemini as G
    from clicky.llm.gemini import GeminiReply
    from clicky.llm.model_router import ModelChoice, ModelRouter, RouterError
    from clicky.state import _answered_by_line

    busy = errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "x"}})

    class Script:
        CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
        def __init__(self, plan): self.plan = {k: list(v) for k, v in plan.items()}; self.calls = []
        async def stream_response(self, request, system_prompt, model, thinking_level):
            self.calls.append((model, time.monotonic()))
            kind, *args = self.plan[model].pop(0) if self.plan.get(model) else ("slow",)
            if kind == "slow":
                await asyncio.sleep(60)
            if kind == "error":
                raise args[0]
            r = GeminiReply(text=args[0]); yield r
            r.finish_reason = types.FinishReason.STOP; yield r

    class Mem:
        def __init__(self, limited=()): self.limited = set(limited)
        def is_daily_limited(self, m): return m in self.limited
        def mark_daily_limited(self, m): self.limited.add(m)

    TF, TS, TP, TW = 0.15, 0.3, 0.6, 0.25
    async def run(plan, mem=None, **kw):
        sc = Script(plan)
        r = ModelRouter(sc, fast=ModelChoice("fast", "fast-m", "medium", TF), strong=ModelChoice("strong", "strong-m", "medium", TS),
                        strong_on_request_timeout_s=TP, limits=mem or Mem())
        status = []; t0 = time.monotonic()
        try:
            a, e = await r.answer(G.GeminiRequest("q"), "sys", lambda t: None, status.append, **kw), None
        except RouterError as exc:
            a, e = None, str(exc)
        return a, e, [m.split("-")[0] for m, _ in sc.calls], time.monotonic() - t0, status

    a, e, order, dt, st_ = await run({"fast-m": [("answer", "hi")]}, fast_tries=2)
    check("plain draft: the fast model answers first", order == ["fast"] and a.choice.role == "fast" and a.tries == 1)
    check("footer: answered by the fast model", _answered_by_line(a) == "answered by the fast model (fast-m).", _answered_by_line(a))

    a, e, order, dt, st_ = await run({"fast-m": [("slow",), ("answer", "hi")]}, fast_tries=2)
    check("fast too slow -> the fast model again", order == ["fast", "fast"] and a.choice.role == "fast" and a.tries == 2)
    check("second fast try starts at the fast timer, no pause", TF - 0.03 < dt < TF + 0.12, f"{dt:.2f}s")
    check("footer names the second try and why",
          _answered_by_line(a) == f"answered by the fast model (fast-m) after 2 tries — the fast model didn't start answering within {TF:g} s.",
          _answered_by_line(a))

    a, e, order, dt, st_ = await run({"fast-m": [("slow",), ("error", busy), ("error", busy)], "strong-m": [("answer", "hi")]}, fast_tries=2)
    check("fast slow, fast busy -> strong last (no busy retry)", order == ["fast", "fast", "strong"] and a.choice.role == "strong" and a.tries == 3, order)
    check("footer: strong after 3 tries", _answered_by_line(a).startswith("answered by the strong model (strong-m) after 3 tries — the fast model"), _answered_by_line(a))

    a, e, order, dt, st_ = await run({}, fast_tries=2)
    check("all slow: fast, fast, strong, then an error", a is None and e and order == ["fast", "fast", "strong"], order)
    check("all slow: worst case = 2 fast timers + strong takeover timer", 2 * TF + TS - 0.03 < dt < 2 * TF + TS + 0.15, f"{dt:.2f}s")

    a, e, order, dt, st_ = await run({"strong-m": [("answer", "hi")]}, mem=Mem({"fast-m"}), fast_tries=2)
    check("fast daily-limited: straight to strong", order == ["strong"] and a.choice.role == "strong")

    a, e, order, dt, st_ = await run({"strong-m": [("slow",)], "fast-m": [("answer", "hi")]}, prefer_strong=True, strong_timeout_s=TW)
    check("strong button: strong first with its own timer, then fast (unchanged)", order == ["strong", "fast"] and TW - 0.03 < dt < TW + 0.12, f"{order} {dt:.2f}s")
    check("strong button: the fast_tries setting is ignored", (await run({"strong-m": [("answer", "x")]}, prefer_strong=True, fast_tries=2))[2] == ["strong"])

    a, e, order, dt, st_ = await run({"fast-m": [("slow",)], "strong-m": [("answer", "hi")]})
    check("vision (no fast_tries): fast then strong", order == ["fast", "strong"])


SECTIONS = [named_logs, stray_request, draft_order]


async def main():
    for section in SECTIONS:
        await section()

asyncio.run(main())
print(f"{sum(PASS)}/{len(PASS)} passed")
