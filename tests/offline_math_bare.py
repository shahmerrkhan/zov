"""Bare LaTeX (the model forgot the $...$): a run that starts at a known backslash command or at ^{ / _{ is
drawn as math anyway; if it can't be drawn it shows as readable text, never with backslashes. Voice, memory and
follow-ups get the plain text. snake_case, C:\\Users, money and text with no math stay unchanged.
No model, no network, no screen grabs, nothing typed."""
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

from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.config import settings
from clicky.llm import math_tex as MT
from clicky.llm import prompts
from clicky.ui.response_bubble import ResponseBubble

def kinds(t): return [(p.kind, p.value) for p in MT.pieces(t)]
def maths(t): return [p.value for p in MT.pieces(t) if p.kind == MT.MATH]
def no_slash(t): return "\\" not in t

L1 = r"K_i = \frac{1}{2} m v_i^2"
L2 = r"1.2 \times 10^6,\mathrm{m/s}"

# 1. the two lines from the bug report
check("1. line 1 is one math piece", kinds(L1) == [("math", L1)], kinds(L1))
check("1. line 2 is one math piece", kinds(L2) == [("math", L2)], kinds(L2))
check("1. line 1 reads as plain text without backslashes", MT.to_plain(L1) == "Kᵢ = 1/2 m vᵢ²", MT.to_plain(L1))
check("1. line 2 reads as plain text without backslashes", no_slash(MT.to_plain(L2)) and "1.2 × 10⁶" in MT.to_plain(L2), MT.to_plain(L2))
check("1. the voice text (stream_plain) has no backslashes either", no_slash(MT.stream_plain(L1)) and no_slash(MT.stream_plain(L2)))
check("1. has_math sees them", MT.has_math(L1) and MT.has_math(L2))

# 2. in a sentence
s = "The energy is " + L1 + " and then v = 3."
check("2. prose around the run stays prose", kinds(s) == [("text", "The energy is "), ("math", L1), ("text", " and then v = 3.")], kinds(s))
s = "speed is " + r"1.2 \times 10^6" + " m/s today"
check("2. a number touching a command is swallowed, the unit word after it stays text", maths(s) == [r"1.2 \times 10^6"], kinds(s))
check("2. a list dash and a closing bracket stay outside", kinds(r"- \frac{a}{b}") == [("text", "- "), ("math", r"\frac{a}{b}")]
      and kinds(r"so (see \frac{a}{b}) ok")[1] == ("math", r"\frac{a}{b}"), kinds(r"so (see \frac{a}{b}) ok"))
check("2. a sentence end ends the run", maths(r"v = 3. Then \frac{a}{b}") == [r"\frac{a}{b}"], maths(r"v = 3. Then \frac{a}{b}"))
check("2. two bare runs on one line", len(maths(r"first \frac{a}{b} then the word then \sqrt{x}")) == 2, kinds(r"first \frac{a}{b} then the word then \sqrt{x}"))
check("2. ^{ } alone starts math", maths("it is 10^{-31} kg") == ["10^{-31}"], kinds("it is 10^{-31} kg"))
check("2. _{ } alone starts math", maths("the value v_{0} here") == ["v_{0}"], kinds("the value v_{0} here"))
check("2. a brace group with spaces stays whole", maths(r"area \frac{a + b}{2} done") == [r"\frac{a + b}{2}"], kinds(r"area \frac{a + b}{2} done"))

# 3. unchanged text
for name, t in (("snake_case", "use snake_case and my_var_name here"), ("a lone x_i", "the x_i alone and v^2 too"),
                ("a Windows path", r"open C:\Users\bob now"), ("money", "it costs $5 and $6 ok"),
                ("plain text", "sure, here you go."), ("slashes and digits", "6/5 of 10 and a/b"),
                ("a newline escape", r"type \n for a new line"), ("an unknown command", r"the \foo thing")):
    check(f"3. {name} is unchanged", MT.to_plain(t) == t and not MT.has_math(t) and [p.kind for p in MT.pieces(t)] == ["text"], MT.to_plain(t))
code = "now: echo $HOME and \\frac\nchange to: x_{1} \\times 2"
check("3. the fix's code lines are never changed", MT.to_plain(code) == code, MT.to_plain(code))
check("3. a snake_case word next to bare math is not swallowed", maths(r"use snake_case and \frac{1}{2}") == [r"\frac{1}{2}"])

# 4. dollars still work, and are not wrapped twice
d = r"so $\frac{a}{b}$ and " + L1
check("4. real dollars are untouched, the bare part still found", maths(d) == [r"\frac{a}{b}", L1], kinds(d))
check("4. already-wrapped math gives the same pieces as before", kinds(r"$v = \frac{F}{m}$") == [("math", r"v = \frac{F}{m}")])

# 5. cannot be parsed: clean text, never backslashes
for t in (r"broken \frac{1", r"bad \sqrt{ and \mathrm{m/s", r"x \times"):
    check(f"5. {t!r}: clean text", no_slash(MT.to_plain(t)), MT.to_plain(t))

# 6. in the bubble
AREA = QRect(0, 0, 1920, 1080)
def bubble(text, math=True):
    b = ResponseBubble(); b.show_at_top_centre(AREA); b.restore_now(); b.set_math(math); b.set_text(text)
    for _ in range(4): app.processEvents()
    return b
b = bubble("The energy is " + L1 + "\nand speed " + L2)
check("6. the bubble draws both lines as pictures", b._rich and no_slash(b.text()), (b._rich, b.text()))
settings.math_tex_on = False
b = bubble("The energy is " + L1 + "\nand speed " + L2)
check("6. with the switch off: readable text, no backslashes", not b._rich and no_slash(b.text()) and "1/2" in b.text(), b.text())
settings.math_tex_on = True
b = bubble("plain answer, nothing to draw.")
check("6. a text-only answer is unchanged", not b._rich and b.text() == "plain answer, nothing to draw.", b.text())
b = bubble(r"fix: open C:\Users\bob and use snake_case")
check("6. a path and snake_case in the bubble are unchanged", not b._rich and b.text() == r"fix: open C:\Users\bob and use snake_case", b.text())
b = bubble(L1, math=False)
check("6. a draft (math off) is shown exactly as typed", not b._rich and b.text() == L1, b.text())

# 7. the prompt rule
src = open(os.path.join(sys.argv[1], "clicky", "llm", "prompts.py"), encoding="utf-8").read()
check("7. the prompt says to wrap every number with a unit in dollars", "wrap every equation and every number with a unit in dollars" in src)
check("7. ...and never to write bare LaTeX", "never write LaTeX" in src and "outside the dollars" in src)
check("7. ...and the old 'can stay as normal text' permission is gone", "a plain number with a unit can stay as normal text" not in src)

print(f"{sum(PASS)}/{len(PASS)} passed")
