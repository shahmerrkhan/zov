"""Math the way it looks on paper, for the worked-solution and error-fix answers (display only).

The model keeps writing plain math (a/b, x^2, v_0, sqrt(x), a*b). Right before the bubble shows a
solution or a fix, this turns it into stacked fractions, raised powers, lowered subscripts, a root
sign and a multiplication sign. Plain text only. The voice, the memory and the model never see the
result: it is made from a copy of the text, for the bubble alone.

Nothing here logs or stores text. Every switch and character map comes from config.
"""

from __future__ import annotations

import re

from ..config import settings

# One operand of a fraction: a (sqrt) group with at most one level of inner brackets, or a number or
# name with an optional raised power.
_GROUP = r"(?:sqrt)?\((?:[^()]|\([^()]*\))*\)"
_ATOM = r"[A-Za-z0-9_.]+(?:\^\{?[-+]?\d+\}?)?"
_OPERAND = rf"(?:{_GROUP}|{_ATOM})"
_FRACTION = re.compile(rf"(?<![\w)\]/.^])({_OPERAND})\s*/\s*({_OPERAND})(?![\w(/])")
_POWER = re.compile(r"(?<=[\w)\]])\^\{?\(?([-+]?\d+)\)?\}?")
_SUBSCRIPT = re.compile(r"\b([A-Za-z]{1,2})_(\d{1,2}|[a-z])\b")
_TIMES = re.compile(r"(?<=[\w)\]])([ \t]*)(?<!\*)\*(?!\*)([ \t]*)(?=[\w(\[])")
_CALC = re.compile(r"=|[\d)]\s*[*×+]\s*[\d(]|\d\s+-\s+\d")
_UNIT = re.compile(r"^[A-Za-z]+(\^\{?[-+]?\d+\}?)?$")  # m, s, s^2: a unit, not a fraction of numbers
_SPLIT = lambda value: [w.strip().lower() for w in str(value).split(",") if w.strip()]


def _map(text: str, source: str, target: str) -> str | None:
    """text with every character swapped through the map; None when one has no raised/lowered form."""
    table = dict(zip(source, target))
    if any(ch not in table for ch in text):
        return None
    return "".join(table[ch] for ch in text)


def _powers(line: str) -> str:
    def raised(match: re.Match) -> str:
        done = _map(match.group(1), settings.math_sup_from, settings.math_sup_to)
        return done if done is not None else match.group(0)

    return _POWER.sub(raised, line)


def _subscripts(line: str) -> str:
    def lowered(match: re.Match) -> str:
        done = _map(match.group(2), settings.math_sub_from, settings.math_sub_to)
        return match.group(1) + done if done is not None else match.group(0)

    return _SUBSCRIPT.sub(lowered, line)


def _roots(line: str) -> str:
    sign = settings.math_root_sign

    def root(match: re.Match) -> str:
        inside = match.group(1)
        simple = re.fullmatch(r"[A-Za-z0-9_.]+", inside) is not None
        return sign + (inside if simple else f"({inside})")

    return re.sub(r"\bsqrt\(((?:[^()]|\([^()]*\))*)\)", root, line)


def _inline(text: str) -> str:
    """Powers, subscripts, roots and the times sign on one stretch of text (no fractions here)."""
    text = _roots(text)
    text = _powers(text)
    text = _subscripts(text)
    return _TIMES.sub(lambda m: f"{m.group(1)}{settings.math_times_sign}{m.group(2)}", text)


def _plain_operand(operand: str) -> str:
    """The text of a numerator or denominator: one outer pair of brackets dropped, then the symbols."""
    text = operand.strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    return _inline(text)


def _is_fraction(top: str, bottom: str, before: str) -> bool:
    """Numbers and bracketed groups stack; a pure unit like m/s stays inline; two bare names stack only
    right after an equals sign or an operator (v = d/t)."""
    if _UNIT.match(top) and re.search(r"[\d)]\s+$", before):
        return False  # "3 m/s2": a unit after a value, not a fraction
    bracketed = top.startswith(("(", "sqrt(")) or bottom.startswith(("(", "sqrt("))
    if bracketed or any(ch.isdigit() for ch in top + bottom):
        return not (_UNIT.match(top) and _UNIT.match(bottom))
    if _UNIT.match(top) and _UNIT.match(bottom):
        return bool(re.search(r"(?:^|[=+\-*×(])\s*$", before))
    return False


def _line(text: str) -> list[str]:
    """One line of text as one row, or as three rows when it holds a stacked fraction."""
    stack = bool(_CALC.search(text))
    pieces: list[str | tuple[str, str]] = []
    last = 0
    if stack:
        for match in _FRACTION.finditer(text):
            before = text[: match.start()]
            if match.start() < last or before.count("(") > before.count(")"):
                continue  # overlaps the last one, or sits inside brackets (a root's body): stays inline
            if not _is_fraction(match.group(1), match.group(2), before):
                continue
            pieces.append(text[last : match.start()])
            pieces.append((match.group(1), match.group(2)))
            last = match.end()
    if not any(isinstance(p, tuple) for p in pieces):
        return [_inline(text)]
    pieces.append(text[last:])
    top, middle, bottom = "", "", ""
    for piece in pieces:
        if isinstance(piece, tuple):
            up, down = _plain_operand(piece[0]), _plain_operand(piece[1])
            width = max(len(up), len(down)) + 2
            top += up.center(width)
            middle += settings.math_divider_char * width
            bottom += down.center(width)
        else:
            plain = _inline(piece)
            top += " " * len(plain)
            middle += plain
            bottom += " " * len(plain)
    return [row.rstrip() for row in (top, middle, bottom)]


def applies(shape: str | None, text: str) -> bool:
    """True when a reply of this shape is shown the way it looks on paper. An untagged reply full of
    equations counts as a solution, the same rule the voice uses."""
    if not settings.math_display_on:
        return False
    if shape is not None:
        return shape in _SPLIT(settings.math_display_shapes)
    from .answer_shape import _EQUATION_LINE  # the voice's own test, so the two never disagree

    return (
        "solution" in _SPLIT(settings.math_display_shapes)
        and len(_EQUATION_LINE.findall(str(text))) >= settings.speech_equation_lines
    )


def render(text: str, final: bool = True) -> str:
    """The text as it looks on paper. While the answer is still streaming (final=False) the last,
    unfinished line stays as written. Lines starting with a code prefix (now:, change to:) never change."""
    keep = tuple(_SPLIT(settings.math_keep_prefixes))
    lines = str(text).split("\n")
    out: list[str] = []
    for index, line in enumerate(lines):
        unfinished = not final and index == len(lines) - 1
        if unfinished or line.strip().lower().startswith(keep):
            out.append(line)
        else:
            out.extend(_line(line))
    return "\n".join(out)
