"""End-to-end voice tests: real state machine, overlay and bubble (offscreen), with fake
microphone / whisper-cli / Piper / player programs. Checks every stop path and that Whisper and
Piper never run at the same time. No network, no sound."""
import asyncio, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

TMP = Path(tempfile.mkdtemp(prefix="voice6-", dir=sys.argv[2]))
os.environ["VOICE_DIR"] = str(TMP / "voice")
LOG = TMP / "procs.log"; LOG.write_text("")
CTL = TMP / "ctl"; CTL.mkdir()
def ctl(name, value): (CTL / name).write_text(str(value))
ctl("transcript", "hello"); ctl("whisper_sleep", "0"); ctl("piper_sleep", "0"); ctl("parec", "tone")

PY = "#!/usr/bin/env python3\nimport os, sys, time\n"
LOGW = f"def log(s):\n    open({str(LOG)!r}, 'a').write(f'{{time.time():.3f}} ' + s + '\\n')\nCTL = {str(CTL)!r}\ndef c(n): return open(CTL + '/' + n).read()\n"
def script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(PY + LOGW + body); path.chmod(0o755)

V = TMP / "voice"
script(V / "whisper/bin/whisper-cli", """
pids = [int(l.split()[2]) for l in open(%r) if ' piper-start ' in l]
alive = [p for p in pids if os.path.exists(f'/proc/{p}') and 'Z' not in open(f'/proc/{p}/stat').read().split()[2]]
log(f'whisper-start {os.getpid()}' + (' OVERLAP' if alive else ''))
time.sleep(float(c('whisper_sleep')))
print('[00:00:00.000 --> 00:00:03.000]   ' + c('transcript'))
log('whisper-end')
""" % str(LOG))
(V / "whisper/models").mkdir(parents=True); (V / "whisper/models/ggml-base.en.bin").write_text("")
script(V / "piper/venv/bin/python", """
log(f'piper-start {os.getpid()}')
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
loud = c('parec') == 'tone'
while True:
    sys.stdout.buffer.write((b'\\x10\\x27\\xf0\\xd8' if loud else b'\\0\\0\\0\\0') * 800); sys.stdout.buffer.flush(); time.sleep(0.1)
""")
script(BIN / "pacat", "log(f'pacat-start {os.getpid()}')\nn = len(sys.stdin.buffer.read())\nlog(f'pacat-end {n}')\n")
script(BIN / "pw-play", "log('pwplay ' + sys.argv[-1])\n")
os.environ["PATH"] = f"{BIN}:{os.environ['PATH']}"

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def entries(kind):
    return [l.split() for l in LOG.read_text().splitlines() if l.split()[1] == kind]
def pids(kind):
    return [int(e[2]) for e in entries(kind)]
def alive(pid):
    try:
        return open(f"/proc/{pid}/stat").read().split()[2] != "Z"
    except FileNotFoundError:
        return False
def says():
    return [" ".join(e[2:]) for e in entries("say")]

import qasync
from PyQt6.QtWidgets import QApplication
app = QApplication([])
loop = qasync.QEventLoop(app); asyncio.set_event_loop(loop)

from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
st.CompanionStateMachine.EARLY_CHECK_ON = False  # the early privacy check must not try a real look here
st.CompanionStateMachine._warm_up = lambda self: None  # no network here; the warm-up is tested in offline_speed

# Never grab the real Esc: spoken answers hold Esc, so use a fake grab that records what happened.
ESC_GRABS = []
class FakeEsc:
    ok = True
    def __init__(self, on_escape, deadline_s, what="typing"):
        self.on_escape, self.deadline_s, self.what = on_escape, deadline_s, what
        self.released, self.expired, self.extended = False, False, 0.0
        ESC_GRABS.append(self)
    def acquire(self): return FakeEsc.ok
    def extend(self, seconds): self.extended += seconds
    def release(self): self.released = True
st.EscGrab = FakeEsc
def press_esc():
    """Esc from any app while speaking: the grab gets it (the passive reader sees it too)."""
    held = [g for g in ESC_GRABS if g.what == "speaking" and not g.released]
    if held:
        held[-1].on_escape()
    sm.escape_pressed()
from clicky.config import settings
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer, RouterError
from clicky.llm import web_search as W
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

check("settings: voice dir from VOICE_DIR, talk key 63, voice on", settings.voice_dir == str(V) and settings.talk_key_code == 63 and settings.voice_enabled)
captures = []
shot = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)
def fake_capture(idx):
    captures.append(time.time()); return [shot]
st.cleared_screens = fake_capture
st.VOICE_WORK_DIR = TMP / "work"

ov = Overlay(); sm = st.CompanionStateMachine(ov); bubble = ov._bubble
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
check("voice files found (fake programs on PATH)", not sm.voice_files.missing_for_listening() and not sm.voice_files.missing_for_speaking())

FAST = ModelChoice("fast", "gemini-3.5-flash-lite", "medium", 10)
class FakeRouter:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text, error, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False):
        self.calls.append((request, system_prompt, prefer_strong))
        if self.error: raise self.error
        words = self.text.split(" ")
        for i in range(1, len(words) + 1):
            on_text(" ".join(words[:i])); await asyncio.sleep(0.01)
        return RoutedAnswer(reply=GeminiReply(text=self.text, finish_reason=types.FinishReason.STOP), choice=FAST, tries=1, first_failure_reason=None)
class FakeGem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, result): self.result = result; self.calls = []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(request); return self.result
    async def aclose(self): pass
class FakeSearch:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self): self.queries = []
    async def search(self, q):
        self.queries.append(q); return W.SearchOutcome(q, [W.SearchResult("Py", "https://python.org", "x")], credits_used=2)
    async def aclose(self): pass

pill_hidden_after_release, bubble_hidden = [], []
ANSWER = "Sure. The send button is on the right. Click it once. [POINT:900,950:send]"

async def voice_question(transcript, hold_s=0.6, router=None):
    ctl("transcript", transcript)
    sm._router = router or FakeRouter(ANSWER)
    sm.talk_pressed()
    await asyncio.sleep(hold_s)
    listening_text = ov._listening.text() if ov._listening.isVisible() else "(pill not visible)"
    bubble_hidden_while_listening = not bubble.isVisible()
    sm.talk_released("key")
    pill_hidden_after_release.append(not ov._listening.isVisible())
    bubble_hidden.append(bubble_hidden_while_listening)
    task = sm._current_task
    await asyncio.gather(task, return_exceptions=True)
    if sm._speech_tail is not None:
        await asyncio.gather(sm._speech_tail, return_exceptions=True)
    return listening_text

async def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond(): return True
        await asyncio.sleep(0.05)
    return False

async def main():
    sm._gemini = FakeGem("latest python version"); sm._web_search = FakeSearch()

    # A. vision + power mode, spoken sentence by sentence
    listening = await voice_question("Power mode, where is the send button?")
    check("listening pill with timer", listening.startswith("Listening  0:0") and listening.endswith("let go to send"), listening)
    check("pill replaces the bubble while listening, and hides on release", bubble_hidden[-1] and pill_hidden_after_release[-1])
    req, sysp, strong = sm._router.calls[0]
    check("power mode -> strong first, keyword removed from the question", strong is True and req.user_prompt == "Where is the send button?", req.user_prompt)
    await asyncio.sleep(0.3)  # the roll-down takes 260 ms
    check("bubble shows 'you said: …' then the answer",
          bubble._said.text() == "you said: Power mode, where is the send button?" and bubble._said.isVisibleTo(bubble)
          and bubble._label.text().startswith("Sure. The send button"), (bubble._said.text(), bubble._label.text()[:60]))
    wstart = float(entries("whisper-start")[0][0])
    check("screenshot taken at release, before transcribing", captures and captures[-1] <= wstart)
    check("spoken sentence by sentence, one Piper run, no POINT tag",
          says() == ["Sure.", "The send button is on the right.", "Click it once."] and len(pids("piper-start")) == 1, says())
    check("recorder stopped after release", not any(alive(p) for p in pids("parec-start")))
    check("Piper and the player exited after speaking", not any(alive(p) for p in pids("piper-start") + pids("pacat-start")))
    check("answer remembered (shared memory)", sm._memory.recent[-1].user_text == "Where is the send button?")
    check("no error sound on success", entries("pwplay") == [])

    # B. web search keyword: the fast model writes the query; footer shows it
    await voice_question("Web search, um, what's the newest python like the version?")
    check("voice search: query written by the fast model with the screenshot",
          sm._web_search.queries[-1] == "latest python version" and sm._gemini.calls[-1].images and "newest python" in sm._gemini.calls[-1].user_prompt)
    check("footer: 'searched for' + sources", "searched for: latest python version" in bubble._footer.text() and "sources:" in bubble._footer.text())
    sm._router = FakeRouter("ok. [POINT:none]")
    from clicky.llm.prefixes import ParsedPrompt
    await sm._run_vision(ParsedPrompt(__import__("gate_fakes").words("newest python"), search=True), 1, None)
    check("typed search (button): searches the text as typed, no 'searched for'",
          sm._web_search.queries[-1] == "newest python" and "searched for" not in bubble._footer.text())
    n_say = len(says())
    check("typed questions are never spoken", len(pids("piper-start")) == 2 and len(says()) == n_say)

    # C. silence: no Whisper, "didn't catch that"
    ctl("parec", "silence"); n_whisper = len(entries("whisper-start"))
    await voice_question("should not be used", hold_s=0.5)
    check("silence -> \"didn't catch that\", Whisper skipped", bubble._label.text() == "didn't catch that." and len(entries("whisper-start")) == n_whisper, bubble._label.text())
    ctl("parec", "tone")
    await voice_question("power mode")
    check("keyword with nothing after it -> asks again", bubble._label.text() == 'didn\'t catch a question after "power mode".', bubble._label.text())

    # D. Code mode: transcript into the input bar, Enter runs it; spoken only with the speak switch on
    sm._persisted.agent_mode = "code"; ov.apply_agent_mode("code", str(TMP), False)
    sm._persisted.speak_on = False
    class FakeClaude:
        def __init__(self): self.prompts = []
        async def stream_response(self, request, outcome=None):
            self.prompts.append(request.prompt)
            for chunk in ["Looking at it.", "Looking at it.\n\n› Read: x.py\n", "Looking at it.\n\n› Read: x.py\n\nFixed the test. All green."]:
                yield chunk; await asyncio.sleep(0.01)
    sm._claude_code = FakeClaude()
    n_piper = len(pids("piper-start"))
    await voice_question("Power mode, fix the failing test.")
    card = ov._input_card
    check("Code mode: keywords removed, transcript in the input bar to edit", card.isVisible() and card._line_edit.text() == "Fix the failing test." and sm.state == st.CompanionState.AWAITING_PROMPT, card._line_edit.text())
    check("Code mode: nothing sent before Enter", sm._claude_code.prompts == [])
    card._line_edit.setText("Fix the failing test in x.py"); card._line_edit.returnPressed.emit()
    await asyncio.gather(sm._current_task, return_exceptions=True)
    await asyncio.sleep(0.3)
    check("Enter runs the edited text", sm._claude_code.prompts == ["Fix the failing test in x.py"])
    check("voice Code transcript, speak switch off: silent", len(pids("piper-start")) == n_piper, len(pids("piper-start")) - n_piper)
    sm._persisted.speak_on = True; n_say = len(says())
    await voice_question("Fix the failing test.")
    card._line_edit.returnPressed.emit()
    await asyncio.gather(sm._current_task, return_exceptions=True)
    for _ in range(100):
        if len(says()) > n_say and not sm._is_speaking(): break
        await asyncio.sleep(0.05)
    spoken_now = says()[n_say:]
    check("voice Code transcript, speak switch on: the speak rules (closing report, no tool lines), Piper once",
          spoken_now and "Fixed the test." in " ".join(spoken_now) and not any("Read" in x for x in spoken_now)
          and len(pids("piper-start")) == n_piper + 1, spoken_now)
    sm._persisted.speak_on = False
    ov.show_input(); card._line_edit.setText("typed code question"); card._line_edit.returnPressed.emit()
    await asyncio.gather(sm._current_task, return_exceptions=True)
    check("typed Code mode question with the switch off is not spoken", len(pids("piper-start")) == n_piper + 1)
    sm._persisted.agent_mode = "vision"; ov.apply_agent_mode("vision", str(TMP), False)

    # E. errors: bubble message + "error" sound (no Piper run needed)
    n_piper = len(pids("piper-start"))
    await voice_question("what is this", router=FakeRouter(error=RouterError("both gemini models were busy. try again in a bit.")))
    await asyncio.sleep(0.3)  # the roll-down takes 260 ms
    check("router error: message under 'you said', error sound played",
          bubble._said.text() == "you said: what is this" and bubble._said.isVisibleTo(bubble)
          and bubble._label.text() == "both gemini models were busy. try again in a bit." and entries("pwplay") and entries("pwplay")[-1][2].endswith("error.wav"))
    check("error sound without starting Piper", len(pids("piper-start")) == n_piper)

    # F. stop paths while an answer is being spoken
    ctl("piper_sleep", "2")
    long_answer = "One. Two. Three. Four. Five. [POINT:none]"
    async def speaking():
        ctl("transcript", "tell me something")
        sm._router = FakeRouter(long_answer)
        sm.talk_pressed(); await asyncio.sleep(0.4); sm.talk_released("key")
        await asyncio.gather(sm._current_task, return_exceptions=True)
        ok = await wait_for(lambda: pids("piper-start") and alive(pids("piper-start")[-1]) and says()[-1] == "One.")
        return ok, pids("piper-start")[-1], pids("pacat-start")[-1]
    async def stopped(pp, cp):
        return await wait_for(lambda: not alive(pp) and not alive(cp), timeout=3)

    for name, action in [
        ("Esc (from any app)", press_esc),
        ("closing the bubble", lambda: bubble.stop_requested.emit()),
        ("input bar hotkey", sm.trigger_open_input),
        ("tray 'stop listening / speaking'", sm.stop_voice),
    ]:
        ok, pp, cp = await speaking()
        grab = next((g for g in reversed(ESC_GRABS) if g.what == "speaking"), None)
        action()
        check(f"{name} stops Piper and playback mid-answer", ok and await stopped(pp, cp))
        check(f"{name}: Esc was grabbed while speaking and is released", grab is not None and grab.released)
        ov.dismiss(); await asyncio.sleep(0.1)

    ok, pp, cp = await speaking()
    n_w = len(entries("whisper-start"))
    ctl("transcript", "next question")
    sm._router = FakeRouter("Short. [POINT:none]")
    sm.talk_pressed()
    piper_dead = await stopped(pp, cp)
    await asyncio.sleep(0.3); sm.talk_released("key")
    await asyncio.gather(sm._current_task, return_exceptions=True)
    check("talk key during speech: Piper killed first, then a new question", ok and piper_dead and len(entries("whisper-start")) == n_w + 1)
    await asyncio.gather(sm._speech_tail, return_exceptions=True) if sm._speech_tail else None

    # stop paths while listening and while transcribing
    for name, action in [("Esc", sm.escape_pressed), ("closing the bubble", lambda: bubble.stop_requested.emit()),
                         ("input bar hotkey", sm.trigger_open_input), ("tray stop", sm.stop_voice)]:
        sm.talk_pressed(); await asyncio.sleep(0.4)
        rec = pids("parec-start")[-1]
        action()
        check(f"{name} while listening stops the recorder", await wait_for(lambda: not alive(rec), 3) and sm._listener is None)
        check(f"{name} while listening hides the pill", not ov._listening.isVisible())
        ov.dismiss(); await asyncio.sleep(0.1)
    ctl("whisper_sleep", "5")
    for name, action in [("Esc", sm.escape_pressed), ("talk key again", sm.talk_pressed)]:
        sm.talk_pressed(); await asyncio.sleep(0.3); sm.talk_released("key")
        ok = await wait_for(lambda: entries("whisper-start") and alive(pids("whisper-start")[-1]), 3)
        wp = pids("whisper-start")[-1]
        action()
        check(f"{name} while transcribing kills Whisper", ok and await wait_for(lambda: not alive(wp), 3))
        ov.dismiss(); await asyncio.sleep(0.2)
    ctl("whisper_sleep", "0")

    # safety nets reach the state machine
    sm._router = FakeRouter("Fine. [POINT:none]")
    sm.talk_pressed(); await asyncio.sleep(0.3)
    sm._on_auto_stop("silence"); await asyncio.sleep(0.1)
    await asyncio.gather(sm._current_task, return_exceptions=True)
    check("silence safety net: finishes the question with a note", "2 minutes of silence" in bubble._footer.text() or "2 minutes of silence" in sm._overlay._bubble._footer.text())
    if sm._speech_tail: await asyncio.gather(sm._speech_tail, return_exceptions=True)
    sm.talk_pressed(); await asyncio.sleep(0.3); sm.talk_released("lost")
    await asyncio.gather(sm._current_task, return_exceptions=True)
    check("lost release: still transcribes and answers, with a note", "release was missed" in bubble._footer.text())
    if sm._speech_tail: await asyncio.gather(sm._speech_tail, return_exceptions=True)

    # memory summary reaches the system prompt; voice off in the tray ignores the key
    from clicky.privacy import gate as GT
    sm._memory.summary = GT.model_reply("user is fixing clicky's voice feature", GT._new_serial())  # a gated answer (B3)
    await voice_question("and now?")
    check("memory summary sent in the system prompt", "user is fixing clicky's voice feature" in sm._router.calls[0][1])
    sm.set_voice_on(False); n_rec = len(pids("parec-start")); sm.talk_pressed(); await asyncio.sleep(0.3)
    check("voice off: talk key ignored", len(pids("parec-start")) == n_rec and sm._listener is None)
    sm.set_voice_on(True)

    # quitting mid-answer
    ok, pp, cp = await speaking()
    await sm.aclose()
    check("quitting stops Piper and playback", ok and await stopped(pp, cp))
    sm.talk_pressed(); await asyncio.sleep(0.3); rec = pids("parec-start")[-1]
    await sm.aclose()
    check("quitting while listening stops the recorder", await wait_for(lambda: not alive(rec), 3))
    check("quitting while listening hides the pill", not ov._listening.isVisible())

    check("Whisper and Piper never ran at the same time", "OVERLAP" not in LOG.read_text())
    leftovers = [p for p in pids("parec-start") + pids("piper-start") + pids("pacat-start") + pids("whisper-start") if alive(p)]
    check("no voice process left running", leftovers == [], leftovers)
    check("no audio files left behind", list((TMP / "work").glob("*.wav")) == [])

with loop:
    loop.run_until_complete(main())
print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
