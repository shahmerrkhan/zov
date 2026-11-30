"""Offline tests: the input bar's second row (strong, search, write, four lengths, speak switch). No network.

Replaces the old /p /s typed-command tests: typed commands are gone, typed text is sent as typed."""
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
app = QApplication([])
import clicky.llm.prefixes as PR
from clicky.ui.overlay import Overlay, _InputCard

check("typed-command parser is gone", not hasattr(PR, "parse_prefixes") and not hasattr(PR, "strip_speak"))

card = _InputCard(); card.apply_mode("vision", "", False); card.show_at_global(100, 100); app.processEvents()
opts, le = card._options, card._line_edit
sent, speak_events = [], []
card.submitted.connect(lambda text, o: sent.append((text, o)))
card.speak_changed.connect(speak_events.append)
def shown(name): return opts.button(name).isVisibleTo(card)
def send(text):
    le.clear(); QTest.keyClicks(le, text); QTest.keyClick(le, Qt.Key.Key_Return); app.processEvents()
    return sent[-1]
def alt(key):
    QTest.keyClick(le, key, Qt.KeyboardModifier.AltModifier); app.processEvents()

# --- what shows where
LEN = ("extra_short", "short", "medium", "long")
check("Vision: strong, search, write, 4 lengths, speak all shown",
      all(shown(n) for n in ("strong", "search", "write", "speak", *LEN)))
check("length labels in order", [opts.button(l).text() for l in LEN] == ["extra short", "short", "medium", "long"])
card.apply_mode("writing", "", False); app.processEvents()
check("Write: search, lengths, speak; no strong, no write",
      shown("search") and shown("speak") and all(shown(l) for l in LEN) and not shown("strong") and not shown("write"))
card.apply_mode("code", "", False); app.processEvents()
check("Code: lengths and speak only", shown("speak") and all(shown(l) for l in LEN)
      and not shown("strong") and not shown("search") and not shown("write"))
card.apply_mode("vision", "", False); app.processEvents()

# --- no button takes focus
le.setFocus(); app.processEvents()
buttons = [opts.button(n) for n in ("strong", "search", "write", "speak", *LEN)]
check("no button in the row can take focus", all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in buttons)
      and opts.focusPolicy() == Qt.FocusPolicy.NoFocus)
for b in buttons:
    QTest.mouseClick(b, Qt.MouseButton.LeftButton); app.processEvents()
check("clicking every button leaves the cursor in the text box", app.focusWidget() is le, app.focusWidget())
card.reset_prompt_text(); card.set_speak(False); speak_events.clear()

# --- typed text goes as typed
o = send("what is /p this /s //w")
check("typed text sent exactly as typed, no commands read", o[0] == "what is /p this /s //w"
      and (o[1].strong, o[1].search, o[1].write, o[1].length) == (False, False, False, None))
o = send("explain this in detail")
check("no length words read from typed text", o[1].length is None)

# --- strong / search / write: one question
QTest.mouseClick(opts.button("strong"), Qt.MouseButton.LeftButton)
QTest.mouseClick(opts.button("search"), Qt.MouseButton.LeftButton); app.processEvents()
o = send("who won")
check("strong + search buttons go with the question", o[1].strong and o[1].search and not o[1].write)
check("...and reset after sending", not opts.button("strong").isChecked() and not opts.button("search").isChecked())
QTest.mouseClick(opts.button("write"), Qt.MouseButton.LeftButton); app.processEvents()
o = send("tell sam hi")
check("write button goes with the question, then resets", o[1].write and not opts.button("write").isChecked())

# --- lengths: one lit at a time, clicking the lit one turns it off, one question
QTest.mouseClick(opts.button("short"), Qt.MouseButton.LeftButton); app.processEvents()
check("click short: short lit", opts.length() == "short" and opts.button("short").isChecked())
QTest.mouseClick(opts.button("long"), Qt.MouseButton.LeftButton); app.processEvents()
check("click long: only long lit", opts.length() == "long" and not opts.button("short").isChecked())
QTest.mouseClick(opts.button("long"), Qt.MouseButton.LeftButton); app.processEvents()
check("click the lit one: none lit (today's length)", opts.length() is None and not any(opts.button(l).isChecked() for l in LEN))
QTest.mouseClick(opts.button("medium"), Qt.MouseButton.LeftButton); app.processEvents()
o = send("explain")
check("the length goes with the question, then resets", o[1].length == "medium" and opts.length() is None)
o = send("explain again")
check("next question: no length", o[1].length is None)

# --- keys
le.clear()
alt(Qt.Key.Key_P); alt(Qt.Key.Key_S); alt(Qt.Key.Key_W)
check("Alt+P / Alt+S / Alt+W light strong, search, write",
      opts.button("strong").isChecked() and opts.button("search").isChecked() and opts.button("write").isChecked())
alt(Qt.Key.Key_P)
check("Alt+P again turns strong off", not opts.button("strong").isChecked())
seen = []
for key in (Qt.Key.Key_4, Qt.Key.Key_5, Qt.Key.Key_6, Qt.Key.Key_7):
    alt(key); seen.append(opts.length())
check("Alt+4..7: extra short, short, medium, long", seen == list(LEN), seen)
alt(Qt.Key.Key_7)
check("Alt+7 on lit long turns it off", opts.length() is None)
alt(Qt.Key.Key_K); alt(Qt.Key.Key_K)
check("Alt keys type nothing into the box", le.text() == "", repr(le.text()))
card.reset_prompt_text(); speak_events.clear()
card.apply_mode("code", "", False); app.processEvents()
alt(Qt.Key.Key_P); alt(Qt.Key.Key_W); alt(Qt.Key.Key_S)
check("Code mode: Alt+P/W/S do nothing (buttons hidden)", not any(opts.button(n).isChecked() for n in ("strong", "search", "write")))
alt(Qt.Key.Key_5)
o = send("fix it")
check("Code mode: length still goes with the question", o[1].length == "short" and not o[1].strong)
card.apply_mode("vision", "", False); app.processEvents()

# --- hidden buttons never count
QTest.mouseClick(opts.button("strong"), Qt.MouseButton.LeftButton); app.processEvents()
card.apply_mode("writing", "", False); app.processEvents()
o = send("tell sam")
check("strong picked in Vision, then Write mode: not sent (hidden there)", not o[1].strong)
card.apply_mode("vision", "", False); app.processEvents()

# --- speak switch
check("speak switch shows off", opts.button("speak").text() == "speak: off" and not opts.speak_on())
QTest.mouseClick(opts.button("speak"), Qt.MouseButton.LeftButton); app.processEvents()
check("clicking it: on, label says so, change reported", opts.speak_on() and opts.button("speak").text() == "speak: on" and speak_events == [True])
send("hello")
check("the speak switch is not reset after sending", opts.speak_on())
card.reset_prompt_text()
check("...nor by a fresh bar", opts.speak_on())
alt(Qt.Key.Key_K)
check("Alt+K flips it off", not opts.speak_on() and speak_events == [True, False])
card.set_speak(True)
check("showing the saved value doesn't report a change", opts.speak_on() and speak_events == [True, False])
card.set_speak(False)

# --- fresh bar clears one-question picks
QTest.mouseClick(opts.button("search"), Qt.MouseButton.LeftButton); alt(Qt.Key.Key_4); app.processEvents()
card.reset_prompt_text()
check("a fresh bar clears strong/search/write and the length", not opts.button("search").isChecked() and opts.length() is None)

# --- Esc still closes, empty Enter sends nothing
cancelled = []; card.cancelled.connect(lambda: cancelled.append(1))
n = len(sent); le.clear(); QTest.keyClick(le, Qt.Key.Key_Return); QTest.keyClick(le, Qt.Key.Key_Escape); app.processEvents()
check("Enter on an empty box sends nothing; Esc cancels", len(sent) == n and cancelled == [1])

# --- the old chips are gone
check("no chip row left", not hasattr(card, "_prefix_chip"))

# --- full overlay: the row fits, opening near the bottom of the screen keeps it on screen
ov = Overlay(); ic = ov._input_card
ic.apply_mode("vision", "", False); ic.show_at_global(10, 10); app.processEvents()
check("bar is still 640 px wide inside", ic._card.width() == 640, ic._card.width())
row_w = ic._options.sizeHint().width()
check("the longest row (Vision) fits inside the card", row_w <= 640 - 24, row_w)
screen = app.primaryScreen().availableGeometry()
from PyQt6.QtGui import QCursor
QCursor.setPos(screen.center().x(), screen.bottom() - 2)
ov.show_input(); app.processEvents()
top_left = ic._card.mapToGlobal(ic._card.rect().topLeft()); bottom = top_left.y() + ic._card.height() - 1
check("near the bottom edge the taller bar (the visible card) stays on screen", screen.top() <= top_left.y() and bottom <= screen.bottom(), (bottom, screen))
ov.dismiss()

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
