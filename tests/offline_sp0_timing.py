"""SP0 timing lines: one log line per model call, one summary line per task, counts for later steps.

Fakes only: a fake Gemini client under the real call_log wrapper and the real model router,
fake screenshots, a fake voice listener, the real background task list with fake write/deliver.
Nothing is typed, clicked or captured for real. No network. The marker word appears only in
user text (request, answer, draft) and must never reach the log."""
import asyncio, logging, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
if not os.path.exists(os.path.join(sys.argv[1], "clicky", "llm", "call_log.py")):
    print("SKIP the whole SP0 timing suite  [skipped (speed work SP0 is not on this branch)]\n\n0/0 passed"); sys.exit(0)
TMPROOT = tempfile.mkdtemp(prefix="clicky-sp0-", dir=sys.argv[2] if len(sys.argv) > 2 else None)
os.environ["XDG_STATE_HOME"] = TMPROOT
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
os.environ["MY_NAME"] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

RECORDS = []
class Keep(logging.Handler):
    def emit(self, record):
        RECORDS.append(self.format(record))
keep = Keep(level=logging.DEBUG)
keep.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
root = logging.getLogger(); root.addHandler(keep); root.setLevel(logging.DEBUG)

from google.genai import types
from clicky.llm import call_log as CL
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage
from clicky.llm.model_router import ModelChoice, ModelRouter

M = "zqxmarker"
def leaks(): return [r for r in RECORDS if M in r.lower()]
def lines(word): return [r for r in RECORDS if word in r]
def calls(): return lines("call_log: call (")
def tasks(): return lines("call_log: task ")

class Busy(Exception):
    code = 503
    def __str__(self): return f"busy {M}"  # the message must never be logged

class Fake:
    """Scripted per model: ("answer", text, delay) | ("hang",) | ("error", exc) | ("empty",)."""
    def __init__(self): self.plan, self.closed, self.warmed = {}, 0, 0
    async def stream_response(self, request, system_prompt, model, thinking_level):
        step = self.plan.get(model, ("answer", f"ok {M}", 0))
        try:
            if step[0] == "hang":
                await asyncio.sleep(3600)
            if step[0] == "error":
                raise step[1]
            if step[0] == "answer":
                await asyncio.sleep(step[2])
                yield GeminiReply(text=step[1])
                await asyncio.sleep(0.05)
                yield GeminiReply(text=step[1], finish_reason=types.FinishReason.STOP)
            else:
                yield GeminiReply()
        finally:
            self.closed += 1
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        step = self.plan.get(model, ("answer", f"ok {M}", 0))
        if step[0] == "hang": await asyncio.sleep(3600)
        if step[0] == "error": raise step[1]
        if step[0] == "empty": return ""
        await asyncio.sleep(step[2]); return step[1]
    async def warm_up(self, model): self.warmed += 1; return True
    async def aclose(self): pass

class NoLimits:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass

def router(client, fast_s=0.3, strong_s=0.5):
    return ModelRouter(client=client, fast=ModelChoice("fast", "fastm", "medium", fast_s),
                       strong=ModelChoice("strong", "strongm", "high", strong_s), strong_on_request_timeout_s=1.0,
                       limits=NoLimits())

IMG = LabeledImage(b"\xff\xd8" + b"x" * 5000, "screen 1")
def req(images=()): return GeminiRequest(user_prompt=f"where is {M}", images=list(images))

loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
run = loop.run_until_complete

# ============ 1. the wrapper alone
fake = Fake(); client = CL.CountingClient(fake)

async def one_stream(model):
    tally = CL.start_own("probe")
    out = []
    stream = client.stream_response(request=req([IMG]), system_prompt=f"sys {M}", model=model, thinking_level="low")
    try:
        async with asyncio.timeout(0.3):
            async for r in stream: out.append(r.text)
    except TimeoutError:
        out.append("TIMEOUT")
    finally:
        await stream.aclose()
    CL.finish_task(tally, "probe")
    return out, tally

RECORDS.clear(); fake.plan = {"a": ("answer", f"hello {M}", 0.05)}
out, tally = run(one_stream("a"))
check("answered stream: replies pass through unchanged", out == [f"hello {M}", f"hello {M}"], out)
check("answered stream: one call line with first word and done times, image KB",
      len(calls()) == 1 and "a, thinking low, image 4 KB, first word 0." in calls()[0] and "done 0." in calls()[0], calls())
check("answered stream: the inner stream was closed", fake.closed == 1)
check("answered stream: the tally has 1 answered call, answered by a",
      tally.calls == 1 and len(tally.answered) == 1 and tally.answered_by == "a" and tally.image_kb == 4)

RECORDS.clear(); fake.plan = {"h": ("hang",)}; fake.closed = 0
out, tally = run(one_stream("h"))
check("a stream with no first word cut by a timer: 'cut at', no first word", out == ["TIMEOUT"] and len(calls()) == 1
      and "cut at 0.3 s, no first word" in calls()[0] and fake.closed == 1, (out, calls()))
check("cut call counts as a dead wait", len(tally.dead) == 1 and not tally.answered and tally.answered_by is None)
check("its summary: 1 call, dead waits about 0.3 s", "1 call(s) (0 answered, 1 cut or failed, 0 still running)" in tasks()[0]
      and "dead waits 0.3 s" in tasks()[0], tasks())

RECORDS.clear(); fake.plan = {"e": ("error", Busy())}
async def err():
    s = client.stream_response(request=req(), system_prompt="", model="e", thinking_level="low")
    try:
        async for _ in s: pass
    except Busy:
        return "raised"
    finally:
        await s.aclose()
check("a failed stream: the error passes through unchanged", run(err()) == "raised")
check("a failed stream: class and HTTP code logged, never the message",
      len(calls()) == 1 and "text, failed at 0.0 s (Busy 503)" in calls()[0] and leaks() == [], calls())

RECORDS.clear(); fake.plan = {"g": ("answer", f"short {M}", 0.02), "z": ("empty",), "x": ("error", Busy())}
async def gens():
    t = CL.start_own("gen")
    a = await client.generate_text(req(), "s", "g", thinking_level="low", max_output_tokens=10)
    b = await client.generate_text(req(), "s", "z", thinking_level="low")
    try:
        await client.generate_text(req(), "s", "x", thinking_level="low"); c = "no"
    except Busy:
        c = "raised"
    CL.finish_task(t, "gen")
    return a, b, c, t
a, b, c, t = run(gens())
check("generate_text: text, empty and error pass through", (a, b, c) == (f"short {M}", "", "raised"))
check("generate_text: three call lines (done / no text / failed)",
      len(calls()) == 3 and "done 0.0 s" in calls()[0] and "no text, done" in calls()[1] and "(Busy 503)" in calls()[2], calls())
check("generate_text: 1 answered, 2 failed in the tally", len(t.answered) == 1 and len(t.dead) == 2 and t.calls == 3)
check("anything else passes straight through (warm_up)", run(client.warm_up("m")) is True and fake.warmed == 1)
check("no user text in the wrapper's lines", leaks() == [], leaks())

# ============ 2. the real router through the wrapper: fast never answers, strong does
RECORDS.clear(); fake.plan = {"fastm": ("hang",), "strongm": ("answer", f"the {M} answer", 0.05)}
r = router(CL.CountingClient(fake))
async def routed():
    t = CL.start_own("vision typed")
    ans = await r.answer(req([IMG]), "sys", on_text=lambda s: None, on_status=lambda s: None)
    CL.finish_task(t, "answered")
    return ans, t
ans, t = run(routed())
check("router: strong answered after the fast timer", ans.choice.model == "strongm", ans.choice)
check("router: two call lines, fast cut at its timer, strong answered",
      len(calls()) == 2 and "fastm" in calls()[0] and "cut at 0.3 s" in calls()[0] and "strongm" in calls()[1]
      and "first word" in calls()[1], calls())
check("router: summary 2 calls (1 answered, 1 cut), answered by strongm",
      len(tasks()) == 1 and "2 call(s) (1 answered, 1 cut or failed, 0 still running)" in tasks()[0]
      and "answered by strongm" in tasks()[0] and "images sent 8 KB" in tasks()[0], tasks())
check("router: its own 'answered' line is still there", any("answered: first word after" in x for x in RECORDS))

# ============ 3. tallies: children share, separate tasks don't mix, a closed tally isn't added to
RECORDS.clear(); fake.plan = {}
async def parent(name, n):
    t = CL.start_own(name)
    kids = [asyncio.ensure_future(client.generate_text(req(), "s", f"{name}{i}", thinking_level="low")) for i in range(n)]
    await asyncio.gather(*kids)
    CL.finish_task(t, "done")
    return t
async def both():
    return await asyncio.gather(parent("one", 2), parent("two", 3))
t1, t2 = run(both())
check("child tasks add to their parent's tally; two tasks at once don't mix", (t1.calls, t2.calls) == (2, 3), (t1.calls, t2.calls))
check("two calls at once: their time is counted once", "answered waits 0.0 s" in tasks()[0], tasks())
async def late():
    t = CL.start_own("late")
    CL.finish_task(t, "done")
    await client.generate_text(req(), "s", "after", thinking_level="low")
    return t
t3 = run(late())
check("a call after the summary: logged, not added to the closed tally", t3.calls == 0 and "call (late)" not in "".join(calls())
      and any("call (no task): after" in x for x in calls()), calls()[-1:])
check("finish_task twice logs one line", (CL.finish_task(t3, "again"), len(lines("task late:")))[1] == 1)
async def voice_then():
    v = CL.start_own(CL.VOICE); CL.note_local("whisper", 0.4)
    adopted = CL.start_task("vision")
    again = CL.start_task("vision")
    return v, adopted, again
v, adopted, again = run(voice_then())
check("a voice tally is taken over once by the mode ('vision voice'); the next start is a new one",
      adopted is v and v.kind == "vision voice" and again is not v and again.kind == "vision typed")
async def typed():
    return CL.start_task("write")
check("with no voice tally the mode starts a typed one", run(typed()).kind == "write typed")

# ============ 4. the state machine: typed Vision, voice Vision, typed Write
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky import state as st
from clicky.config import settings
from clicky.llm.prefixes import AskOptions
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

SHOT = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), b"\xff\xd8" + b"y" * 20000, 1600, 900, True)
st.cleared_screens = lambda *a, **k: [SHOT]
st.cleared_region = lambda *a, **k: SHOT
ov = Overlay(); sm = st.CompanionStateMachine(ov)
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm._note_writing_target = lambda: None  # never reads the real desktop
sfake = Fake()
st.GeminiClient = lambda api_key, max_tokens: sfake  # the real _ensure_clients wraps it
settings.fast_first_word_timeout_s = 0.3; settings.strong_takeover_timeout_s = 0.5; settings.text_first_word_timeout_s = 0.3
sm._router = None; sm._gemini = None
sm._ensure_clients()
check("_ensure_clients wraps the client", isinstance(sm._gemini, CL.CountingClient) and sm._gemini._inner is sfake)

def settle(task):
    if task is not None:
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
    app.processEvents()

RECORDS.clear(); sm._persisted.agent_mode = "vision"; sm._web_search = None
sfake.plan = {settings.gemini_fast_model: ("hang",), settings.gemini_model: ("answer", f"the {M} is here. [POINT:none]", 0.05)}
sm.trigger_open_input()
ov.prompt_submitted.emit(f"where is the {M}", None, AskOptions()); app.processEvents()
settle(sm._current_task)
vt = lines("task vision typed:")
check("typed Vision: one summary line", len(vt) == 1, tasks())
check("typed Vision: 2 calls, fast cut, answered by the strong model, screenshot time, the image counted per call sent (2 x 19 KB), outcome answered",
      vt and "2 call(s) (1 answered, 1 cut or failed" in vt[0] and f"answered by {settings.gemini_model}" in vt[0]
      and "shot 0." in vt[0] and "images sent 38 KB" in vt[0] and "outcome answered" in vt[0], vt)
check("typed Vision: call lines carry the task kind", len(lines("call (vision typed)")) == 2, calls())
check("input bar open and send are both logged with the mode",
      lines("input bar: opened (vision)") and lines("input bar: sent (vision)"), lines("input bar"))

RECORDS.clear(); sfake.plan = {settings.gemini_fast_model: ("hang",), settings.gemini_model: ("hang",)}
ov.prompt_submitted.emit(f"where is the {M}", None, AskOptions()); app.processEvents()
settle(sm._current_task)
vt = lines("task vision typed:")
check("Vision with no answer: outcome no answer, 2 dead calls", vt and "outcome no answer" in vt[0]
      and "(0 answered, 2 cut or failed" in vt[0], vt)

class Listener:
    seconds_recorded = 2.0
    def __init__(self, text): self.text = text
    async def finish(self): await asyncio.sleep(0.1); return self.text
    async def cancel(self): pass
RECORDS.clear(); sfake.plan = {settings.gemini_fast_model: ("answer", f"it is the {M}. [POINT:none]", 0.02)}
sm._waiting = None
settle(asyncio.ensure_future(sm._finish_voice(Listener(f"where is the {M}"), None, None)))
vv = lines("task vision voice:")
check("voice Vision: one summary line with the Whisper time after key-up", len(vv) == 1 and "whisper 0.1" in vv[0]
      and "1 call(s) (1 answered" in vv[0] and "outcome answered" in vv[0], tasks())
check("voice Vision: no separate typed summary", not lines("task vision typed:"), tasks())

RECORDS.clear()
settle(asyncio.ensure_future(sm._finish_voice(Listener(""), None, None)))
check("voice with nothing heard: a voice summary with outcome nothing heard",
      lines("task voice:") and "outcome nothing heard" in lines("task voice:")[0], tasks())

# the talk key with a fake listener (no microphone, no Whisper): press, release, nothing heard
class FakeVoiceListener(Listener):
    def __init__(self, **kw): super().__init__("")
    async def start(self): pass
st.VoiceListener = FakeVoiceListener
st.WhisperTranscriber = lambda *a, **k: type("W", (), {"transcribe": None})()
class FakeVoiceFiles:  # the real one is frozen; nothing here points at a real program
    whisper_cli = whisper_model = piper_python = piper_voice = ""
    def missing_for_listening(self): return []
    def missing_for_speaking(self): return ["piper"]
sm._persisted.voice_on = True; sm._voice_files = FakeVoiceFiles()
RECORDS.clear()
sm.talk_pressed(); app.processEvents()
check("talk key: the press is logged with the mode", lines("talk key: pressed (vision)"), lines("talk key"))
sm.talk_released(); settle(sm._current_task)
check("talk key released with nothing said: a voice summary, outcome nothing heard",
      lines("task voice:") and "outcome nothing heard" in lines("task voice:")[0], tasks())

# typed Write: the draft call through the real router; no window to type into, so it ends in the bubble
RECORDS.clear(); sm._persisted.agent_mode = "writing"; sm._writing_target = None
sfake.plan = {settings.gemini_fast_model: ("answer", f"The {M} launch moved.", 0.02)}
ov.prompt_submitted.emit(f"tell bob the {M} launch moved", None, AskOptions()); app.processEvents()
settle(sm._current_task)
wt = lines("task write typed:")
check("typed Write: one summary line, the draft call answered", len(wt) == 1 and "1 answered" in wt[0]
      and f"answered by {settings.gemini_fast_model}" in wt[0] and "outcome " in wt[0], tasks())
check("no user text anywhere in the log (Vision, voice, Write)", leaks() == [], leaks())

# ============ 5. a background task: its own tally, "no plan" re-asks counted
from clicky import tasks as TK
RECORDS.clear()
script = [TK.Delivery(TK.NO_ANSWER, "no plan", "no_plan")] * 3 + [TK.Delivery(TK.TYPED, "", "")]
bclient = CL.CountingClient(Fake())
async def write(task):
    return await bclient.generate_text(req(), "s", "bgdraft", thinking_level="low")
async def deliver(task):
    await bclient.generate_text(req([IMG]), "s", "bgcheck", thinking_level="low")
    return script.pop(0)
async def show_untyped(task, why): pass
bg = TK.BackgroundTasks(write, deliver, ready=lambda: True, announce=lambda t: None, show_untyped=show_untyped,
                        idle_seconds=lambda: 100.0, no_answer_gap_s=0.01, idle_before_focus_s=0.0)
async def fg():
    t = CL.start_own("write typed")
    task = bg.start(f"tell {M}", None)
    CL.finish_task(t, "handed to background")
    await task.job
    return t
fgt = run(fg())
bt = lines("task background:")
check("background: its own summary line, 5 calls, 3 no-plan re-asks, outcome typed", len(bt) == 1
      and "5 call(s)" in bt[0] and "no-plan re-asks 3" in bt[0] and "outcome done" in bt[0], bt)
check("background: the foreground tally got none of its calls", fgt.calls == 0, fgt.calls)
check("background: no user text in the log", leaks() == [], leaks())

n = sum(PASS)
print(f"{n}/{len(PASS)} passed")
