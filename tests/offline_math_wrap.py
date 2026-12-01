"""Wrapping in the answer bubble: a very long plain line wraps inside the card (even one unbroken string); a typeset
equation wider than the card breaks at = / + / - into one picture per line (a piece still too wide is scaled to the
card); no sideways scrolling anywhere; tall answers scroll up and down; text() stays the plain text.
Bubble only: no screen grabs, no network, nothing typed."""
import os
import re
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

from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.config import settings
from clicky.llm import math_tex as MT
from clicky.ui import response_bubble as RB
from clicky.ui.response_bubble import ResponseBubble

AREA = QRect(0, 0, 1920, 1080)
def fresh():
    b = ResponseBubble(); b.show_at_top_centre(AREA); b.restore_now(); b.set_math(True); return b
def settle(b):
    for _ in range(4): app.processEvents()
def width_of(latex):
    p = MT.render(latex, float(settings.math_tex_font_px), "#000000")
    return None if p is None else p.width
def imgs(b): return re.findall(r'<img src="[^"]*" width="(\d+)" height="(\d+)"', b._label.text())

# ---- 1. where an equation may be cut
eq = r"y = \frac{1}{2} a_y t^2 = \frac{1}{2}\cdot 2.11\times10^{12}\,\mathrm{m/s^2}\cdot(1.33\times10^{-8}\,\mathrm{s})^2"
eqs, sg = MT._break_points(eq)
check("1. the = signs are cut points", [eq[i] for i in eqs] == ["=", "="], eqs)
check("1. a minus in an exponent is not a cut point", sg == [], sg)
t = r"E = a + b - c + d^{-2} - \left(x+y\right) + -3 + 5\times -2 + 10^-8 + (p-q)"
_, sg = MT._break_points(t)
check("1. + and - are cut points only as binary signs (not in ^{ }, ( ), \\left\\right, after ^ or an operator)",
      [t[i] for i in sg] == list("+-+-++++"), [t[i:i + 3] for i in sg])
check("1. a fitting equation is one piece", MT.split_latex("a = b", width_of, 500) == ["a = b"])
lines = MT.split_latex(eq, width_of, 200)
check("1. the long equation breaks at the second =, each line starts with it", len(lines) == 2 and lines[1].startswith("= "), lines)
check("1. the lines glue back into the original equation", re.sub(r"\s+", "", "".join(lines)) == re.sub(r"\s+", "", eq))
big = "E = " + " + ".join([r"\frac{1}{2} m v^2"] * 14)
lines = MT.split_latex(big, width_of, 300)
check("1. no = to cut at: it breaks at + signs, every line within the width", len(lines) >= 3 and all(width_of(l) <= 300 for l in lines), [width_of(l) for l in lines])
check("1. a short left side stays with the first line (no lone 'E')", lines[0].startswith("E = "), lines[0][:20])
check("1. continued lines start with their sign, spaced as an operator ({} on the left)", all(l.startswith("{}+") for l in lines[1:]), [l[:5] for l in lines])
check("1. a piece with no cut point is returned whole", len(MT.split_latex(r"\frac{" + "a" * 90 + "}{b}", width_of, 40)) == 1)

# ---- 2. the bubble: the example equation
b = fresh()
b.set_text(f"so ${eq}$ is the distance"); settle(b)
sizes = [(int(w), int(h)) for w, h in imgs(b)]
check("2. the equation is drawn", b._rich and sizes, b._label.text()[:80])
check("2. it is not wider than the card text area, no picture goes past it", all(w <= RB.wrap_width() for w, _ in sizes), sizes)
check("2. no sideways scroll: label no wider than the answer area, the bar is off",
      b._label.width() <= b._scroll.viewport().width() and not b._scroll.horizontalScrollBar().isVisible()
      and b._scroll.horizontalScrollBarPolicy().name == "ScrollBarAlwaysOff", (b._label.width(), b._scroll.viewport().width()))
check("2. text() is the plain text (no pictures, no dollars)", "<img" not in b.text() and "$" not in b.text() and "1/2" in b.text(), b.text())

# a narrow card: the equation has to split
old = settings.bubble_max_width
settings.bubble_max_width = 360
b = fresh()
b.set_text(f"${eq}$"); settle(b)
sizes = [(int(w), int(h)) for w, h in imgs(b)]
check("3. narrow card: the equation is several pictures, one per line", len(sizes) >= 2 and b._label.text().count("<br>") >= len(sizes) - 1, sizes)
check("3. ...each within the card width", all(w <= RB.wrap_width() for w, _ in sizes), (sizes, RB.wrap_width()))
check("3. ...and the label never passes the area", b._label.width() <= b._scroll.viewport().width() and not b._scroll.horizontalScrollBar().isVisible())

# a piece that can't be cut is scaled down, same shape
one = r"\frac{" + "a" * 80 + "}{b}"
b = fresh(); b.set_text(f"${one}$"); settle(b)
sizes = [(int(w), int(h)) for w, h in imgs(b)]
natural = MT.render(one, float(settings.math_tex_font_px), (str(settings.math_tex_color).strip() or RB.Colors.TEXT), max(1.0, b.devicePixelRatioF()))
check("3. an uncuttable wide piece is scaled to the card width", len(sizes) == 1 and sizes[0][0] == RB.wrap_width() and natural.width > RB.wrap_width(), (sizes, natural.width))
check("3. ...keeping its proportions", abs(sizes[0][1] / sizes[0][0] - natural.height / natural.width) < 0.03, (sizes, natural.width, natural.height))
settings.bubble_max_width = old

# ---- 4. plain text
word = "x" * 300
b = fresh(); b.set_text(f"look: {word} end"); settle(b)
fm = b._label.fontMetrics()
shown = b._label.text().replace("​", "\n")
check("4. a 300-character unbroken string wraps (no piece wider than the card)", all(fm.horizontalAdvance(p) <= RB.wrap_width() for p in re.split(r"[\n ]", shown)), max(fm.horizontalAdvance(p) for p in shown.split()))
check("4. ...the label is as tall as its lines (nothing cut off)", b._label.height() >= 3 * fm.height(), b._label.height())
check("4. ...text() is exactly what was sent (no break marks)", b.text() == f"look: {word} end")
check("4. ...no sideways bar, label inside the area", not b._scroll.horizontalScrollBar().isVisible() and b._label.width() <= b._scroll.viewport().width())
sentence = " ".join(["a very long plain sentence that keeps going and going"] * 30)
b = fresh(); b.set_text(sentence); settle(b)
check("4. a very long sentence wraps at words, unchanged text", b.text() == sentence and "​" not in b._label.text() and b._label.height() > 5 * fm.height())
b = fresh(); b.set_text("short."); settle(b)
check("4. a short answer is unchanged", b._label.text() == "short." and b.text() == "short.")

# ---- 5. words and equations together; tall answers
b = fresh(); b.set_text(f"given $x = 2$ and {word} then $y = \\frac{{x}}{{2}}$ ok"); settle(b)
fm = b._label.fontMetrics()
rows = [re.sub(r"<[^>]*>", "", r).replace("&nbsp;", " ") for r in b._label.text().split("<br>")]
check("5. a long unbroken word next to equations is cut into lines that fit", b._rich and all(fm.horizontalAdvance(r) <= RB.wrap_width() for r in rows) and len(rows) >= 3, [fm.horizontalAdvance(r) for r in rows])
check("5. ...text() has the whole word, readable", word in b.text() and "<img" not in b.text())
tall = "\n".join(f"step {k}: $y_{{{k}}} = \\frac{{{k}}}{{2}} x + {k}$" for k in range(40))
b = fresh(); b.set_text(tall); settle(b)
vb = b._scroll.verticalScrollBar()
check("5. a tall answer still scrolls up and down, not sideways", b._scroll.height() == settings.bubble_max_height and vb.isVisible() and vb.maximum() > 100 and not b._scroll.horizontalScrollBar().isVisible(), (b._scroll.height(), vb.maximum()))
b = fresh(); b.set_text(f"${eq}$\n{tall}"); settle(b)
check("5. wide equation plus a tall answer: only the vertical bar", b._scroll.verticalScrollBar().isVisible() and not b._scroll.horizontalScrollBar().isVisible())
b.set_math(False); b.set_text(f"keep $x^2$ {word}"); settle(b)
check("5. math off: the draft text is shown and returned as is", b.text() == f"keep $x^2$ {word}")

print(f"{sum(PASS)}/{len(PASS)} passed")
