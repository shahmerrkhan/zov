"""Speak switch checks: the switch, spoken text per mode, 600-char cutoff and summary, notes, the Esc
grab while speaking, every stop path, the input bar rules, no double speaking.

Offscreen Qt with fake Piper / player / Gemini / Claude Code / typer / clipboard and a FAKE Esc grab.
Nothing is typed, no real key is grabbed, no sound plays, no network."""
import asyncio, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

TMP = Path(tempfile.mkdtemp(prefix="speak-", dir=sys.argv[2]))
os.environ["VOICE_DIR"] = str(TMP / "voice")
LOG = TMP / "procs.log"; LOG.write_text("")
CTL = TMP / "ctl"; CTL.mkdir()
def ctl(name, value): (CTL / name).write_text(str(value))
ctl("transcript", "hello"); ctl("piper_sleep", "0"); ctl("piper_die", "0")

PY = "#!/usr/bin/env python3\nimport os, sys, time\n"
LOGW = f"def log(s):\n    open({str(LOG)!r}, 'a').write(f'{{time.time():.3f}} ' + s + '\\n')\nCTL = {str(CTL)!r}\ndef c(n): return open(CTL + '/' + n).read()\n"
def script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(PY + LOGW + body); path.chmod(0o755)

V = TMP / "voice"
script(V / "whisper/bin/whisper-cli", """
log(f'whisper-start {os.getpid()}')
print('[00:00:00.000 --> 00:00:03.000]   ' + c('transcript'))
""")
(V / "whisper/models").mkdir(parents=True); (V / "whisper/models/ggml-base.en.bin").write_text("")
script(V / "piper/venv/bin/python", """
log(f'piper-start {os.getpid()}')
if c('piper_die') == '1':
    log('piper-died'); sys.exit(1)
for line in sys.stdin:
    log('say ' + line.strip())
    sys.stdout.buffer.write(b'\\0\\0' * 2205); sys.stdout.buffer.flush()
    time.sleep(float(c('piper_sleep')))
log('piper-end')
""")
(V / "piper/voices").mkdir(parents=True); (V / "piper/voices/en_US-lessac-medium.onnx").write_text("")
(V / "sounds").mkdir(); (V / "sounds/error.wav").write_text("")
BIN = TMP / "bin"
script(BIN / "parec", """
log(f'parec-start {os.getpid()}')
while True:
    sys.stdout.buffer.write(b'\\x10\\x27\\xf0\\xd8' * 800); sys.stdout.buffer.flush(); time.sleep(0.1)
""")
script(BIN / "pacat", "log(f'pacat-start {os.getpid()}')\nn = len(sys.stdin.buffer.read())\nlog(f'pacat-end {n}')\n")
script(BIN / "pw-play", "log('pwplay ' + sys.argv[-1])\n")
os.environ["PATH"] = f"{BIN}:{os.environ['PATH']}"

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def entries(kind):
    return [l.split() for l in LOG.read_text().splitlines() if len(l.split()) > 1 and l.split()[1] == kind]
def pids(kind):
    return [int(e[2]) for e in entries(kind)]
def alive(pid):
    try:
        return open(f"/proc/{pid}/stat").read().split()[2] != "Z"
    except FileNotFoundError:
        return False
def says():
    return [" ".join(e[2:]) for e in entries("say")]
def n_piper():
    return len(pids("piper-start"))

import qasync
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
app = QApplication([])
loop = qasync.QEventLoop(app); asyncio.set_event_loop(loop)

from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
st.CompanionStateMachine.EARLY_CHECK_ON = False  # the early privacy check must not try a real look here
st.CompanionStateMachine._warm_up = lambda self: None  # no network here; the warm-up is tested in offline_speed
from clicky.llm import spoken as S
from clicky.llm.claude_code import ClaudeCodeError, ClaudeCodeOutcome, _StreamParser
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer, RouterError
from clicky.llm.prefixes import AskOptions
from clicky.llm import web_search as W
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay, _InputCard
from clicky.writing import typer as TY
from clicky.writing import target as T

# The where-to-type check (fields.py / fill.py have their own suites): a fake that puts the
# whole draft in one box, and a fake focus move. Nothing real is listed, focused or clicked.
from clicky.writing import fields as WF
PLAN_BOX = WF.Field("0:1", "text", "Message Body", "", True, False, 10, 20, 500, 300, True, "", 0)
plan_checks = []
async def fake_check(draft, request, target, client, fast, strong, limits, capture, *a, **k):
    plan_checks.append((draft, request, target))
    if target is None:
        return WF.CheckResult(WF.FAILED, why="there was no window to type into")
    return WF.CheckResult(WF.GO, steps=[WF.Step(draft, "message", WF.TYPE, WF.Place(field=PLAN_BOX), True)], decided_by="fast")
async def fake_move(target, place): return True, "", PLAN_BOX
st.check_plan, st.move_to = fake_check, fake_move

# ---------------- fakes: Esc grab, screens, clipboard
GRABS = []
class FakeEsc:
    ok = True
    def __init__(self, on_escape, deadline_s, what="typing"):
        self.on_escape, self.deadline_s, self.what = on_escape, deadline_s, what
        self.released, self.expired, self.extended, self.acquired = False, False, 0.0, False
        GRABS.append(self)
    def acquire(self):
        self.acquired = FakeEsc.ok; return FakeEsc.ok
    def extend(self, seconds): self.extended += seconds
    def release(self): self.released = True
st.EscGrab = FakeEsc
def speech_grabs(): return [g for g in GRABS if g.what == "speaking"]
def held(): return [g for g in speech_grabs() if g.acquired and not g.released]
def press_esc():
    """Esc pressed anywhere: the grab gets it if one is held; the passive reader always sees it."""
    h = held()
    if h:
        h[-1].on_escape()
    sm.escape_pressed()

shot = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)
st.cleared_screens = lambda idx: [shot]
st.cleared_region = lambda *a: shot
st.refresh_target = lambda t: t
st.VOICE_WORK_DIR = TMP / "work"
clipboard = []
async def fake_clip(text): clipboard.append(text); return True
st.set_clipboard_text = fake_clip

FAST = ModelChoice("fast", "gemini-3.5-flash-lite", "medium", 10)
STRONG = ModelChoice("strong", "gemini-3.8-flash", "medium", 20)
class FakeRouter:
    def __init__(self, text=None, error=None, delay=0.0, choice=FAST, blocked=False):
        self.text, self.error, self.delay, self.choice, self.blocked, self.calls = text, error, delay, choice, blocked, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        self.calls.append(request)
        await asyncio.sleep(self.delay)
        if self.error: raise self.error
        on_text(self.text)
        reason = types.FinishReason.SAFETY if self.blocked else types.FinishReason.STOP
        return RoutedAnswer(reply=GeminiReply(text=self.text, finish_reason=reason), choice=self.choice, tries=1, first_failure_reason=None)
class FakeGem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, result="", error=None, delay=0.0):
        self.result, self.error, self.delay, self.calls = result, error, delay, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((request.user_prompt, system_prompt, model))
        await asyncio.sleep(self.delay)
        if self.error: raise self.error
        return self.result
    async def aclose(self): pass
class FakeSearch:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def search(self, q):
        return W.SearchOutcome(q, [W.SearchResult("A", "https://a.org/1", "x"), W.SearchResult("A2", "https://a.org/2", "y"),
                                   W.SearchResult("B", "https://b.com", "z")], credits_used=2)
    async def aclose(self): pass

async def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond(): return True
        await asyncio.sleep(0.05)
    return bool(cond())

# ============ 1. the speak switch in the bar
card = _InputCard(); card.show_at_global(100, 100); app.processEvents()
sp = card._options.button("speak")
shown_in = [m for m in ("vision", "writing", "code") if (card.apply_mode(m, "", False), sp.isVisibleTo(card))[1]]
check("speak switch shown in Vision, Write and Code", shown_in == ["vision", "writing", "code"], shown_in)
check("speak switch never takes focus", sp.focusPolicy() == Qt.FocusPolicy.NoFocus)
card.hide()

# ============ 2. spoken text helpers
check("no spoken 'answered by' helpers left", not hasattr(S, "answered_by_line") and not hasattr(S, "readable_model_name"))
check("files: one, two, five", (S.edited_files_line(["/r/app.py"]), S.edited_files_line(["/r/a.py", "b.py", "/r/a.py"]),
      S.edited_files_line(["a", "b", "c", "d", "e"])) == ("Edited app.py.", "Edited a.py and b.py.", "Edited a, b, c and 2 more."))
check("files: none -> empty", S.edited_files_line([]) == "")
code_text = "Changed `foo(x)` in `panel.py`.\n    x = 1\n$ ls -la\n```py\nprint(1)\n```\nAll done."
cleaned = " ".join(S.without_code(code_text).split())
check("no code: inline code, indented lines, commands and fences removed; plain names kept",
      cleaned == "Changed in panel.py. All done.", cleaned)
R = TY.TypeResult
check("Write status lines", [S.write_status_line(r, cp, rep) for r, cp, rep in [
    (R(True, TY.Method.PASTE), False, False), (R(True, TY.Method.REPLACE), False, True),
    (R(False, why_not="x"), True, False), (R(True, TY.Method.KEYS, why_not="y"), True, False),
    (R(True, TY.Method.KEYS, stopped=True), False, False), (R(False, why_not="z"), True, True),
    (R(True, TY.Method.KEYS, stopped=True, why_not="typing took too long"), True, False)]] == [
    "Draft typed into your window.", "Draft replaced.", "Couldn't type the draft, so it's on your clipboard.",
    "Typing stopped partway, so the full draft is on your clipboard.", None,
    "Not replaced, so the new version is on your clipboard.", "Typing stopped partway, so the full draft is on your clipboard."])

def run(coro): return loop.run_until_complete(coro)
async def good(t, m): return "A short summary."
async def empty(t, m): return ""
s599 = ("word " * 120)[:598] + "."
s601 = ("word " * 121)[:600] + "."
check("cutoff: 599 characters spoken whole", run(S.fit_for_speech(s599, "vision", good)) == s599)
check("cutoff: 601 characters summarised", run(S.fit_for_speech(s601, "vision", good)) == "A short summary.")
long_text = " ".join(f"Sentence number {i} is here." for i in range(40))
fb = run(S.fit_for_speech(long_text, "vision", empty))
check("summary empty -> opening sentences + 'The rest is in the bubble.'",
      fb.endswith("The rest is in the bubble.") and fb.startswith("Sentence number 0 is here.") and len(fb) <= 600 + 30, fb[-60:])
for label, gem in [("error", FakeGem(error=RuntimeError("503"))), ("timeout", FakeGem("late", delay=1.0)), ("blocked/empty", FakeGem(""))]:
    from clicky.privacy import gate as GT
    out = run(S.fit_for_speech(GT.model_reply(long_text, GT._new_serial()), "vision", S.gemini_summarizer(gem, "m", timeout_s=0.3)))
    check(f"summary {label}: the request was sent (an answer is model text, B3)", len(gem.calls) == 1, len(gem.calls))
    check(f"summary {label} -> falls back to the opening", out.endswith(S.REST_IN_BUBBLE))
gem = FakeGem("Claude fixed the test.")
from clicky.privacy import gate as GT
run(S.fit_for_speech(GT.code_text(long_text), "code", S.gemini_summarizer(gem, "gemini-fast")))  # Code mode's text (B3: CodeText)
check("summary request: fast model, says what the text is", gem.calls and gem.calls[0][2] == "gemini-fast"
      and "Claude Code's report" in gem.calls[0][0] and "no code" in gem.calls[0][1])
check("no key -> no summary call, opening spoken", run(S.fit_for_speech(long_text, "code", S.no_summary)).endswith(S.REST_IN_BUBBLE))

# Claude Code reader
def ev(**k): return {"type": "stream_event", "event": k}
def text_block(i, t): return [ev(type="content_block_start", index=i, content_block={"type": "text"}),
                              ev(type="content_block_delta", index=i, delta={"type": "text_delta", "text": t}), ev(type="content_block_stop", index=i)]
def tool_block(i, name, js): return [ev(type="content_block_start", index=i, content_block={"type": "tool_use", "name": name}),
                                      ev(type="content_block_delta", index=i, delta={"type": "input_json_delta", "partial_json": js}), ev(type="content_block_stop", index=i)]
o = ClaudeCodeOutcome(); P = _StreamParser(o)
shown = "".join(P.handle(e) for e in text_block(0, "Looking.") + tool_block(1, "Read", '{"file_path":"/r/x.py"}')
                + tool_block(1, "Edit", '{"file_path":"/r/app.py"}') + tool_block(1, "Write", '{"file_path":"/r/new.py"}')
                + tool_block(1, "Edit", '{"file_path":"/r/app.py"}') + text_block(0, "Fixed it.") + text_block(1, "Tests pass."))
check("reader: edited files in order, no repeats, reads ignored", o.edited_files == ["/r/app.py", "/r/new.py"], o.edited_files)
check("reader: closing text is the text after the last tool call", o.closing_text == "Fixed it.\n\nTests pass.", repr(o.closing_text))
check("reader: no tool lines in the text or the answer", not any(w in shown + P.answer() for w in ("Read", "Edit", "Write", "/r/")) and P.answer() == "Fixed it.\n\nTests pass.", repr(shown))

# ============ 3. end to end: the real state machine, offscreen
ov = Overlay(); sm = st.CompanionStateMachine(ov); bubble = ov._bubble
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm._persisted.voice_on = True
check("voice files found (fake programs)", not sm.voice_files.missing_for_speaking())

ANSWER = "Sure. The send button is on the right. Click it once. [POINT:900,950:send]"

async def ask(text, mode="vision", router=None, gem=None, search=None, wait_speech=True,
              speak=False, write=False, strong=False, web=False):
    """A typed question sent from the bar: `speak` is the speak switch, the rest are the buttons."""
    sm._persisted.agent_mode = mode
    sm._persisted.speak_on = speak
    sm._router = router or FakeRouter(ANSWER)
    sm._gemini = gem or FakeGem("A short summary.")
    sm._web_search = search
    before = len(says())
    ov.prompt_submitted.emit(text, None, AskOptions(strong=strong, search=web, write=write)); await asyncio.sleep(0.05)
    task = sm._current_task
    if task is not None:
        await asyncio.gather(task, return_exceptions=True)
    if wait_speech and sm._speech_tail is not None:
        await asyncio.gather(sm._speech_tail, return_exceptions=True)
    return says()[before:]

async def speaking_now(text="tell me", n=6):
    """A speak-switch answer that is still being spoken (slow fake Piper)."""
    ctl("piper_sleep", "1.5")
    body = " ".join(f"Point {i}." for i in range(n))
    await ask(text, router=FakeRouter(body), wait_speech=False, speak=True)
    ok = await wait_for(lambda: pids("piper-start") and alive(pids("piper-start")[-1]) and says() and says()[-1].startswith("Point"))
    return ok, pids("piper-start")[-1], pids("pacat-start")[-1]

async def stopped(pp, cp):
    return await wait_for(lambda: not alive(pp) and not alive(cp), timeout=4)

async def settle():
    if sm._speech_tail is not None:
        await asyncio.gather(sm._speech_tail, return_exceptions=True)
    ctl("piper_sleep", "0"); ov.dismiss(); await asyncio.sleep(0.2)

async def main():
    # --- Vision
    n = n_piper()
    out = await ask("where is send")
    check("Vision without /speak: nothing spoken", out == [] and n_piper() == n)
    GRABS.clear()
    out = await ask("where is send", speak=True)
    check("Vision /speak: just the answer, no 'Answered by', no POINT tag",
          out == ["Sure.", "The send button is on the right.", "Click it once."], out)
    check("Vision /speak: one Piper run", n_piper() == n + 1)
    g = speech_grabs()
    check("Esc grabbed while speaking, released at the end", len(g) == 1 and g[0].acquired and g[0].released, [(x.acquired, x.released) for x in g])
    check("grab deadline: 15 s margin, moved forward per sentence", g and g[0].deadline_s == 15.0 and g[0].extended > 0, g and (g[0].deadline_s, g[0].extended))
    check("bubble shows the answer as usual", bubble._label.text() == "Sure. The send button is on the right. Click it once.")
    check("bubble footer still names the model", "answered by the fast model" in bubble._footer.text(), bubble._footer.text())
    out = await ask("latest python", web=True, speak=True, search=FakeSearch())
    check("Vision /speak + /s: no sources line, no URLs", out and not any("source" in s or "Answered" in s for s in out)
          and not any("http" in s or ".org" in s for s in out), out)
    out = await ask("why", strong=True, speak=True, router=FakeRouter("Because. [POINT:none]", choice=STRONG))
    check("Vision /speak + /p: model not spoken", out == ["Because."], out)
    check("...footer still names the strong model", "answered by the strong model" in bubble._footer.text(), bubble._footer.text())
    long_answer = " ".join(f"Detail number {i} matters here." for i in range(30)) + " [POINT:none]"
    gem = FakeGem("Here is the short version. It has two parts.")
    out = await ask("explain", speak=True, router=FakeRouter(long_answer), gem=gem)
    check("long Vision answer: summary spoken instead", out == ["Here is the short version.", "It has two parts."], out)
    check("long answer: bubble still shows it all", bubble._label.text().startswith("Detail number 0") and "Detail number 29" in bubble._label.text())
    out = await ask("explain", speak=True, router=FakeRouter(long_answer), gem=FakeGem(error=RuntimeError("fast model down")))
    check("summary fails: opening sentences, then 'The rest is in the bubble.'",
          out and out[0] == "Detail number 0 matters here." and out[-1] == "The rest is in the bubble.", out[-3:])
    out = await ask("hi", speak=True, router=FakeRouter(error=RouterError("both gemini models were busy. try again in a bit.")))
    check("Vision failure: one plain failure line", out == [S.FAILED_LINE], out)
    check("failure: bubble still shows the error", bubble._label.text() == "both gemini models were busy. try again in a bit.")
    out = await ask("hi", speak=True, router=FakeRouter("Partial", blocked=True))
    check("blocked answer: failure line", out == [S.FAILED_LINE], out)

    # --- notes
    sm._persisted.voice_on = False; n = n_piper()
    out = await ask("where", speak=True)
    check("voice off: answer shown, nothing spoken, note in the bubble", out == [] and n_piper() == n
          and bubble._label.text().startswith("Sure.") and bubble._explain.text() == "Voice is turned off, so this answer wasn't spoken.", bubble._explain.text())
    sm._persisted.voice_on = True
    real_files = sm._voice_files
    class NoPiper:
        def __getattr__(self, name): return getattr(real_files, name)
        def missing_for_speaking(self): return ["piper"]
    sm._voice_files = NoPiper()
    out = await ask("where", speak=True)
    check("Piper missing: answer shown, different note", out == [] and bubble._explain.text() == "Piper isn't ready right now, so this answer wasn't spoken.", bubble._explain.text())
    sm._voice_files = real_files
    ctl("piper_die", "1")
    out = await ask("where", speak=True)
    check("Piper dies: note says it stopped working", bubble._explain.text() == "Piper stopped working, so the rest wasn't spoken.", bubble._explain.text())
    check("Piper dies: Esc grab still released", speech_grabs()[-1].released)
    ctl("piper_die", "0")

    # --- stop paths
    for name, action in [("× on the bubble", lambda: bubble.stop_requested.emit()), ("Esc (grabbed)", press_esc),
                         ("Fn+F5", sm.talk_pressed), ("tray Stop", sm.stop_voice)]:
        ok, pp, cp = await speaking_now()
        g = held()
        action()
        check(f"{name} stops /speak at once", ok and await stopped(pp, cp))
        await asyncio.sleep(0.35)  # the bubble rolls up (260 ms) before it's closed
        check(f"{name}: grab released, bubble closed", g and g[-1].released and not bubble.isVisible() and not held())
        if name == "Fn+F5":
            sm.talk_released("key"); await asyncio.gather(sm._current_task, return_exceptions=True)
        await settle()

    ok, pp, cp = await speaking_now()
    n = n_piper()
    out = await ask("next question without speak", router=FakeRouter("Quiet answer. [POINT:none]"))
    check("sending a non-/speak question cuts /speak off", ok and await stopped(pp, cp) and not held())
    check("...and the new answer is silent and shown", n_piper() == n and bubble._label.text() == "Quiet answer.")
    await settle()

    # double handling: the passive Esc reader ignores Esc while the grab holds it
    ok, pp, cp = await speaking_now()
    sm.escape_pressed()
    await asyncio.sleep(0.4)
    check("passive Esc reader does nothing while Esc is grabbed", ok and alive(pp) and bubble.isVisible())
    press_esc(); await stopped(pp, cp); await settle()

    # --- input bar while /speak talks
    ok, pp, cp = await speaking_now()
    sm.trigger_open_input(); await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)
    check("opening the bar: speech keeps going", ok and alive(pp))
    check("opening the bar: bar open, bubble hidden", ov.input_visible() and not bubble.isVisible())
    press_esc(); await asyncio.sleep(0.3)
    check("Esc with the bar open: only the bar closes, speech goes on, bubble stays hidden",
          not ov.input_visible() and alive(pp) and not bubble.isVisible() and held())
    press_esc(); await asyncio.sleep(0.05)
    check("Esc again (bar closed): speech stops", await stopped(pp, cp) and not held())
    await settle()

    # Esc can't be grabbed: still spoken; the bar's own Esc then only closes the bar
    FakeEsc.ok = False
    ok, pp, cp = await speaking_now()
    check("grab fails: answer still spoken", ok)
    sm.trigger_open_input(); await asyncio.sleep(0.05)
    ov._input_card.cancelled.emit(); sm.escape_pressed(); await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)
    check("grab fails + bar open: Esc closes only the bar", not ov.input_visible() and alive(pp))
    await asyncio.sleep(0.4)  # a separate, later Esc
    sm.trigger_open_input(); await asyncio.sleep(0.05)
    sm.escape_pressed(); ov._input_card.cancelled.emit() if ov.input_visible() else None; await asyncio.sleep(0.3)
    check("grab fails + bar open, reader first: still only the bar closes", not ov.input_visible() and alive(pp))
    await asyncio.sleep(0.6)
    sm.escape_pressed(); await asyncio.sleep(0.05)
    check("grab fails, bar closed: passive Esc stops the speech", await stopped(pp, cp))
    FakeEsc.ok = True
    await settle()

    # safety timer runs out
    ok, pp, cp = await speaking_now()
    g = held()[-1]; g.expired = True; g.on_escape(); await asyncio.sleep(0.35)  # the roll-up takes 260 ms
    check("safety timer: grab released, speech stopped, bubble closed", ok and await stopped(pp, cp) and g.released and not bubble.isVisible())
    await settle()

    # bar opened while a /speak answer is still being written: not cancelled
    ctl("piper_sleep", "0")
    sm._persisted.agent_mode = "vision"; sm._router = FakeRouter("Done thinking. [POINT:none]", delay=0.8); sm._gemini = FakeGem()
    before = len(says())
    sm._persisted.speak_on = True
    ov.prompt_submitted.emit("slow one", None, AskOptions()); await asyncio.sleep(0.05)
    task = sm._current_task
    await asyncio.sleep(0.2)
    sm.trigger_open_input(); await asyncio.sleep(0.35)  # the bar rolls the bubble up (260 ms)
    check("bar opened mid-answer: question not cancelled", not task.done() and ov.input_visible() and not bubble.isVisible())
    await asyncio.gather(task, return_exceptions=True)
    if sm._speech_tail: await asyncio.gather(sm._speech_tail, return_exceptions=True)
    check("...it finishes and is spoken; bubble stays hidden", says()[before:] == ["Done thinking."]
          and not task.cancelled() and not bubble.isVisible(), says()[before:])
    await settle()

    # a voice answer is still cut off when the bar opens (unchanged)
    ctl("piper_sleep", "1.5"); ctl("transcript", "tell me things")
    sm._persisted.agent_mode = "vision"; sm._router = FakeRouter("One. Two. Three. Four. [POINT:none]")
    n = n_piper(); before = len(says())
    sm.talk_pressed(); await asyncio.sleep(0.4); sm.talk_released("key")
    await asyncio.gather(sm._current_task, return_exceptions=True)
    ok = await wait_for(lambda: n_piper() > n and alive(pids("piper-start")[-1]))
    pp, cp = pids("piper-start")[-1], pids("pacat-start")[-1]
    vg = held()
    sm.trigger_open_input(); await asyncio.sleep(0.05)
    check("voice answer: Esc grabbed while spoken", ok and vg and vg[-1].what == "speaking")
    check("voice answer: opening the bar still cuts it off (as today)", await stopped(pp, cp) and vg[-1].released)
    check("voice answer: no 'Answered by' line, no summary", not any(s.startswith("Answered by") for s in says()[before:]))
    await settle()

    # --- Code mode
    class FakeClaude:
        def __init__(self, events=None, error=None):
            self.events, self.error, self.prompts, self.outcomes = events or [], error, [], []
        async def stream_response(self, request, outcome=None):
            self.prompts.append(request.prompt); self.outcomes.append(outcome)
            if self.error: raise self.error
            parser = _StreamParser(outcome); acc = ""
            for e in self.events:
                frag = parser.handle(e)
                if frag:
                    acc += frag; yield acc
    events = (text_block(0, "Let me look at `panel.py`.") + tool_block(1, "Edit", '{"file_path":"/w/clicky/app.py"}')
              + tool_block(1, "Edit", '{"file_path":"/w/clicky/ui/panel.py"}')
              + text_block(0, "I changed `close()` so Esc hides the panel.\n```py\ndef close(self): self.hide()\n```\nThe tests pass."))
    sm._persisted.claude_code_workspace = str(TMP)
    fc = FakeClaude(events); sm._claude_code = fc
    n = n_piper()
    out = await ask("make esc close the panel", speak=True, mode="code")
    check("Code: the prompt goes to Claude as typed", fc.prompts[-1] == "make esc close the panel", fc.prompts)
    check("Code: files first, then closing summary, no 'Answered by'",
          out == ["Edited app.py and panel.py.", "I changed so Esc hides the panel.", "The tests pass."], out)
    check("Code: no code read aloud", not any(x in " ".join(out) for x in ("def ", "self", "close(", "```")))
    check("Code: earlier 'let me look' text not spoken", not any("Let me look" in s for s in out))
    out = await ask("make esc close the panel", mode="code")
    check("Code without /speak: silent, prompt as typed", out == [] and fc.prompts[-1] == "make esc close the panel" and fc.outcomes[-1] is None)
    sm._claude_code = FakeClaude(tool_block(1, "Write", '{"file_path":"/w/x.py"}'))
    out = await ask("write x", speak=True, mode="code")
    check("Code, no text: only the edited files", out == ["Edited x.py."], out)
    sm._claude_code = FakeClaude([])
    n = n_piper()
    out = await ask("do nothing", speak=True, mode="code")
    check("Code, no text and no edits: nothing spoken, Piper never started", out == [] and n_piper() == n, (out, n_piper() - n))
    check("...and no Esc grab taken for it", not held())
    sm._claude_code = FakeClaude(error=ClaudeCodeError("claude exited with code 1: boom"))
    out = await ask("fail", speak=True, mode="code")
    check("Code failure: one plain failure line", out == [S.FAILED_LINE], out)
    long_close = " ".join(f"I updated part {i} of the code carefully." for i in range(25))
    sm._claude_code = FakeClaude(tool_block(1, "Edit", '{"file_path":"/w/a.py"}') + text_block(0, long_close))
    gem = FakeGem("Claude updated a.py in many small steps.")
    out = await ask("big change", speak=True, mode="code", gem=gem)
    check("long Code closing text: Gemini fast model summary", out == ["Edited a.py.", "Claude updated a.py in many small steps."]
          and gem.calls and "Claude Code's report" in gem.calls[0][0], out)

    # voice Code transcript sent with the speak switch on: the speak rules, Piper once
    sm._claude_code = FakeClaude(events); sm._persisted.agent_mode = "code"
    ctl("transcript", "make esc close the panel"); ctl("piper_sleep", "0")
    sm.talk_pressed(); await asyncio.sleep(0.4); sm.talk_released("key")
    await asyncio.gather(sm._current_task, return_exceptions=True)
    n = n_piper(); before = len(says())
    sm._persisted.speak_on = True
    ov.prompt_submitted.emit(ov._input_card._line_edit.text(), None, AskOptions()); await asyncio.sleep(0.05)
    await asyncio.gather(sm._current_task, return_exceptions=True)
    if sm._speech_tail: await asyncio.gather(sm._speech_tail, return_exceptions=True)
    out = says()[before:]
    check("voice Code transcript, switch on: Piper runs exactly once", n_piper() == n + 1, n_piper() - n)
    check("...with the /speak rules", out and out[0] == "Edited app.py and panel.py." and out[-1] == "The tests pass.", out)
    await settle()

    # --- Write mode
    web = T.WritingTarget(22, 998, "Opera", "Gmail", 10, 20, 1200, 900)
    other = T.WritingTarget(33, 997, "Mousepad", "notes", 0, 0, 800, 600)
    typed = []
    class FakeTyper:
        result = None; delay = 0.0
        async def activate(self, target): return True
        async def type_draft(self, target, draft, cancel, where="caret"):
            typed.append((target, draft, ov.input_visible()))
            await asyncio.sleep(FakeTyper.delay)
            return FakeTyper.result or TY.TypeResult(True, TY.Method.PASTE, draft, len(draft))
        async def replace_previous(self, previous, draft, cancel):
            return TY.TypeResult(True, TY.Method.REPLACE, draft, len(draft))
        async def rewrite_part(self, target, old, new, cancel): raise AssertionError('no rewrite expected')
        async def aclose(self): pass
    sm._typer = FakeTyper()
    DRAFT = "Hi Sam, the deploy moved to Friday. Thanks for waiting."
    sm._writing_target = web; sm._last_draft = None
    out = await ask("tell sam deploy friday", write=True, speak=True, router=FakeRouter(DRAFT, choice=STRONG))
    check("Write /speak: status then draft, no 'Written by'",
          out == ["Draft typed into your window.", "Hi Sam, the deploy moved to Friday.", "Thanks for waiting."], out)
    check("Write /speak: typed once into the remembered window", typed[-1][:2] == (web, DRAFT))
    sm._last_draft = None
    out = await ask("tell sam deploy friday", write=True, router=FakeRouter(DRAFT, choice=STRONG))
    check("Write without /speak: silent", out == [])
    sm._last_draft = None
    FakeTyper.result = TY.TypeResult(True, TY.Method.KEYS, DRAFT[:10], 10, stopped=True)
    n = n_piper()
    out = await ask("tell sam", write=True, speak=True, router=FakeRouter(DRAFT, choice=STRONG))
    check("Write: Esc stopped the typing -> nothing spoken at all", out == [] and n_piper() == n, out)
    FakeTyper.result = TY.TypeResult(False, why_not="opera was closed"); clipboard.clear(); sm._last_draft = None
    out = await ask("tell sam", write=True, speak=True, router=FakeRouter(DRAFT, choice=STRONG))
    check("Write: not typed -> says it's on the clipboard, then the draft", out[0] == "Couldn't type the draft, so it's on your clipboard." and clipboard == [DRAFT], out)
    FakeTyper.result = None; sm._last_draft = None
    long_draft = " ".join(f"Paragraph {i} of the long email says something." for i in range(20))
    out = await ask("long mail", write=True, speak=True, router=FakeRouter(long_draft, choice=STRONG), gem=FakeGem("A long email about the plan."))
    check("long Write draft: status, then summary", out == ["Draft typed into your window.", "A long email about the plan."], out)
    out = await ask("", write=True, speak=True, router=FakeRouter(DRAFT))
    check("Write with nothing typed: hint shown, nothing spoken", out == [] and bubble._label.text() == "type what to write first.", out)
    out = await ask("x", write=True, speak=True, router=FakeRouter(error=RouterError("busy")))
    check("Write failure: failure line", out == [S.FAILED_LINE], out)

    # bar opened (and focus elsewhere) while a Write /speak draft is written
    sm._writing_target = web; sm._last_draft = None
    sm._persisted.agent_mode = "writing"; sm._router = FakeRouter(DRAFT, delay=0.6, choice=STRONG); sm._gemini = FakeGem()
    before = len(says())
    sm._persisted.speak_on = True
    ov.prompt_submitted.emit("tell sam", None, AskOptions()); await asyncio.sleep(0.05)
    task = sm._current_task
    await asyncio.sleep(0.2)
    st.active_window_target = lambda: other  # the user moved to another window, then opened the bar
    sm.trigger_open_input(); await asyncio.sleep(0.05)
    await asyncio.gather(task, return_exceptions=True)
    if sm._speech_tail: await asyncio.gather(sm._speech_tail, return_exceptions=True)
    check("bar open: draft still finishes and is typed into the ORIGINAL window", typed[-1][0] == web and typed[-1][2] is True, typed[-1][:1])
    check("bar open: the bar stays on screen while typing, bubble hidden", ov.input_visible() and not bubble.isVisible())
    check("bar open: draft spoken after typing", says()[before:][:1] == ["Draft typed into your window."], says()[before:])
    await settle()

    # the screenshot step with the bar open: hidden for the shot, then restored with its text; bubble stays hidden
    import clicky.llm.prompts  # noqa
    sm._writing_target = web; sm._last_draft = None
    class AskScreen(FakeRouter):
        async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
            self.calls.append(request); await asyncio.sleep(0.5)
            text = "[NEED_SCREEN]" if not request.images else DRAFT
            on_text(text)
            return RoutedAnswer(reply=GeminiReply(text=text, finish_reason=types.FinishReason.STOP), choice=STRONG, tries=1, first_failure_reason=None)
    seen = []
    real_capture = st.cleared_region
    def capture_spy(*a):
        seen.append(ov.input_visible()); return shot
    st.cleared_region = capture_spy
    sm._router = AskScreen()
    sm._persisted.speak_on = True
    ov.prompt_submitted.emit("reply to this", None, AskOptions()); await asyncio.sleep(0.05)
    task = sm._current_task
    await asyncio.sleep(0.1)
    sm.trigger_open_input(); await asyncio.sleep(0.05)
    ov._input_card._line_edit.setText("next q"); await asyncio.sleep(0.05)
    await asyncio.gather(task, return_exceptions=True)
    if sm._speech_tail: await asyncio.gather(sm._speech_tail, return_exceptions=True)
    await asyncio.sleep(0.05)
    st.cleared_region = real_capture
    check("screenshot with the bar open: bar hidden during the shot", seen == [False], seen)
    check("...then restored with its text, bubble still hidden",
          ov.input_visible() and ov._input_card._line_edit.text() == "next q" and not bubble.isVisible())
    await settle()

    # --- nothing left behind
    await asyncio.sleep(0.3)
    left = [p for p in pids("piper-start") + pids("pacat-start") if alive(p)]
    check("no Piper or player left running", left == [], left)
    check("no Esc grab left held", held() == [])

with loop:
    loop.run_until_complete(main())
print(f"\n{sum(PASS)}/{len(PASS)} passed")
