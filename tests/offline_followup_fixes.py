"""Offline tests for the follow-up fixes: named timeout logs, the race's stray request,
fast-first Write drafts, and the one-time re-ask with the buttons listed. Fakes only, no network."""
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


# ---------- 4. the check itself: an unlisted button → NEED_BUTTONS; the re-ask lists the buttons
async def reask_check():
    from clicky.acting.options import LINK, ActingContext, Button, OpenOption
    from clicky.acting.links import LINKS
    from clicky.screen.capture import CapturedScreen
    from clicky.screen.monitors import MonitorInfo
    from clicky.writing.target import WritingTarget
    import dataclasses

    mon_fields = {f.name for f in dataclasses.fields(MonitorInfo)}
    mon = MonitorInfo(**{k: v for k, v in dict(index=1, x=0, y=0, width=1920, height=1080, is_primary=True, name="m").items() if k in mon_fields})
    screen = CapturedScreen(monitor=mon, image_data=b"jpeg", width_pixels=1600, height_pixels=900, is_primary_focus=True)
    async def capture(): return [screen]
    def fld(id, name, text, y):
        return F.Field(id, "entry", name, "", False, False, 300, y, 700, 40, True, text, len(text))
    BOXES = [fld("0:1", "Address field", "mail.google.com", 40), fld("0:2", "Search mail", "", 100)]
    async def fields_of(pid): return list(BOXES)
    COMPOSE = Button("0:9", "push button", "Compose", "", "", 20, 160, 140, 55)
    SENDB = Button("0:8", "push button", "Send", "", "", 20, 260, 140, 55)
    listed = []
    async def buttons_of(pid): listed.append(pid); return [COMPOSE, SENDB]
    opts = [OpenOption(f"L{i}", LINK, l.label, l.purpose, l.service, l) for i, l in enumerate(LINKS, 1)]
    acting = ActingContext(opts, buttons_of=buttons_of)
    target = WritingTarget(44, 998, "Opera", "Inbox - Gmail", 0, 0, 1920, 1080)

    class Client:
        CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
        def __init__(self, replies): self.replies, self.prompts = list(replies), []
        async def generate_text(self, request, system_prompt, model, thinking_level="low", max_output_tokens=0):
            self.prompts.append(request.user_prompt)
            return self.replies.pop(0) if self.replies else '{"status": "unsure", "steps": []}'

    async def run(client, **kw):
        return await F.check_plan("draft", __import__("gate_fakes").words("write an email to sam@example.com"), target, client, "fast-m", "strong-m",
                                  Limits(), capture, fields_of, fast_timeout_s=0.5, strong_timeout_s=0.5,
                                  retry_timeout_s=0.3, second_request_s=0.3, acting=acting, **kw)

    # An inbox (only one-line boxes, none focused): the buttons go with the first request, so "Compose"
    # is pressed without a second round.
    c = Client(['{"status": "focus", "press": 1, "safe": true, "does": "opens compose", "why": "x"}'])
    r = await run(c)
    check("inbox: the buttons are listed with the first request, and the answer is a normal 'focus'",
          listed == [998] and r.status == F.FOCUS and r.press == COMPOSE and len(c.prompts) == 1, (listed, r.status))
    listed.clear()
    # First check with an empty multi-line box: no buttons are listed; Gemini asks to press button 1 anyway.
    BOXES.append(F.Field("0:3", "text", "Notes", "", True, False, 300, 300, 700, 300, True, "", 0))
    c = Client(['{"status": "focus", "press": 1, "safe": true, "does": "opens compose", "why": "x"}'])
    LOGS.lines.clear()
    r = await run(c)
    check("unlisted button → NEED_BUTTONS from the first answer (no second request, no other model)",
          r.status == F.NEED_BUTTONS and len(c.prompts) == 1 and r.press is None, (r.status, len(c.prompts)))
    check("the normal check lists no buttons (stays as small as before)", listed == [] and "buttons in this window" not in c.prompts[0])
    check("the log names it", any("press a button that wasn't listed" in l for l in LOGS.lines), LOGS.lines)
    c = Client(['{"status": "focus", "press": {"point": [44, 46], "screen": 1}, "safe": true}'])
    r = await run(c)
    check("a 'focus' with a point instead of a button number → NEED_BUTTONS", r.status == F.NEED_BUTTONS)

    # The re-ask: the buttons are listed whatever the boxes are, and the answer picks one.
    listed.clear()
    c = Client(['{"status": "focus", "press": 1, "safe": true, "does": "opens the compose window", "why": "x"}'])
    r = await run(c, with_buttons=True)
    check("re-ask: the buttons are listed in the prompt", listed == [998] and '"Compose"' in c.prompts[0]
          and "buttons in this window" in c.prompts[0], c.prompts[0][-400:])
    check("re-ask: a listed button comes back as a normal 'focus' answer",
          r.status == F.FOCUS and r.press == COMPOSE and r.safe is True and r.buttons == [COMPOSE, SENDB])
    c = Client(['{"status": "focus", "press": 7, "safe": true}'])
    r = await run(c, with_buttons=True)
    check("re-ask: a number outside the list → NEED_BUTTONS again (the caller then uses the click wait)", r.status == F.NEED_BUTTONS)
    check("click_wait_result: one piece, the click wait (not 'too slow')",
          (lambda w: w.status == F.UNSURE and len(w.steps) == 1 and w.steps[0].text == "draft" and not w.no_plan)(F.click_wait_result(r, "draft")))

    # No buttons can be listed: Gemini isn't asked at all.
    async def none_of(pid): return []
    acting.buttons_of = none_of
    c = Client(['{"status": "focus", "press": 1, "safe": true}'])
    r = await run(c, with_buttons=True)
    check("re-ask with no buttons readable: Gemini is told so, and a button number still can't be used",
          r.status == F.NEED_BUTTONS and len(c.prompts) == 1 and "none could be read" in c.prompts[0])
    c = Client(['{"status": "focus", "point": [100, 200], "screen": 1, "label": "Compose", "safe": true, "does": "opens compose"}'])
    r = await run(c, with_buttons=True)
    check("re-ask with no buttons readable: it may point at a button it sees (the actor checks the spot before any click)",
          r.status == F.FOCUS and r.press is None and r.click is not None and r.click.label == "Compose" and r.safe is True, r.status)
    acting.buttons_of = buttons_of

    # Without the acting switch, a 'focus' answer stays unreadable, as before.
    c = Client(['{"status": "focus", "press": 1, "safe": true}'] * 4)
    r = await F.check_plan("draft", __import__("gate_fakes").words("req"), target, c, "fast-m", "strong-m", Limits(), capture, fields_of,
                           fast_timeout_s=0.3, strong_timeout_s=0.3, retry_timeout_s=0.2, second_request_s=0.2)
    check("acting off: 'focus' is unreadable, never NEED_BUTTONS", r.status == F.UNSURE and r.no_plan, r.status)


SECTIONS = [named_logs, stray_request, draft_order, reask_check]


async def main():
    for section in SECTIONS:
        await section()

asyncio.run(main())
print(f"{sum(PASS)}/{len(PASS)} passed")
