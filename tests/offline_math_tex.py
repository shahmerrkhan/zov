"""Typeset math (Vision): a solution, a fix or any answer with $...$ math is drawn as equation pictures in the bubble;
the voice, the memory and the follow-up context get readable plain text; unparseable math falls back to text;
wide equations scroll sideways and tall answers up and down; short answers and chat are unchanged; the switch
turns it off. Fake model only: no screen grabs, no network, nothing typed."""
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
from clicky.llm import math_tex as MT
import json, re, tempfile, time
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
SOL = ("[SHAPE:solution]\ngiven: $m = 2\\,\\mathrm{kg}$, $F = 6\\,\\mathrm{N}$, $t = 3\\,\\mathrm{s}$\n"
       "$a = \\frac{F}{m} = \\frac{6}{2} = 3\\,\\mathrm{m/s^2}$\n"
       "so $v_1 = v_0 + a t = 0 + 3 \\times 3 = 9\\,\\mathrm{m/s}$ and $\\sqrt{x^2+y^2}$ with $\\alpha$\n"
       "final answer: $v_1 = 9\\,\\mathrm{m/s}$\n[POINT:none]")
BAD = "[SHAPE:solution]\nthe value is $\\frac{1}{$ and also $\\badcommand{x}$ and $x^^2$ here.\n[POINT:none]"
FIX = ("[SHAPE:fix]\nthe ratio is wrong: use $x = \\frac{a b}{c d}$.\nnow: echo $HOME and $PATH $x$\n"
       "change to: echo $HOME $PATH $y$\n[POINT:none]")
FACT = "[SHAPE:fact]\nabout $\\frac{6}{5}$ of that. [POINT:none]"
PHYS_Q = "a 2 kg cart is pushed with 6 N for 3 s from rest, find the final velocity"
ERR_Q = "i get this error on this line, what is wrong"
class Router:
    """A fake model that only gives the shaped reply when the system prompt asks for shapes."""
    def __init__(self, text=None): self.text, self.calls = text, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        q = str(request.user_prompt)
        self.calls.append((request, str(system_prompt), prefer_strong))
        shaped = "answer shapes." in str(system_prompt)
        text = self.text or (SOL if "cart" in q else FIX if "error" in q else FACT if shaped else "ok. [POINT:none]")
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


# ---------- helpers for bubble-only checks
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QScrollBar
AREA = QRect(0, 0, 1920, 1080)
def fresh(math=True):
    b = ResponseBubble(); b.show_at_top_centre(AREA); b.restore_now(); b.set_math(math); return b
def settle(b):
    for _ in range(4): app.processEvents()
from clicky.ui.response_bubble import ResponseBubble
from clicky.ui import response_bubble as RB
BADCHARS = ("$", "\\", "base64", "data:image", "<img", "￼")
def clean(t): return not any(c in t for c in BADCHARS)

# ---------- 1. the module on its own
LAT = r"a = \frac{F}{m} = \frac{6}{2} = 3\,\mathrm{m/s^2}"
pic = MT.render(LAT, 16.5, "#f2f3f5", 1.0)
check("a. an equation gives a non-empty picture (PNG)", pic is not None and pic.png[:8] == b"\x89PNG\r\n\x1a\n" and len(pic.png) > 300, pic and len(pic.png))
check("a. ...of a sensible size (wider than tall, 1.1x text: not tiny, not huge)",
      pic is not None and 60 < pic.width < 400 and 18 < pic.height < 90, pic and (pic.width, pic.height))
pic2 = MT.render(LAT, 16.5, "#f2f3f5", 2.0)
check("a. HiDPI: at scale 2 the picture has twice the pixels but the same layout size",
      pic2 is not None and abs(pic2.width - pic.width) <= 3 and abs(pic2.height - pic.height) <= 3 and len(pic2.png) > len(pic.png) and pic2.scale == 2.0,
      pic2 and (pic2.width, pic2.height))
from PyQt6.QtGui import QImage
img = QImage.fromData(pic2.png)
check("a. ...the PNG really is scale x the layout size", abs(img.width() - 2 * pic2.width) <= 3 and abs(img.height() - 2 * pic2.height) <= 3, (img.width(), img.height()))
def mostly(img, rgb):
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() > 200: return (c.red(), c.green(), c.blue())
    return None
check("a. the picture is transparent with the text colour, not black or white",
      img.pixelColor(0, 0).alpha() == 0 and mostly(img, None) is not None and abs(mostly(img, None)[0] - 0xf2) < 40, mostly(img, None))
red = QImage.fromData(MT.render(LAT, 16.5, "#ff0000", 1.0).png)
check("a. a colour from config is used", (lambda c: c and c[0] > 200 and c[1] < 60)(mostly(red, None)), mostly(red, None))
MT.clear_cache(); MT.render(LAT, 16.5, "#f2f3f5", 1.0)
t0 = time.time(); MT.render(LAT, 16.5, "#f2f3f5", 1.0); fast = time.time() - t0
check("a. a repeated equation comes from the cache (instant, one entry)", fast < 0.005 and MT.cache_size() == 1, (fast, MT.cache_size()))
settings.math_tex_cache_max = 3
for k in range(6): MT.render(f"x_{k} = {k}", 16.5, "#f2f3f5", 1.0)
check("f. the cache size comes from config (old ones dropped)", MT.cache_size() == 3, MT.cache_size())
settings.math_tex_cache_max = 200
small = MT.render("x", 12, "#fff", 1.0); big = MT.render("x", 24, "#fff", 1.0)
check("f. the equation size comes from config (bigger px, bigger picture)", big.height > small.height and big.width > small.width, (small.height, big.height))

for bad in (r"\frac{1}{", r"\badcommand{x}", r"x^^2", r"\begin{foo}", ""):
    check(f"b. unparseable {bad!r}: no picture, readable text, no dollars or backslashes",
          MT.render(bad, 16.5, "#fff", 1.0) is None and clean(MT.latex_to_plain(bad)), MT.latex_to_plain(bad))
check("b. plain forms: fractions, powers, subscripts, roots, Greek, units, times",
      MT.latex_to_plain(r"\frac{F}{m}") == "F/m" and MT.latex_to_plain(r"x^2") == "x²" and MT.latex_to_plain(r"v_0") == "v₀"
      and MT.latex_to_plain(r"\sqrt{x}") == "√x" and MT.latex_to_plain(r"\alpha + \Delta t") == "α + Δ t"
      and MT.latex_to_plain(r"10^{-31}\,\mathrm{kg}") == "10⁻³¹ kg" and MT.latex_to_plain(r"3 \times 4") == "3 × 4"
      and MT.latex_to_plain(r"\frac{a+b}{c}") == "(a+b)/c", MT.latex_to_plain(r"\frac{a+b}{c}"))
check("b. money and lone dollars are not math", [p.kind for p in MT.pieces("it costs $5 and $6 ok")] == ["text"] and MT.to_plain("it costs $5 and $6 ok") == "it costs $5 and $6 ok")
check("b. text with no math comes back unchanged", MT.to_plain("plain 6/5 text, x^2 and v_0") == "plain 6/5 text, x^2 and v_0")
check("b. a dollar escaped with a backslash is a dollar", MT.to_plain(r"pay \$5 for $x^2$") == "pay $5 for x²", MT.to_plain(r"pay \$5 for $x^2$"))
code = "now: echo $HOME and $x$ and $y_1$\nchange to: echo $PATH"
check("c. the fix's code lines are never changed", MT.to_plain(code) == code and not MT.has_math(code), MT.to_plain(code))
check("c. unfinished math (streaming) reads as text, then is held back from the voice",
      clean(MT.to_plain(r"so $\frac{a}{b") ) and MT.stream_plain(r"so $\frac{a}{b") == "so " and MT.stream_plain(r"so $x$ and $\sq") == "so x and ", (MT.to_plain(r"so $\frac{a}{b"), MT.stream_plain(r"so $x$ and $\sq")))

# lazy: matplotlib is not loaded by importing the app's modules (separate process)
import subprocess
probe = subprocess.run([sys.executable, "-c",
    "import sys, os; os.environ['QT_QPA_PLATFORM']='offscreen'; sys.path.insert(0, sys.argv[1]); "
    "import clicky.llm.math_tex, clicky.ui.response_bubble, clicky.state; "
    "print('matplotlib' in sys.modules)", sys.argv[1]], capture_output=True, text=True, env={**os.environ, "GEMINI_API_KEY": "fake"})
check("2. matplotlib is not imported at start-up (only when math shows up)", probe.stdout.strip().endswith("False"), (probe.stdout[-80:], probe.stderr[-200:]))

# ---------- 2. in the bubble
b = fresh(); settle(b)
b.set_text("sure, here you go."); settle(b)
check("d. a short answer: plain label, no pictures, fixed 560 px wide, no scrollbars",
      not b._rich and b._label.width() == RB.WRAP_WIDTH == 560 and not b._scroll.horizontalScrollBar().isVisible()
      and not b._scroll.verticalScrollBar().isVisible() and b.text() == "sure, here you go.", (b._label.size(), b._rich))
short_size = b.size()
b.set_text("it costs $5 and $6, and 6/5 x^2 v_0 stay as written."); settle(b)
check("d. normal chat with dollars and plain math is shown exactly as written", not b._rich and b.text() == "it costs $5 and $6, and 6/5 x^2 v_0 stay as written.", b.text())
plain_size = b.size()
b2 = ResponseBubble(); b2.show_at_top_centre(AREA); b2.restore_now(); b2.set_text("sure, here you go."); settle(b2)
check("d. ...and the bubble is the same size as one that never heard of math", b.size().width() == b2.size().width() and short_size == b2.size(), (short_size, b2.size()))
b.set_math(False); b.set_text("keep $x^2$ as typed in a draft"); settle(b)
check("d. a draft (math off for it) is shown exactly as it will be typed, dollars and all", not b._rich and b.text() == "keep $x^2$ as typed in a draft", b.text())

b = fresh()
b.set_text("the value is $a = \\frac{F}{m}$ so it is $3\\,\\mathrm{m/s^2}$ ok"); settle(b)
check("a. an answer with math draws pictures in a rich label; text() is readable plain text",
      b._rich and "<img" in b._label.text() and b.text() == "the value is a = F/m so it is 3 m/s² ok", b.text())
check("a. ...with no scrollbars when it all fits", not b._scroll.horizontalScrollBar().isVisible() and not b._scroll.verticalScrollBar().isVisible()
      and b._label.width() == RB.WRAP_WIDTH)

# d2. prose still wraps next to equations
prose = " ".join(["this is a long sentence of ordinary words"] * 8)
b.set_text(f"given $x = 2$ and {prose} then $y = \\frac{{x}}{{2}}$."); settle(b)
lines = b._label.text().split("<br>")
metrics = b._label.fontMetrics()
check("d. prose in a solution still wraps (several lines)", b._rich and len(lines) >= 4, len(lines))
check("d. ...and no wrapped prose line is wider than the answer area", b._label.width() == RB.WRAP_WIDTH and not b._scroll.horizontalScrollBar().isVisible()
      and all(metrics.horizontalAdvance(re.sub(r"<[^>]*>", "", l).replace("&nbsp;", " ")) <= RB.WRAP_WIDTH for l in lines),
      [metrics.horizontalAdvance(re.sub(r"<[^>]*>", "", l)) for l in lines])

# e. a wide equation scrolls sideways
wide = "$E = " + " + ".join([r"\frac{1}{2} m v^2"] * 14) + "$"
b = fresh(); b.set_text(f"energy:\n{wide}\nthe end"); settle(b)
hb = b._scroll.horizontalScrollBar()
check("e. a wide equation keeps its full width (the label is wider than the answer area)", b._label.width() > b._scroll.viewport().width() + 100, (b._label.width(), b._scroll.viewport().width()))
check("e. ...the sideways bar is there and can reach the right end", hb.isVisible() and hb.maximum() >= b._label.width() - b._scroll.viewport().width() - 2, (hb.isVisible(), hb.maximum()))
hb.setValue(hb.maximum()); settle(b)
check("e. scrolled right, the end of the equation is in view (nothing cut off)", hb.value() + b._scroll.viewport().width() >= b._label.width() - 2, (hb.value(), b._label.width()))
check("e. the card itself stays 600 px wide", b._card.width() == 600, b._card.width())
check("e. prose next to a wide equation still wraps at the normal width", all(metrics.horizontalAdvance(re.sub(r"<[^>]*>", "", l)) <= RB.WRAP_WIDTH for l in b._label.text().split("<br>") if "<img" not in l))
check("e. text() is readable with no pictures or dollars", clean(b.text()) and "1/2" in b.text(), b.text()[:60])

# e. a tall answer scrolls up and down
tall = "\n".join(f"step {k}: $y_{{{k}}} = \\frac{{{k}}}{{2}} x + {k}$" for k in range(40))
b = fresh(); b.set_text(tall); settle(b)
vb = b._scroll.verticalScrollBar()
check("e. a tall answer: the area stops at the max height and has a vertical bar", b._scroll.height() == settings.bubble_max_height and vb.isVisible() and vb.maximum() > 100, (b._scroll.height(), vb.maximum()))
check("e. ...the whole answer is inside the scroll range (nothing cut off)", abs(vb.maximum() - (b._label.height() - b._scroll.viewport().height())) <= 2 and b._label.height() > 1000, (vb.maximum(), b._label.height()))
check("e. ...the last line is in the text", "step 39" in b.text())
b = fresh(); b.set_text("a\nb\nc"); settle(b)
check("d. a three-line plain answer has no vertical bar", not b._scroll.verticalScrollBar().isVisible())

# e. width and height come from config
old = (settings.bubble_max_height, settings.bubble_max_width)
settings.bubble_max_height = 260
b = fresh(); b.set_text(tall); settle(b)
check("e. config: a smaller max height gives a shorter scroll area", b._scroll.height() == 260 and b._scroll.verticalScrollBar().maximum() > 0, b._scroll.height())
settings.bubble_max_width = 760; settings.bubble_max_height = old[0]
b = fresh(); b.set_text("sure."); settle(b)
check("e. config: a wider max width gives a wider card and text area", b._card.width() == 760 and b._label.width() == 760 - 26 - 14, (b._card.width(), b._label.width()))
b.set_text(f"energy: {wide}"); settle(b)
check("e. config: the wide equation needs less scrolling in the wider card", b._scroll.horizontalScrollBar().maximum() < 700 and b._label.width() > b._scroll.viewport().width(), b._scroll.horizontalScrollBar().maximum())
settings.bubble_max_height, settings.bubble_max_width = old

# b. unparseable in the bubble
b = fresh(); b.set_text("value $\\frac{1}{$ and $\\badcommand{x}$ and $x^^2$ here, but $x^2$ draws."); settle(b)
check("b. in the bubble, bad equations show as plain text and the good one is drawn; no dollars or backslashes",
      b._rich and b._label.text().count("<img") == 1 and clean(re.sub(r"<img[^>]*>", "", b._label.text())) and clean(b.text()), b.text())
b = fresh(); b.set_text("only bad: $\\badcommand{x}$ and $x^^2$ done"); settle(b)
check("b. when nothing draws, the plain label shows readable text (no pictures, no dollars)", not b._rich and clean(b.text()) and b.text().startswith("only bad:"), b.text())
b = fresh(); b.set_text("streaming $\\frac{a}{b"); settle(b)
check("b. math still being written is shown as readable text, no dollar", not b._rich and clean(b.text()), b.text())
b.set_text("streaming $\\frac{a}{b}$ done"); settle(b)
check("b. ...and is drawn once it is complete", b._rich and "<img" in b._label.text())
b.set_text("back to plain now"); settle(b)
check("b. rich then plain again: back to a normal wrapped label of the usual size", not b._rich and b._label.width() == 560 and b.text() == "back to plain now", (b._rich, b._label.size(), b.text()))
b.set_text("…"); b.set_math(True); b.set_text("fresh $x^2$"); settle(b)
check("b. a new question starts as plain text (math allowed again only when the answer asks)", b._rich)
b.set_text("…"); settle(b)
check("b. the thinking dots reset the bubble's math flag", b._math is False and b.text() == "…")

# f. switch off
settings.math_tex_on = False
b = fresh(); b.set_text("a $x^2$ and $\\frac{a}{b}$ b"); settle(b)
check("f. switch off (bubble): no pictures; readable text without dollars", not b._rich and b.text() == "a x² and a/b b", b.text())
settings.math_tex_on = True

# ---------- 3. through the state machine (fake model)
bubble_text = lambda: ov._bubble.text()
r = typed(PHYS_Q)
final = shown[-1]
check("a. the bubble is given the LaTeX; the answer is drawn as pictures", "$" in final and ov._bubble._rich and ov._bubble._label.text().count("<img") >= 6, final[:60])
check("a. ...and what the bubble reports as its text is readable plain math", "a = F/m = 6/2 = 3 m/s²" in bubble_text() and clean(bubble_text()), bubble_text())
check("a. a drawn equation is a real picture of sensible size", all(0 < int(w) < 700 and 0 < int(h) < 100 for w, h in re.findall(r'width="(\d+)" height="(\d+)"', ov._bubble._label.text())))
r = typed(ERR_Q)
final = shown[-1]
check("a/c. a fix: the two code lines reach the bubble exactly as written (dollars and all)", "now: echo $HOME and $PATH $x$" in final and "change to: echo $HOME $PATH $y$" in final, final)
check("a/c. ...and they are exactly copyable in the shown text", "now: echo $HOME and $PATH $x$" in bubble_text() and "change to: echo $HOME $PATH $y$" in bubble_text(), bubble_text())
check("a. ...while the prose equation in the fix is drawn", ov._bubble._rich and ov._bubble._label.text().count("<img") == 1, ov._bubble._label.text()[:80])
r = typed("what is a ratio")
check("d. a quick fact with a little math: drawn", ov._bubble._rich, shown[-1])
r = typed("hello", router=Router(text="[SHAPE:other]\nsure, x = 6/5 and 2*3 and 10^3 cost $5. [POINT:none]"))
check("d. normal chat is unchanged (text and plain label)", shown[-1] == "sure, x = 6/5 and 2*3 and 10^3 cost $5." and not ov._bubble._rich and bubble_text() == shown[-1], shown[-1])
r = typed("hello", router=Router(text="so x = 6/5 and 2*3. [POINT:none]"))
check("d. chat with no tag is unchanged", shown[-1] == "so x = 6/5 and 2*3." and not ov._bubble._rich, shown[-1])

# c. voice, memory, follow-up context
r = typed(PHYS_Q, speak=True)
check("c. typed + speak: the spoken line has no LaTeX and no image data", SAID == [settings.spoken_line_solution] and clean(SAID[0]), SAID)
r = typed("what is a ratio", router=Router(text="[SHAPE:fact]\nabout $\\frac{6}{5}$ of that, or $10^{3}$ or so. [POINT:none]"), speak=True)
check("c. typed + speak, a fact with math: what is read out is readable math, no LaTeX", len(SAID) == 1 and "6/5" in SAID[0] and "10³" in SAID[0] and clean(SAID[0]), SAID)
sp = voice("about a ratio", router=Router(text="[SHAPE:fact]\nabout $\\frac{6}{5}$ of that, or $10^{3}$ or so, and $\\alpha = \\fra"))
check("c. voice: what streams to Piper never holds LaTeX or an unfinished equation", sp.fed and all(clean(t) for t in sp.fed), sp.fed)
check("c. voice: the final spoken text is readable math", len(ENDS) == 1 and ENDS[0][1] and clean(ENDS[0][1]) and "6/5" in ENDS[0][1], ENDS)
sp = voice(PHYS_Q)
check("c. voice solution: only the short line is spoken, no LaTeX", len(ENDS) == 1 and ENDS[0][1] == settings.spoken_line_solution and clean(ENDS[0][1]) and sp.fed == [], (ENDS, sp.fed))
check("c. voice solution: the bubble still draws the equations", ov._bubble._rich)
r = typed(PHYS_Q)
r = typed("now do part b", memory_clear=False)
hist = r.calls[0][0].history
check("c. memory holds readable math, no LaTeX and no image data", "a = F/m = 6/2 = 3 m/s²" in hist[0].assistant_text and clean(hist[0].assistant_text), hist[0].assistant_text[:90])
ctx = [str(x) for x in (r.calls[0][1], r.calls[0][0].user_prompt)] + [str(h.assistant_text) + str(h.user_text) for h in hist]
check("c. the follow-up request (prompt, system prompt, history) holds no pictures", not any(("data:image" in c or "base64" in c or "<img" in c) for c in ctx))
r = typed(ERR_Q)
r = typed("and now?", memory_clear=False)
hist = r.calls[0][0].history
check("c. a fix in memory: readable prose math", "use x = (a b)/(c d)." in hist[0].assistant_text, hist[0].assistant_text)
check("c. ...with $HOME/$PATH in the code lines untouched", "now: echo $HOME and $PATH $x$" in hist[0].assistant_text, hist[0].assistant_text)
check("c. ...and no LaTeX commands in it", "\\frac" not in hist[0].assistant_text and "\\" not in hist[0].assistant_text)

# f. the switch, end to end
settings.math_tex_on = False
r = typed(PHYS_Q)
check("f. switch off: no pictures; readable math in the bubble", not ov._bubble._rich and "a = F/m = 6/2" in bubble_text() and clean(shown[-1]) and clean(bubble_text()), shown[-1][:60])
r = typed(ERR_Q)
check("f. switch off: the fix's code lines are still exactly as written", "now: echo $HOME and $PATH $x$" in bubble_text(), bubble_text())
settings.math_tex_on = True
r = typed(PHYS_Q)
check("f. switched back on: drawn again", ov._bubble._rich)

# bad math through the state machine
r = typed(PHYS_Q, router=Router(text=BAD))
check("b. unparseable math through the app: no dollars, no backslashes, no broken output", clean(bubble_text()) and "the value is" in bubble_text(), bubble_text())

check("log lines hold no screen text or question text", not any(w in l for l in LOGS.lines for w in ("cart", "velocity", "frac", "badcommand", "mathrm", "HOME")))

n = sum(PASS)
print(f"{n}/{len(PASS)} passed")
