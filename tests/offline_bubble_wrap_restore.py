"""A plain answer always wraps in the answer bubble, whatever the last answer was: after an answer with drawn
equations (the label is then rich text with no wrap) the next plain answer, and every streamed update of it,
shows as wrapped plain text, with or without the thinking dots in between; any language, any length; the footer
stays under it. Bubble only: no screen grabs, no network, nothing typed."""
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

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.ui import response_bubble as RB
from clicky.ui.response_bubble import ResponseBubble

AREA = QRect(0, 0, 1920, 1080)
MATH = "so $x^2 + 1 = 5$ means x is 2"
ENGLISH = ("recursion is when a function calls itself to solve a smaller piece of the same problem, "
           "again and again until a base case stops it, and then every call hands its result back up. ") * 2
ARABIC = "الاستدعاء الذاتي هو أن تستدعي الدالة نفسها لحل جزء أصغر من المشكلة نفسها حتى تتوقف عند الحالة الأساسية. " * 4
CHINESE = "递归是指函数调用自身来解决同一问题的更小部分，直到遇到基本情况才停止，然后每一层把结果交还给上一层。" * 4
WORD = "x" * 400


def fresh():
    b = ResponseBubble(); b.show_at_top_centre(AREA); b.restore_now(); b.set_math(True); return b
def settle():
    for _ in range(4): app.processEvents()
def ask(b, text, thinking=True):
    """One question as the app does it: the thinking dots, math switched on, then the answer."""
    if thinking:
        b.set_text(RB.THINKING_SENTINEL)
    b.set_math(True)
    b.set_text(text); settle()
def math_shown(b): return b._rich and b._label.textFormat() == Qt.TextFormat.RichText and not b._label.wordWrap()
def wrapped_plain(b, text):
    """The label is wrapped plain text, as wide as the card, as tall as its lines, nothing sideways."""
    lab, fm = b._label, b._label.fontMetrics()
    lines = 2
    return (lab.wordWrap() and lab.textFormat() == Qt.TextFormat.PlainText and lab.width() == RB.wrap_width()
            and lab.height() >= lines * fm.lineSpacing() and b.text() == text
            and not b._scroll.horizontalScrollBar().isVisible())
def state(b): return (b._label.wordWrap(), b._label.textFormat().name, b._label.width(), b._label.height())

# ---- 1. equations, then the thinking dots, then a plain answer (the reported case)
b = fresh()
ask(b, MATH)
check("1. an answer with an equation is drawn as pictures (no wrap, rich text)", math_shown(b), state(b))
ask(b, ENGLISH)
check("1. the next plain answer wraps: wrap on, plain text, card wide, as tall as its lines", wrapped_plain(b, ENGLISH), state(b))

# ---- 2. equations, then a plain answer with no thinking dots in between
b = fresh()
ask(b, MATH, thinking=False)
check("2. precondition: the equation answer is drawn", math_shown(b), state(b))
ask(b, ENGLISH, thinking=False)
check("2. a plain answer straight after wraps too", wrapped_plain(b, ENGLISH), state(b))

# ---- 3. equations and plain answers taking turns
b = fresh()
ok, seen = True, []
for k in range(3):
    ask(b, MATH)
    drawn = math_shown(b)
    ask(b, ENGLISH + f" ({k})")
    good = wrapped_plain(b, ENGLISH + f" ({k})")
    seen.append((drawn, good)); ok = ok and drawn and good
check("3. three rounds of equation answer then plain answer: every plain answer wraps", ok, seen)

# ---- 4. other languages and a very long unbroken word
for name, text in (("Arabic", ARABIC), ("Chinese", CHINESE), ("one 400-letter word", f"look: {WORD} end")):
    b = fresh()
    ask(b, MATH)
    ask(b, text)
    check(f"4. {name} after an equation answer: wrapped, card wide, nothing sideways", wrapped_plain(b, text), state(b))

# ---- 5. the footer stays under a wrapped answer
b = fresh()
ask(b, MATH)
ask(b, ENGLISH)
note = "sources: <a href='https://example.org/a'>example one</a> · <a href='https://example.org/b'>example two</a> · fast model"
b.set_footer(note); settle()
foot = b._footer
check("5. the footer is shown, wraps and keeps its text", foot.isVisibleTo(b) and foot.wordWrap() and foot.text() == note, foot.text()[:30])
check("5. ...and sits below the answer, inside the card", foot.mapTo(b, foot.rect().topLeft()).y() >= b._scroll.mapTo(b, b._scroll.rect().bottomLeft()).y()
      and foot.width() <= RB.wrap_width() + RB.SCROLLBAR_ALLOWANCE, (foot.y(), foot.width()))
check("5. ...above a wrapped answer, not one cut line", wrapped_plain(b, ENGLISH), state(b))

# ---- 6. streamed updates of the same answer keep wrapping
b = fresh()
ask(b, MATH)
b.set_text(RB.THINKING_SENTINEL); b.set_math(True)
heights, ok = [], True
for n in range(40, len(ENGLISH) + 1, 40):
    b.set_text(ENGLISH[:n]); settle()
    heights.append(b._label.height())
    ok = ok and b._label.wordWrap() and b._label.textFormat() == Qt.TextFormat.PlainText and b._label.width() == RB.wrap_width()
check("6. every streamed update is wrapped plain text, card wide", ok, state(b))
check("6. the label grows taller as the text grows (never stuck at one line)", heights[-1] > heights[0] and heights == sorted(heights), heights)
b.set_text(ENGLISH); settle()
check("6. the finished answer is wrapped, text() unchanged", wrapped_plain(b, ENGLISH), state(b))

print(f"{sum(PASS)}/{len(PASS)} passed")
