"""Typeset math for the answer bubble (display only), drawn locally and offline.

The model writes LaTeX between $...$ in a worked solution, a fix or any answer with math. The bubble
draws each equation as a picture (matplotlib's own mathtext: no LaTeX install, no browser, no network).
The voice, the memory and the model's follow-up context only ever get `to_plain` (readable text, no
LaTeX source, no pictures). An equation that can't be drawn is shown as that same readable text.

matplotlib is imported on the first equation only. Nothing here logs or stores text; the picture cache
lives in memory and is capped by config.
"""

from __future__ import annotations

import io
import re
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass

from ..config import settings

TEXT, MATH = "text", "math"
_MAX_LATEX = 1500  # a longer "equation" is not an equation
_PAD_PX = 2

_SUP = dict(zip("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"))
_SUB = dict(zip("0123456789+-=()aehijklmnoprstuvx",
                "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎"
                "ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))

_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "approx": "≈", "neq": "≠", "ne": "≠",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "Rightarrow": "⇒", "infty": "∞", "partial": "∂", "nabla": "∇", "sum": "Σ", "prod": "Π", "int": "∫",
    "circ": "°", "degree": "°", "propto": "∝", "sim": "∼", "equiv": "≡", "ldots": "…", "dots": "…",
    "cdots": "…", "ll": "≪", "gg": "≫", "angle": "∠", "perp": "⊥", "parallel": "∥", "in": "∈",
}
_SPACES = {",", ";", ":", "!", " ", "quad", "qquad", "displaystyle", "textstyle", "left", "right", "big", "Big"}
_LITERAL = {"%": "%", "$": "$", "{": "{", "}": "}", "_": "_", "#": "#", "&": "&"}
_WRAPPERS = {"mathrm", "text", "mathbf", "mathit", "textbf", "textit", "operatorname", "boldsymbol", "mathbb",
             "mathsf", "mathtt", "mathcal", "textrm", "bm", "mbox"}
_SIMPLE = re.compile(r"^[\w.]+$")
_PARTIAL = re.compile(r"[\\^_{]")

# bare LaTeX (the model forgot the dollars): a run starts only at a known backslash command or at ^{ / _{
_AMBIGUOUS = {"in", "to", "ne", "le", "ge", "ll", "gg", "bm", "sim", "dot", "div", "degree", "mbox"}
_TRIGGERS = (set(_SYMBOLS) | _WRAPPERS | {"frac", "dfrac", "tfrac", "sqrt", "sin", "cos", "tan", "ln", "log",
                                          "exp", "hat", "vec", "bar", "overline", "underline", "lim"}) - _AMBIGUOUS
_QUICK = re.compile(r"\\[A-Za-z]|[\^_]\{")
_COMMAND = re.compile(r"\\([A-Za-z]+)")
_SNAKE = re.compile(r"[A-Za-z]{2,}(?:_[A-Za-z]{2,})+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?%?")
_LONE_OP = re.compile(r"[-−+*/=<>×·±]")


# --- reading the text: prose and $...$ pieces ----------------------------------------------------------

@dataclass(frozen=True)
class Piece:
    kind: str  # TEXT or MATH
    value: str  # the prose, or the LaTeX between the dollars
    display: bool = False  # $$...$$
    partial: bool = False  # math still being written (the closing dollar hasn't arrived): shown as readable text


def _close(text: str, start: int, double: bool) -> int:
    """Index of the dollar(s) closing the math that opens just before `start`; -1 when none fits."""
    mark = "$$" if double else "$"
    k = start
    while True:
        k = text.find(mark, k)
        if k < 0:
            return -1
        if text[k - 1] != "\\":
            return k
        k += 1


def _keep_prefixes() -> tuple[str, ...]:
    return tuple(w.strip().lower() for w in str(settings.math_keep_prefixes).split(",") if w.strip())


def pieces(text: str) -> list[Piece]:
    """The text split into prose and equations, line by line (an equation never spans lines). Lines that
    start with a code prefix (the fix's now: / change to:) are never touched. A dollar opens math only
    like a pandoc one: no space after it, no space before the closing one, no digit right after that,
    so "$5 and $6" stays prose."""
    keep = _keep_prefixes()
    out: list[Piece] = []
    for number, line in enumerate(str(text).split("\n")):
        if line.strip().lower().startswith(keep):
            found = [Piece(TEXT, line)]
        else:
            found = [q for p in _line_pieces(line) for q in _bare_pieces(p)]
        if number:
            found = [Piece(TEXT, "\n")] + found
        for piece in found:
            if piece.kind == TEXT and out and out[-1].kind == TEXT and not piece.partial and not out[-1].partial:
                out[-1] = Piece(TEXT, out[-1].value + piece.value)
            elif piece.value or piece.kind == MATH:
                out.append(piece)
    return out


def _line_pieces(text: str) -> list[Piece]:
    out: list[Piece] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            out.append(Piece(TEXT, "".join(buf)))
            buf.clear()

    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and text[i + 1 : i + 2] == "$":
            buf.append("$")
            i += 2
            continue
        if c != "$":
            buf.append(c)
            i += 1
            continue
        double = text.startswith("$$", i)
        start = i + (2 if double else 1)
        k = _close(text, start, double)
        body = text[start:k] if k >= 0 else ""
        after = text[k + (2 if double else 1) : k + (3 if double else 2)] if k >= 0 else ""
        if k >= 0 and body.strip() and not body[0].isspace() and not body[-1].isspace() and not after.isdigit():
            flush()
            out.append(Piece(MATH, body.strip(), double))
            i = k + (2 if double else 1)
            continue
        if text[i + 1 : i + 2].isdigit():
            buf.append("$")  # an amount of money
            i += 1
        elif _PARTIAL.search(text[i + 1 :]):
            flush()  # math still being written (streaming): shown as readable text, without its dollar
            out.append(Piece(TEXT, latex_to_plain(text[i + 1 :]), partial=True))
            return out
        else:
            buf.append("$")
            i += 1
    flush()
    return out


def _has_trigger(token: str) -> bool:
    if re.search(r"[\^_]\{", token):
        return True
    for m in _COMMAND.finditer(token):
        before = token[m.start() - 1] if m.start() else ""
        if m.group(1) in _TRIGGERS and before not in (":", "/", "\\"):
            return True
    return False


def _tokens(s: str) -> list[tuple[int, int]]:
    """Space-separated tokens as (start, end); a {...} group never splits."""
    out, i, n = [], 0, len(s)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        a, depth = i, 0
        while i < n and (depth > 0 or not s[i].isspace()):
            depth = max(0, depth + (s[i] == "{") - (s[i] == "}"))
            i += 1
        out.append((a, i))
    return out


def _kind(token: str) -> str:
    """trig (starts bare math) / strong (clearly math) / weak (a number, a lone letter or sign) / word."""
    if _has_trigger(token):
        return "trig"
    core = token.strip("()").rstrip(".,;:!?")
    if not core:
        return "word"
    if _NUMBER.fullmatch(core) or re.fullmatch(r"[A-Za-z]", core) or _LONE_OP.fullmatch(core):
        return "weak"
    if _SNAKE.fullmatch(core):
        return "word"
    return "strong" if re.search(r"[\\^_{}=+*<>]", core) else "word"


def _bare_pieces(piece: Piece) -> list[Piece]:
    """Prose with bare LaTeX in it (no dollars) split into prose and MATH pieces. A run starts at a known
    backslash command or at ^{ / _{ and takes the touching math (K_i, v_i^2, numbers, signs); a word ends it.
    Prose without those triggers (snake_case, C:\\Users, "$5 and $6") comes back untouched."""
    text = piece.value
    if piece.kind != TEXT or piece.partial or not _QUICK.search(text):
        return [piece]
    spans = _tokens(text)
    kinds = [_kind(text[a:b]) for a, b in spans]
    if "trig" not in kinds:
        return [piece]
    runs: list[tuple[int, int]] = []
    for idx, kind in enumerate(kinds):
        if kind != "trig":
            continue
        lo, hi = idx, idx
        while lo > 0 and kinds[lo - 1] in ("weak", "strong") and not text[spans[lo - 1][0] : spans[lo - 1][1]].endswith((".", ";", "!", "?")):
            lo -= 1
        while hi + 1 < len(kinds) and kinds[hi + 1] in ("weak", "strong", "trig") and not text[spans[hi][0] : spans[hi][1]].endswith((".", ";", "!", "?")):
            hi += 1
        if runs and lo <= runs[-1][1]:
            lo = runs[-1][0]
            runs.pop()
        runs.append((lo, hi))
    out: list[Piece] = []
    pos = 0
    for lo, hi in runs:
        while lo < hi and kinds[lo] == "weak" and not _NUMBER.fullmatch(text[spans[lo][0] : spans[lo][1]].strip("()")):
            lo += 1
        while hi > lo and kinds[hi] == "weak" and not _NUMBER.fullmatch(text[spans[hi][0] : spans[hi][1]].rstrip(".,;:!?").strip("()")):
            hi -= 1
        start, end = spans[lo][0], spans[hi][1]
        while end > start and text[end - 1] in ".,;:!?":
            end -= 1
        run = text[start:end]
        while run.endswith(")") and run.count(")") > run.count("("):
            run, end = run[:-1], end - 1
        while run.startswith("(") and run.count("(") > run.count(")"):
            run, start = run[1:], start + 1
        if not run.strip() or start < pos:
            continue
        if start > pos:
            out.append(Piece(TEXT, text[pos:start]))
        out.append(Piece(MATH, run.strip()))
        pos = end
    if pos < len(text):
        out.append(Piece(TEXT, text[pos:]))
    return out


def has_math(text: str) -> bool:
    text = str(text)
    return ("$" in text or bool(_QUICK.search(text))) and any(p.kind == MATH for p in pieces(text))


def to_plain(text: str) -> str:
    """The text with every equation as readable plain text; text without math comes back unchanged."""
    text = str(text)
    if "$" not in text and not _QUICK.search(text):
        return text
    return "".join(latex_to_plain(p.value) if p.kind == MATH else p.value for p in pieces(text))


def stream_plain(text: str) -> str:
    """Readable text for the voice while an answer is still streaming: math that isn't finished yet
    (its closing dollar hasn't arrived) is held back until it is."""
    text = str(text)
    if "$" not in text and not _QUICK.search(text):
        return text
    made = pieces(text)
    last = made[-1] if made else None
    if last is not None and last.kind == TEXT and not last.partial and "$" in last.value:
        # a lone dollar at the end may be the start of an equation ("$10" before "^{3}$"): wait for more text
        made[-1] = Piece(TEXT, last.value[: last.value.rindex("$")])
    return "".join("" if p.partial else latex_to_plain(p.value) if p.kind == MATH else p.value for p in made)


# --- LaTeX to readable plain text -------------------------------------------------------------------------

def _group(s: str, i: int) -> tuple[str, int]:
    """The {...} group starting at s[i] (or one character / one command when there is no brace)."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            depth += (s[j] == "{") - (s[j] == "}")
            if depth == 0:
                return s[i + 1 : j], j + 1
            j += 1
        return s[i + 1 :], len(s)
    if s[i] == "\\":
        m = re.match(r"\\([A-Za-z]+|.)", s[i:])
        return m.group(0), i + m.end()
    return s[i], i + 1


def _wrap(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    if _SIMPLE.match(text) or (text.startswith("(") and text.endswith(")") and text.count("(") == 1):
        return text
    return f"({text})"


def _script(body: str, table: dict[str, str], mark: str) -> str:
    plain = _conv(body).strip()
    if plain and all(ch in table for ch in plain):
        return "".join(table[ch] for ch in plain)
    return mark + _wrap(plain)


def _conv(s: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", s[i:], re.DOTALL)
            if m is None:
                break
            name = m.group(1)
            i += m.end()
            if name in ("frac", "dfrac", "tfrac"):
                top, i = _group(s, i)
                bottom, i = _group(s, i)
                out.append(f"{_wrap(_conv(top))}/{_wrap(_conv(bottom))}")
            elif name == "sqrt":
                index = ""
                if s[i : i + 1] == "[":
                    end = s.find("]", i)
                    if end > 0:
                        index, i = s[i + 1 : end], end + 1
                body, i = _group(s, i)
                inner = _conv(body).strip()
                root = "√" if not index else _script(index, _SUP, "^") + "√"
                out.append(root + (inner if _SIMPLE.match(inner) else f"({inner})"))
            elif name in _WRAPPERS:
                body, i = _group(s, i)
                out.append(_conv(body))
            elif name in _SYMBOLS:
                out.append(_SYMBOLS[name])
            elif name in _SPACES:
                out.append(" " if name not in ("left", "right", "big", "Big", "displaystyle", "textstyle") else "")
            elif name in _LITERAL:
                out.append(_LITERAL[name])
            elif name == "\\":
                out.append(" ")
            else:
                out.append(name)  # \sin, \cos, \ln ...: the name
            continue
        if c == "^":
            body, i = _group(s, i + 1)
            out.append(_script(body, _SUP, "^"))
            continue
        if c == "_":
            body, i = _group(s, i + 1)
            out.append(_script(body, _SUB, "_"))
            continue
        if c in "{}":
            i += 1
            continue
        out.append(" " if c in "~&" else c)
        i += 1
    return "".join(out)


def latex_to_plain(latex: str) -> str:
    """One equation as readable text: a/b, x², v₀, √x, Greek letters, × — no backslashes, no dollars."""
    plain = _conv(str(latex))
    plain = re.sub(r"[ \t]{2,}", " ", plain).strip()
    return plain.replace("\\", "").replace("$", "")


# --- drawing --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Picture:
    png: bytes
    width: int  # logical pixels (what the bubble lays out)
    height: int
    scale: float  # device pixel ratio it was drawn for: the png is scale times larger


_cache: OrderedDict[tuple, Picture | None] = OrderedDict()
_draw_lock = threading.Lock()  # matplotlib is drawn one equation at a time (the warm-up thread, the bubble)
_warming = False


def warm_up() -> None:
    """Load matplotlib and its fonts in the background, so the first equation doesn't freeze the bubble.
    Safe to call often (only the first call does anything)."""
    global _warming
    if _warming or "matplotlib" in sys.modules:
        return
    _warming = True

    def work() -> None:
        try:
            with _draw_lock:
                _draw("x^2", 12.0, "#000000", 1.0)
        except Exception:  # noqa: BLE001 - a failed warm-up just means the first equation loads it
            return

    threading.Thread(target=work, name="math-warmup", daemon=True).start()


def clear_cache() -> None:
    _cache.clear()


def cache_size() -> int:
    return len(_cache)


def render(latex: str, px: float, color: str, scale: float = 1.0) -> Picture | None:
    """One equation as a transparent picture in `color` ("#rrggbb"), `px` high text, sharp for a screen
    with device pixel ratio `scale`. None when it can't be drawn (the caller shows latex_to_plain)."""
    latex = str(latex).strip()
    if not latex or len(latex) > _MAX_LATEX:
        return None
    key = (latex, round(float(px), 2), str(color), round(float(scale), 2))
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        with _draw_lock:
            picture = _draw(latex, float(px), str(color), max(1.0, float(scale)))
    except Exception:  # noqa: BLE001 - any parse or drawing error means "show it as text"
        picture = None
    _cache[key] = picture
    while len(_cache) > max(1, int(settings.math_tex_cache_max)):
        _cache.popitem(last=False)
    return picture


def _draw(latex: str, px: float, color: str, scale: float) -> Picture | None:
    import matplotlib  # first equation only: not at startup
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    dpi = 72.0 * scale  # at 72 dpi one point is one pixel
    with matplotlib.rc_context({"mathtext.fontset": "dejavusans", "font.family": "DejaVu Sans"}):
        fig = Figure(dpi=dpi)
        canvas = FigureCanvasAgg(fig)
        latex = re.sub(r"\\(?:t?frac)(?![A-Za-z])", r"\\dfrac", latex)  # full-size fractions, like a textbook
        label = fig.text(0, 0, f"${latex}$", fontsize=px, color=color, ha="left", va="bottom")
        box = label.get_window_extent(canvas.get_renderer())  # a bad equation raises here
        if box.width < 1 or box.height < 1:
            return None
        pad = _PAD_PX * scale
        wide, high = int(box.width + 2 * pad + 1), int(box.height + 2 * pad + 1)
        fig.set_size_inches(wide / dpi, high / dpi)
        label.set_position((pad / wide, pad / high))
        fig.patch.set_alpha(0.0)
        data = io.BytesIO()
        fig.savefig(data, format="png", dpi=dpi, transparent=True)
    return Picture(data.getvalue(), round(wide / scale), round(high / scale), scale)


# --- breaking a wide equation over several lines ---------------------------------------------------------

# a command that is itself an operator or relation: a "-" or "+" right after it is a sign, not a minus
_OPERATOR_COMMANDS = frozenset(
    ("times", "cdot", "pm", "mp", "approx", "div", "leq", "geq", "le", "ge", "neq", "ne", "to",
     "rightarrow", "leftarrow", "equiv", "sim", "propto", "ast", "star")
)
_OPEN_GROUPS = {"(": ")", "[": "]"}


def _break_points(latex: str) -> tuple[list[int], list[int]]:
    """(equals, signs): where `latex` may be cut, as indexes of the "=" / "+" / "-" itself. Only at the top
    level: never inside braces, brackets or parentheses, a \\left...\\right pair, or right after ^ or _, and
    never at a sign that is a sign (start of the equation, after another operator, after an opening bracket)."""
    equals: list[int] = []
    signs: list[int] = []
    depth = 0
    last = ""  # the last significant thing before this point: a character, or a command's name
    i, n = 0, len(latex)
    while i < n:
        c = latex[i]
        if c == "\\":
            j = i + 1
            while j < n and latex[j].isalpha():
                j += 1
            name = latex[i + 1 : j] if j > i + 1 else latex[i + 1 : i + 2]
            if j == i + 1:
                j = min(n, i + 2)
            if name == "left":
                depth += 1
            elif name == "right":
                depth = max(0, depth - 1)
            last = name if name in _OPERATOR_COMMANDS else "\\"
            i = j
            if name in ("left", "right") and i < n and latex[i] not in "\\ ":
                i += 1  # the delimiter that follows
            continue
        if c.isspace():
            i += 1
            continue
        if c in "{([":
            depth += 1
        elif c in "})]":
            depth = max(0, depth - 1)
        elif depth == 0:
            if c == "=" and last and last not in "=!<>:":
                equals.append(i)
            elif c in "+-" and last and last not in _OPERATOR_COMMANDS and last not in "=+-*/^_({[,&<>:|":
                signs.append(i)
        last = c
        i += 1
    return equals, signs


def split_latex(latex: str, width_of, max_w: float) -> list[str]:
    """The equation cut into lines that each draw at most `max_w` px wide, at an "=" first and then, for a
    line still too wide, at a "+" or "-". A cut line after the first starts with the sign it was cut at.
    `width_of(piece)` is the drawn width in px (None: it can't be drawn). A piece with no place to cut that
    is still too wide is returned whole (the caller scales it down). One piece when it all fits."""
    latex = str(latex).strip()

    def too_wide(piece: str) -> bool:
        w = width_of(piece)
        return w is not None and w > max_w

    if not too_wide(latex):
        return [latex]

    def cut(piece: str, points: list[int]) -> list[str]:
        out, start = [], 0
        for p in points:
            out.append(piece[start:p].strip())
            start = p
        out.append(piece[start:].strip())
        return [s for s in out if s]

    def pack(segments: list[str]) -> list[str]:
        lines: list[str] = []
        for seg in segments:
            if lines and not too_wide(lines[-1] + " " + seg):
                lines[-1] = lines[-1] + " " + seg
            else:
                lines.append(seg)
        return lines

    equals, _ = _break_points(latex)
    lines = pack(cut(latex, equals)) if equals else [latex]
    result: list[str] = []
    for line in lines:
        if not too_wide(line):
            result.append(line)
            continue
        _, signs = _break_points(line)
        if not signs:
            result.append(line)
            continue
        parts = pack(cut(line, signs))
        if result and not too_wide(result[-1] + " " + parts[0]):
            result[-1] = result[-1] + " " + parts.pop(0)  # a short left side stays with the first piece
        # a line that begins with a sign gets an empty left side, so the sign is spaced as an operator
        result.extend(("{}" + p if p[0] in "+-" else p) for p in parts)
    return result
