"""Math on paper (Vision): a solution or a fix shows stacked fractions, raised powers, lowered subscripts, the
root and times signs; quick facts and chat stay as they are; the voice and memory stay plain; the switch turns it off.
Fake model only: no screen grabs, no network, nothing typed."""
import asyncio
import logging
import os
import sys

sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Logs(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, record): self.lines.append(record.getMessage())
LOGS = Logs(); logging.getLogger().addHandler(LOGS); logging.getLogger().setLevel(logging.INFO)

from clicky.config import settings
from clicky.llm import answer_shape as A
from clicky.llm import math_display as MD
import json, tempfile
from pathlib import Path
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # the working window checked clear (fake); no real screen look
st.CompanionStateMachine._warm_up = lambda self: None  # no network here
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

class FakeEsc:
    def __init__(self, *a, **k): self.released = False
    def acquire(self): return True
    def extend(self, s): pass
    def release(self): self.released = True
st.EscGrab = FakeEsc
st.active_window_target = lambda: None
async def fake_clip(text): return True
st.set_clipboard_text = fake_clip
shot = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), gate_fakes.jpeg(), 1600, 900, True)
st.cleared_screens = lambda i: [shot]   # a made-up picture: never the real desktop
st.cleared_region = lambda *a: shot
st._monitor_index_at_cursor = lambda: 1

FASTM, STRONGM = settings.gemini_fast_model, settings.gemini_model
PHYS_Q = "a 2 kg cart is pushed with 6 N for 3 s from rest, find the final velocity"
ERR_Q = "i get this error on this line, what is wrong"
SOLUTION = ("[SHAPE:solution]\ngiven: m = 9.1*10^-31 kg, v_0 = 3 m/s^2\na = F / m = 6 / 2 = 3 m/s^2\n"
            "F = (m*v)/(2*t) = 4 N\nt = sqrt(2*h/g)\nv_1 = v_0 + a t = 0 + 3 * 3 = 9 m/s\nfinal answer: v_1 = 9 m/s\n[POINT:none]")
FIX = ("[SHAPE:fix]\nthe ratio is wrong: use x = (a*b)/(c*d), squared as x^2.\nnow: x = (a*b)/(c*d)\n"
       "change to: x = (a*b)/(c*d) * k**2\n[POINT:none]")
QUICK = "[SHAPE:fact]\nabout 6/5 of that, 10^3 or so. [POINT:none]"

class Router:
    """A fake model that only gives the shaped reply when the system prompt asks for shapes."""
    def __init__(self, text=None): self.text, self.calls = text, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        q = str(request.user_prompt)
        self.calls.append((request, str(system_prompt), prefer_strong))
        shaped = "answer shapes." in str(system_prompt)
        text = self.text or (SOLUTION if "cart" in q else FIX if "error" in q else QUICK if shaped else "ok. [POINT:none]")
        if not shaped: text = "ok. [POINT:none]"
        for i in range(8, len(text) + 8, 8): on_text(text[:i])   # streamed in pieces
        role, model = ("strong", STRONGM) if prefer_strong else ("fast", FASTM)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), ModelChoice(role, model, "low", 10), 1, None)

class Gem:
    CHECKS_SEAL = True
    def __init__(self, verdict="easy"): self.verdict, self.calls = verdict, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((model, str(system_prompt)[:30], len(request.images)))
        if "search query" in system_prompt: return "latest python"
        if "hard or easy" in system_prompt: return self.verdict
        return "1: instruction"
    async def aclose(self): pass

class Search:
    CHECKS_SEAL = True
    def __init__(self): self.queries = []
    async def search(self, q):
        from clicky.llm import web_search as W
        self.queries.append(str(q)); return W.SearchOutcome(q, [W.SearchResult("Phys", "https://example.org", "g is 9.80665")], credits_used=2)
    async def aclose(self): pass

class NoTyper:
    async def type_draft(self, *a): raise AssertionError("must not type")
    async def replace_previous(self, *a): raise AssertionError("must not type")
    async def aclose(self): pass

class FakeSpeech:
    started = False
    def __init__(self): self.fed, self.final, self.ended = [], None, False
    def feed(self, t): self.fed.append(t); FakeSpeech.started = True
    def end(self, final=None): self.final, self.ended = final, True

ov = Overlay(); ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm = st.CompanionStateMachine(ov); sm._typer = NoTyper(); bubble = ov._bubble
shown = []
_real_show = ov.update_bubble_text
ov.update_bubble_text = lambda t: (shown.append(t), _real_show(t))
loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
SAID = []
sm._say = lambda text: SAID.append(text)   # what the speak switch would read out
ENDS = []
sm._end_speech = lambda speech, final, error: ENDS.append((speech, final, error))
sm._memory.clear()

def typed(text, router=None, gem=None, search=None, speak=False, memory_clear=True, **opts):
    if memory_clear: sm._memory.clear()
    shown.clear(); SAID.clear(); ENDS.clear()
    sm._persisted.agent_mode = "vision"; sm._router = router or Router(); sm._gemini = gem or Gem(); sm._web_search = search
    sm._persisted.speak_on = speak; sm._persisted.voice_on = True
    sm._voice_files = type("VF", (), {"missing_for_speaking": lambda self: [], "error_sound": Path("/nonexistent")})()
    ov.prompt_submitted.emit(text, None, AskOptions(**opts)); app.processEvents()
    if sm._current_task is not None:
        loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
    return sm._router

class Listener:
    transcript = ""
    def __init__(self, *a, **k): self.seconds_recorded = 0
    async def start(self): pass
    async def cancel(self): pass
    async def finish(self): return Listener.transcript
st.VoiceListener = Listener
VOICE_FILES = type("VF", (), {"missing_for_listening": lambda self: [], "missing_for_speaking": lambda self: [],
                              "whisper_cli": Path("/nonexistent"), "whisper_model": Path("/nonexistent"),
                              "error_sound": Path("/nonexistent")})()
sm._play_error_sound = lambda: None
def voice(transcript, router=None, gem=None, search=None):
    sm._voice_files = VOICE_FILES
    shown.clear(); SAID.clear(); ENDS.clear(); ov.dismiss(); app.processEvents(); sm._memory.clear()
    FakeSpeech.started = False; sp = FakeSpeech()
    sm._new_spoken_answer = lambda kind="voice": sp
    sm._persisted.agent_mode = "vision"; sm._router = router or Router(); sm._gemini = gem or Gem(); sm._web_search = search
    sm._persisted.voice_on = True
    Listener.transcript = transcript
    sm.talk_pressed(); sm.talk_released("key")
    loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
    return sp

SYMS = "\u2500\u2070\u00b9\u00b2\u00b3\u2074\u207b\u2080\u2081\u221a\u00d7"   # stacked line, raised / lowered, root, times
BAR = "\u2500"
def aligned(text):
    """Every stacked fraction: top and bottom sit inside the divider run, nothing else is in the top/bottom row."""
    L = text.split("\n"); found = 0
    for i, line in enumerate(L):
        if BAR not in line or i == 0 or i + 1 >= len(L): continue
        top, bot = L[i - 1], L[i + 1]
        runs, s = [], None
        for k, ch in enumerate(line + " "):
            if ch == BAR and s is None: s = k
            if ch != BAR and s is not None: runs.append((s, k)); s = None
        inside = lambda row: all(any(a <= k < b for a, b in runs) for k, ch in enumerate(row) if ch != " ")
        if not (inside(top) and inside(bot)): return False
        if not all(row[a:b].strip() for a, b in runs for row in (top, bot)): return False
        found += len(runs)
    return found > 0

# ---------- 1. the converter on its own
out = MD.render("a = F / m = 6 / 2 = 3 m/s^2")
check("1a. a fraction is stacked: top, divider, bottom, with 'a =' and '= result' on the middle row",
      len(out.split("\n")) == 3 and out.split("\n")[1].startswith("a = ") and out.split("\n")[1].endswith("= 3 m/s\u00b2") and aligned(out), out)
out = MD.render("F = (m*v)/(2*t) = 4 N")
check("1a. a bracketed fraction loses its outer brackets and is stacked", "m\u00d7v" in out.split("\n")[0] and "2\u00d7t" in out.split("\n")[2] and aligned(out), out)
out = MD.render("x = (a/b)/(c/d)")
check("1a. a fraction inside a fraction keeps the inner one inline", "a/b" in out and aligned(out), out)
check("1b. powers: 10^-31, m/s^2, x^2", MD.render("m = 9.1*10^-31 kg, m/s^2, x^2") == "m = 9.1\u00d710\u207b\u00b3\u00b9 kg, m/s\u00b2, x\u00b2")
check("1b. subscripts: v_0, v_1", MD.render("v_0 + v_1 = 2") == "v\u2080 + v\u2081 = 2")
check("1b. a square root and the times sign", MD.render("t = sqrt(2*g) and 3 * 4") == "t = \u221a(2\u00d7g) and 3 \u00d7 4")
check("1b. a simple root has no brackets", MD.render("sqrt(x) = 3") == "\u221ax = 3")
check("1b. a power with no raised form stays as written", MD.render("x^q = 1") == "x^q = 1")
check("1b. a unit is not a fraction", MD.render("v = 5 m/s") == "v = 5 m/s" and MD.render("v = 5 m/s2") == "v = 5 m/s2")
check("1b. two names stack after an equals sign (v = d/t)", BAR in MD.render("v = d/t"))
check("1b. words and paths with a slash are left alone", MD.render("use and/or a/b, see src/app/main.py") == "use and/or a/b, see src/app/main.py")
check("1b. **kwargs is not a times sign", MD.render("f(**kwargs) = 1") == "f(**kwargs) = 1")
check("1b. a snake_case name is not a subscript", MD.render("file_1 = my_var") == "file_1 = my_var")
code = "now: x = (a*b)/(c*d) * k^2\nchange to: y = a*b/c^2"
check("1c. the fix shape's two code lines are never changed", MD.render(code) == code)
check("1c. streaming: the unfinished last line stays as written", MD.render("a = 1/2\nb = (c*d)/(e", final=False).endswith("b = (c*d)/(e") and BAR in MD.render("a = 1/2\nb = (c*d)/(e", final=False))
check("1c. applies: only the solution and fix shapes",
      MD.applies("solution", "") and MD.applies("fix", "") and not MD.applies("fact", "") and not MD.applies("draft", "") and not MD.applies("other", ""))
check("1c. applies: untagged text with many equation lines counts as a solution; one line does not",
      MD.applies(None, "a = 1\nb = 2\nc = 3\nd = 4") and not MD.applies(None, "a = 1"))
check("1c. the character maps pair up (same length)", len(settings.math_sup_from) == len(settings.math_sup_to) and len(settings.math_sub_from) == len(settings.math_sub_to))
settings.math_display_on = False
check("1e. switch off: applies() is false for every shape", not MD.applies("solution", "") and not MD.applies("fix", "") and not MD.applies(None, "a = 1\nb = 2\nc = 3"))
settings.math_display_on = True

# ---------- 2. through the state machine (fake model)
bubble_font = lambda: ov._bubble._label.styleSheet()
r = typed(PHYS_Q)
final = shown[-1]
check("a. a worked solution with fractions comes out stacked and lined up", aligned(final) and final.count(BAR) > 0, final)
check("a. ...with 'a =' and '= 3 m/s\u00b2' on the middle row", any(l.startswith("a = ") and l.endswith("= 3 m/s\u00b2") for l in final.split("\n")), final)
check("b. powers, subscripts, the root and the times sign are used",
      all(p in final for p in ("10\u207b\u00b3\u00b9", "m/s\u00b2", "v\u2080", "v\u2081", "\u221a(2\u00d7h/g)", "3 \u00d7 3")), final)
check("b. ...and no plain ^, _0 or sqrt( is left", "^" not in final and "_0" not in final and "sqrt(" not in final)
check("a. the bubble switches to the monospace font for the solution", settings.math_mono_family in bubble_font(), bubble_font())
r = typed(ERR_Q)
final = shown[-1]
check("a/c. a fix: the two code lines are exactly as written", "now: x = (a*b)/(c*d)" in final and "change to: x = (a*b)/(c*d) * k**2" in final, final)
check("a/b. ...and its prose line is stacked with x\u00b2", aligned(final) and "x\u00b2" in final, final)
r = typed("what is a ratio")
check("c. a quick fact is unchanged", shown[-1] == "about 6/5 of that, 10^3 or so.", shown[-1])
check("c. ...and the bubble is back in the normal font", bubble_font() == "", bubble_font())
r = typed("hello", router=Router(text="[SHAPE:other]\nsure, x = 6/5 and 2*3 and 10^3. [POINT:none]"))
check("c. normal chat (shape other) is unchanged", shown[-1] == "sure, x = 6/5 and 2*3 and 10^3.", shown[-1])
r = typed("hello", router=Router(text="so x = 6/5 and 2*3 and 10^3. [POINT:none]"))
check("c. normal chat with no tag at all is unchanged", shown[-1] == "so x = 6/5 and 2*3 and 10^3.", shown[-1])

# d. the voice
r = typed(PHYS_Q, speak=True)
check("d. typed + speak: the spoken text is the one short line, no stacked fractions or math symbols",
      SAID == [settings.spoken_line_solution] and not any(c in SAID[0] for c in SYMS + "^"), SAID)
r = typed(ERR_Q, speak=True)
check("d. a fix: the one short line, no math symbols", SAID == [settings.spoken_line_fix] and not any(c in SAID[0] for c in SYMS), SAID)
sp = voice(PHYS_Q)
check("d. voice: nothing is fed to Piper while the solution streams", sp.fed == [], sp.fed)
check("d. voice: Piper gets only the short line, with no stacked fractions or math symbols",
      len(ENDS) == 1 and ENDS[0][1] == settings.spoken_line_solution and not any(c in ENDS[0][1] for c in SYMS), ENDS)
check("d. voice: the bubble still shows the stacked solution", aligned(shown[-1]))
r = typed(PHYS_Q)
r = typed("now do part b", memory_clear=False)
hist = r.calls[0][0].history
check("d. memory holds the plain math, never the stacked text",
      "a = F / m = 6 / 2" in hist[0].assistant_text and not any(c in hist[0].assistant_text for c in SYMS), hist[0].assistant_text[:80])

# e. the switches
settings.math_display_on = False
r = typed(PHYS_Q)
final = shown[-1]
check("e. switch off: the solution is shown exactly as written", all(p in final for p in ("a = F / m = 6 / 2 = 3 m/s^2", "10^-31", "v_0", "sqrt(2*h/g)", "3 * 3")) and not any(c in final for c in SYMS), final)
check("e. switch off: the normal font stays", bubble_font() == "", bubble_font())
r = typed(ERR_Q)
check("e. switch off: the fix is shown exactly as written", "x = (a*b)/(c*d), squared as x^2." in shown[-1] and not any(c in shown[-1] for c in SYMS), shown[-1])
settings.math_display_on = True
settings.math_mono_on = False
r = typed(PHYS_Q)
check("e. mono switch off: still stacked, but the normal font", BAR in shown[-1] and bubble_font() == "", bubble_font())
settings.math_mono_on = True
settings.math_display_shapes = "fix"
r = typed(PHYS_Q)
check("e. the shape list: only a fix when it says only fix (a solution stays plain)", BAR not in shown[-1] and "3 * 3" in shown[-1], shown[-1])
settings.math_display_shapes = "solution,fix"
r = typed(PHYS_Q)
check("e. switched back on: stacked again", BAR in shown[-1])

check("log lines hold no screen text or question text", not any(w in l for l in LOGS.lines for w in ("cart", "velocity", "9.1", "sqrt", "squared")))

n = sum(PASS)
print(f"{n}/{len(PASS)} passed")
