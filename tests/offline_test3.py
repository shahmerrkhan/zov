"""Offline tests: fast-first routing, strong on request, input bar, daily-limit memory, pipeline. No network."""
import asyncio, json, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
os.environ["GEMINI_FAST_THINKING_LEVEL"] = "minimal"   # must be refused → medium

import httpx
from google.genai import errors, types
from clicky.config import Settings, settings
from clicky.llm import gemini as G
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, ModelRouter, RouterError
from clicky.llm.prefixes import ParsedPrompt

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def skip(name):
    print(f"SKIP {name}  [skipped (speed work SP1 is not on this branch)]")

# ---------- settings
d = Settings(_env_file=None)
# The speed work's own behaviour (one try per model, its timers): checked once it is merged.
SP1 = hasattr(d, "text_first_word_timeout_s")
check("defaults: fast model + medium thinking", (d.gemini_fast_model, d.gemini_fast_thinking_level) == ("gemini-3.5-flash-lite", "medium"))
check("defaults: strong model + medium thinking", (d.gemini_model, d.gemini_thinking_level) == ("gemini-3.8-flash", "medium"))
if SP1:
    check("defaults: timers 5/15/90, text 3 (SP1: no rounds, pause or busy retry settings)",
          (d.fast_first_word_timeout_s, d.strong_takeover_timeout_s, d.strong_request_timeout_s,
           d.text_first_word_timeout_s) == (5, 15, 90, 3)
          and not any(hasattr(d, n) for n in ("fallback_rounds", "round_pause_s", "retry_wait_s")))
else:
    skip("defaults: timers 5/15/90, text 3 (SP1: no rounds, pause or busy retry settings)")
check("FIRST_WORD_TIMEOUT_S removed", not hasattr(d, "first_word_timeout_s"))
check("'minimal' fast thinking refused -> medium", settings.gemini_fast_thinking_level == "medium")

# ---------- router with scripted fake models
def api(code, status, details=None):
    body = {"error": {"code": code, "status": status, "message": "x", **({"details": details} if details else {})}}
    return (errors.ServerError if code >= 500 else errors.ClientError)(code, body)
busy = api(503, "UNAVAILABLE")
daily = api(429, "RESOURCE_EXHAUSTED", [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}])
minute = api(429, "RESOURCE_EXHAUSTED", [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]}])
badkey = api(400, "INVALID_ARGUMENT", [{"reason": "API_KEY_INVALID"}])
notfound = api(404, "NOT_FOUND")

class Script:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, plan): self.plan = {k: list(v) for k, v in plan.items()}; self.calls = []; self.closed = 0
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.calls.append((model, thinking_level, time.monotonic()))
        kind, *args = self.plan[model].pop(0) if self.plan[model] else ("slow",)
        try:
            if kind == "slow":
                await asyncio.sleep(60)
            if kind == "error":
                raise args[0]
            if kind == "empty":
                r = GeminiReply(finish_reason=types.FinishReason.STOP); yield r
            if kind == "blocked":
                r = GeminiReply(block_reason="SAFETY"); yield r
            if kind == "answer":
                delay, text = args
                await asyncio.sleep(delay)
                r = GeminiReply(text=text); yield r
                r.finish_reason = types.FinishReason.STOP; yield r
            if kind == "break_mid":
                yield GeminiReply(text="partial "); raise httpx.ReadError("conn reset")
        finally:
            self.closed += 1

class Memory:
    def __init__(self, limited=()): self.limited = set(limited)
    def is_daily_limited(self, model): return model in self.limited
    def mark_daily_limited(self, model): self.limited.add(model)

TF, TS, TP, PAUSE, RETRY = 0.2, 0.4, 0.6, 0.15, 0.05
FAST, STRONG = "fast-m", "strong-m"
def make(plan, memory=None):
    sc = Script(plan); mem = memory or Memory()
    r = ModelRouter(sc, fast=ModelChoice("fast", FAST, "medium", TF), strong=ModelChoice("strong", STRONG, "medium", TS),
                    strong_on_request_timeout_s=TP, limits=mem)
    return sc, r, mem

async def run(plan, prefer_strong=False, memory=None):
    sc, r, mem = make(plan, memory); statuses = []; shown = []
    t0 = time.monotonic()
    try:
        a = await r.answer(G.GeminiRequest("q"), "sys", shown.append, statuses.append, prefer_strong=prefer_strong); e = None
    except RouterError as exc:
        a, e = None, str(exc)
    order = [c[0].split("-")[0] for c in sc.calls]
    return sc, a, e, statuses, order, time.monotonic() - t0, mem

async def router_tests():
    sc, a, e, st_, order, dt, _ = await run({FAST: [("answer", 0.02, "hi")]})
    check("default: fast answers first, no status", a and a.choice.role == "fast" and a.tries == 1 and not a.first_failure_reason and st_ == [] and order == ["fast"])
    check("fast runs at medium thinking", sc.calls[0][1] == "medium")

    sc, a, e, st_, order, dt, _ = await run({FAST: [("slow",)], STRONG: [("answer", 0.02, "hi")]})
    check("fast too slow -> strong takes over", a and a.choice.role == "strong" and a.tries == 2 and order == ["fast", "strong"], a and a.first_failure_reason)
    check("takeover at fast timer", TF - 0.03 < dt < TF + 0.15, f"{dt:.2f}s")
    check("status 'trying strong-m…'", st_ == ["trying strong-m…"], st_)
    check("reason names fast + its timer", a.first_failure_reason == f"the fast model didn't start answering within {TF:g} s")

    sc, a, e, st_, order, dt, _ = await run({FAST: [("error", busy), ("error", busy)], STRONG: [("answer", 0, "hi")]})
    check("fast busy -> strong at once (no retry)", order == ["fast", "strong"] and a.first_failure_reason == "the fast model was busy" and dt < 0.05, f"{order} {dt:.2f}s")

    sc, a, e, st_, order, dt, _ = await run({FAST: [("empty",)], STRONG: [("answer", 0, "hi")]})
    check("empty answer counts as failure -> strong (no retry)", order == ["fast", "strong"] and a.first_failure_reason == "the fast model sent back an empty answer")

    sc, a, e, st_, order, dt, _ = await run({FAST: [("blocked",)]})
    check("blocked answer shown, no switch", a and a.reply.was_blocked and order == ["fast"])

    sc, a, e, st_, order, dt, _ = await run({FAST: [("slow",)] * 3, STRONG: [("slow",)] * 3})
    if SP1:
        check("all too slow: fast, strong once each (no rounds)", order == ["fast", "strong"], order)
    else:
        skip("all too slow: fast, strong once each (no rounds)")
    expect = TF + TS
    if SP1:
        check("total time = fast + strong timers, then error", expect - 0.05 < dt < expect + 0.3, f"{dt:.2f}s vs {expect:.2f}s")
    else:
        skip("total time = fast + strong timers, then error")
    gaps = [round(sc.calls[i][2] - sc.calls[i - 1][2], 2) for i in range(1, len(sc.calls))]
    if SP1:
        check("strong starts right at the fast timer (no pause)", len(gaps) == 1 and abs(gaps[0] - TF) < 0.08, gaps)
    else:
        skip("strong starts right at the fast timer (no pause)")
    check("error message", e == "neither gemini model started answering in time. try again in a bit.", e)
    check("every stream closed", sc.closed == len(sc.calls))
    if SP1:
        check("status before the switch", st_ == ["trying strong-m…"], st_)
    else:
        skip("status before the switch")

    sc, a, e, st_, order, dt, mem = await run({FAST: [("error", daily)], STRONG: [("answer", 0, "hi")]})
    check("fast daily limit: strong takes over", order == ["fast", "strong"], order)
    check("...and remembered", mem.limited == {FAST})
    check("...answer footer data", a and a.choice.role == "strong" and a.tries == 2 and a.first_failure_reason == "the fast model's daily limit is used up", (a.tries, a.first_failure_reason))

    sc, a, e, st_, order, dt, _ = await run({STRONG: [("answer", 0, "hi")]}, memory=Memory({FAST}))
    check("next question: remembered limit -> straight to strong", order == ["strong"] and st_ == ["trying strong-m…"] and a.first_failure_reason == "the fast model's daily limit is used up", (order, st_))

    sc, a, e, st_, order, dt, _ = await run({}, memory=Memory({FAST, STRONG}))
    check("both daily limited -> error immediately, no requests", e and "daily limits" in e and order == [] and dt < 0.05, e)

    sc, a, e, st_, order, dt, mem = await run({FAST: [("error", daily)], STRONG: [("error", daily)]})
    check("both hit daily limit during the question -> error", order == ["fast", "strong"] and e and "daily limits" in e and mem.limited == {FAST, STRONG}, (order, e))

    sc, a, e, st_, order, dt, _ = await run({FAST: [("error", minute)] * 3, STRONG: [("error", minute)] * 3})
    if SP1:
        check("per-minute limits: fast, strong once each, then the per-minute error", order == ["fast", "strong"] and "per-minute" in e, (order, e))
    else:
        skip("per-minute limits: fast, strong once each, then the per-minute error")

    sc, a, e, st_, order, dt, _ = await run({FAST: [("error", badkey)]})
    check("bad key stops right away", order == ["fast"] and "GEMINI_API_KEY" in e)
    sc, a, e, st_, order, dt, _ = await run({FAST: [("slow",)], STRONG: [("error", notfound)]})
    check("unknown strong model stops right away", order == ["fast", "strong"] and "isn't available" in e and "strong-m" in e, e)

    sc, a, e, st_, order, dt, _ = await run({FAST: [("slow",)] * 3, STRONG: [("error", busy)] * 6})
    if SP1:
        check("mixed failures -> combined message with tries", e and e.startswith("gemini couldn't answer after 2 tries:") and "the fast model didn't start answering in time" in e and "the strong model was busy" in e, e)
    else:
        skip("mixed failures -> combined message with tries")

    # /p flow
    sc, a, e, st_, order, dt, _ = await run({STRONG: [("answer", 0.02, "deep")]}, prefer_strong=True)
    check("/p: strong first", a and a.choice.role == "strong" and order == ["strong"] and a.tries == 1)
    check("/p: long-wait status", st_ == ["asking strong-m — this can take a minute…"], st_)
    sc, a, e, st_, order, dt, _ = await run({STRONG: [("slow",)], FAST: [("answer", 0, "quick")]}, prefer_strong=True)
    check("/p: strong too slow at 90s-timer -> fast answers", a and a.choice.role == "fast" and order == ["strong", "fast"] and TP - 0.03 < dt < TP + 0.2, f"{dt:.2f}s")
    check("/p: footer reason uses the /p timer", a.first_failure_reason == f"the strong model didn't start answering within {TP:g} s", a.first_failure_reason)
    sc, a, e, st_, order, dt, _ = await run({STRONG: [("error", busy), ("error", busy)], FAST: [("error", busy), ("error", busy)]}, prefer_strong=True)
    check("/p: no alternating — strong, fast, error (no busy retries)", order == ["strong", "fast"] and e == "both gemini models were busy. try again in a bit.", (order, e))
    sc, a, e, st_, order, dt, _ = await run({STRONG: [("slow",)], FAST: [("slow",)]}, prefer_strong=True)
    check("/p worst case = 90s-timer + fast timer", TP + TF - 0.05 < dt < TP + TF + 0.25 and order == ["strong", "fast"], f"{dt:.2f}s")
    sc, a, e, st_, order, dt, _ = await run({FAST: [("answer", 0, "q")]}, prefer_strong=True, memory=Memory({STRONG}))
    check("/p with strong daily-limited -> fast, footer says why", a and order == ["fast"] and a.first_failure_reason == "the strong model's daily limit is used up")

    sc, a, e, st_, order, dt, _ = await run({FAST: [("break_mid",)]})
    check("connection drop mid-answer keeps partial, no switch", a and a.interrupted_error and order == ["fast"])

    # cancellation (closing the bubble) during: the fast model's first-word wait, the strong model's
    for label, plan, cancel_at in [
        ("first-word wait", {FAST: [("slow",)]}, 0.1),
        ("the strong model's wait", {FAST: [("error", busy)], STRONG: [("slow",)]}, 0.1),
    ]:
        sc, r, _ = make(plan)
        task = asyncio.ensure_future(r.answer(G.GeminiRequest("q"), "sys", lambda t: None, lambda t: None))
        await asyncio.sleep(cancel_at); n_before = len(sc.calls)
        task.cancel(); res = await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(PAUSE + TS + 0.1)
        check(f"closing the bubble cancels during {label}", isinstance(res[0], asyncio.CancelledError)
              and len(sc.calls) == n_before and sc.closed == len(sc.calls), f"calls={len(sc.calls)} closed={sc.closed}")
asyncio.run(router_tests())

# ---------- daily-limit memory in the real usage store (persisted, resets at midnight Pacific)
from clicky.usage_store import UsageTracker
u = UsageTracker(); u.mark_daily_limited("gemini-3.5-flash-lite")
check("usage store remembers daily-limited model across restart", UsageTracker().is_daily_limited("gemini-3.5-flash-lite"))
f = os.path.join(sys.argv[2], "clicky", "usage.json"); data = json.load(open(f)); data["day"] = "2000-01-01"; json.dump(data, open(f, "w"))
check("...and forgets it after midnight Pacific", not UsageTracker().is_daily_limited("gemini-3.5-flash-lite"))

# ---------- input bar (real widget, real key presses): typed text goes as typed
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.ui.overlay import Overlay
ov = Overlay(); ic = ov._input_card; ic.apply_mode("vision", "", False)
ov.show_input(); QTest.keyClicks(ic._line_edit, "hi"); app.processEvents()
QTest.mouseClick(ic._options.button("strong"), Qt.MouseButton.LeftButton); app.processEvents()
QTest.keyClick(ic._line_edit, Qt.Key.Key_Return); app.processEvents()
check("after send the input card hides", not ic.isVisible())
ov.show_input(); app.processEvents()
check("reopened input is empty with no picks", ic._line_edit.text() == "" and not ic._options.button("strong").isChecked())

# ---------- vision pipeline with fakes (real state machine + bubble, offscreen)
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
from clicky.llm import web_search as W
from clicky.llm.model_router import RoutedAnswer
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
shot = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)
st.cleared_screens = lambda idx: [shot]
ov2 = Overlay(); sm = st.CompanionStateMachine(ov2); bubble = ov2._bubble
cursor = []; ov2.show_cursor_at = lambda x, y: None; ov2.fly_cursor_to = lambda x, y: cursor.append((x, y))
statuses = []; orig_set = ov2.update_bubble_text
ov2.update_bubble_text = lambda t: (statuses.append(t), orig_set(t))

class FakeRouter:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, result, status=None): self.result = result; self.calls = []; self.status = status
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False):
        self.calls.append((request, prefer_strong))
        if self.status: on_status(self.status)
        if isinstance(self.result, Exception): raise self.result
        on_text(self.result.reply.text); return self.result
class FakeSearch:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, outcome): self.outcome = outcome; self.queries = []
    async def search(self, q): self.queries.append(q); self.outcome.query = q; return self.outcome
    async def aclose(self): pass

FASTC = ModelChoice("fast", "gemini-3.5-flash-lite", "medium", 10)
STRONGC = ModelChoice("strong", "gemini-3.8-flash", "medium", 20)
def ans(text, choice=FASTC, tries=1, reason=None):
    return RoutedAnswer(reply=GeminiReply(text=text, finish_reason=types.FinishReason.STOP), choice=choice, tries=tries, first_failure_reason=reason)
def vision(prompt, routed, outcome=None, status=None, strong=False, search=False):
    statuses.clear(); cursor.clear()
    sm._router = FakeRouter(routed, status); sm._web_search = FakeSearch(outcome or W.SearchOutcome("", [W.SearchResult("Py", "https://python.org", "x")], credits_used=2))
    asyncio.run(sm._run_vision(ParsedPrompt(__import__("gate_fakes").words(prompt), strong=strong, search=search), 1, None))
    return sm._router, sm._web_search, bubble._label.text(), bubble._footer.text()

q0 = sm._usage.usage.questions
rt, ws, text, foot = vision("where is it", ans("there [POINT:500,500:x]"))
check("default: prefer_strong False, no search", rt.calls[0][1] is False and ws.queries == [])
check("footer always names the model (fast default)", "answered by the fast model (gemini-3.5-flash-lite)." in foot, foot[:120])
check("pointing still works", cursor == [(960, 540)])
rt, ws, text, foot = vision("explain this", ans("deep [POINT:none]", STRONGC), status="asking gemini-3.8-flash — this can take a minute…", strong=True)
check("strong button -> prefer_strong True, question as typed", rt.calls[0][1] is True and rt.calls[0][0].user_prompt == "explain this")
check("strong wait status reaches the bubble", "asking gemini-3.8-flash — this can take a minute…" in statuses)
check("footer: strong on request", "answered by the strong model (gemini-3.8-flash)." in foot)
rt, ws, text, foot = vision("latest python", ans("3.15 [POINT:none]", STRONGC), strong=True, search=True)
check("strong + search buttons, query as typed", rt.calls[0][1] is True and ws.queries == ["latest python"] and "sources:" in foot)
rt, ws, text, foot = vision("q", ans("ok [POINT:none]", FASTC, 2, "the strong model didn't start answering within 90 s"), strong=True)
check("footer: strong fell back to fast, says why", "answered by the fast model (gemini-3.5-flash-lite) after 2 tries — the strong model didn&#x27;t start answering within 90 s." in foot, foot[:200])
rt, ws, text, foot = vision("q", ans("ok [POINT:none]", STRONGC, 3, "the fast model was busy"))
check("footer: after 3 tries — first reason", "answered by the strong model (gemini-3.8-flash) after 3 tries — the fast model was busy." in foot)
check("counted once per successful answer", sm._usage.usage.questions - q0 == 5, sm._usage.usage.questions - q0)
rt, ws, text, foot = vision("q", RouterError("both gemini models were busy. try again in a bit."))
check("router error shown, footer usage kept", text == "both gemini models were busy. try again in a bit." and "today (estimate)" in foot)
sm._web_search = None
sm._router = FakeRouter(ans("ok [POINT:none]")); asyncio.run(sm._run_vision(ParsedPrompt(__import__("gate_fakes").words("q"), search=True), 1, None))
check("missing Tavily key note still shown", "web search is off" in bubble._footer.text())
check("memory shared: both models' answers kept (last 5 in full)", len(sm._memory.recent) == 5, len(sm._memory.recent))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
