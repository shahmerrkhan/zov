"""Patterns that mark text as sensitive whatever the word lists say (plan-privacy §4 steps 2.8, 2.9).

- card numbers: 13–19 digits passing the Luhn check; the digits may be split by one or two separator
  characters (spaces of any kind incl. no-break and thin spaces, `-`, `.`, `/`) or one line break, as
  web pages and OCR write them;
- IBANs passing the mod-97 check, split the same way;
- API-key shapes: Google `AIza…`, OpenAI / Anthropic `sk-…` (incl. `sk-ant-`, `sk-proj-`), GitHub
  `gh?_…` and `github_pat_…`, Tavily `tvly-…`, AWS `AKIA…`, Slack `xox?-…`; also right after `_` or
  any other non-letter (`x_AIza…`, `key=sk-…`);
- ID-shaped numbers (6–20 characters, mostly digits) ONLY on a line with an ID label from the
  identity category of the word list, or on the line above or below one; a lone number is left alone;
- secret file names (`.env`, `id_rsa`, `.kdbx`, `credentials.json`, …);
- the other number formats of `number_rules.toml` (social security and insurance numbers, gift card
  codes, account, routing and PIN numbers near their words). Any other number is left alone.

The same file says when a number looks like money, a measurement, or neither (`money_number`,
`long_number`). When it can't be read, every text is a hit (fail closed).

`find` says where each one is (so the gate can hide it); `hide` replaces everything but secret file
names with "[hidden]". Pure text: no screen, no network.
"""

from __future__ import annotations

import logging
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

RULES_FILE = Path(__file__).resolve().parent / "number_rules.toml"
UNREADABLE = "unreadable"

HIDDEN = "[hidden]"
CARD, IBAN, KEY, ID_NUMBER, SECRET_FILE = "card", "iban", "key", "id number", "secret file"


@dataclass(frozen=True)
class Found:
    kind: str
    start: int
    end: int


# ---------- what may split a card number or an IBAN (plan-privacy §15 R1, F1)
SEPARATORS = " \u00a0\u202f\u2007\u2009\u2008\u200a\u2002\u2003\t-./"
_SEP = "[" + re.escape(SEPARATORS) + "]"
_SPLIT = r"(?:" + _SEP + r"{1,2}|\r?\n|\r)"  # one or two separator characters, or one line break
_SPLIT_RE = re.compile(_SPLIT)


def _split_at(text: str, i: int) -> int:
    """Where the next group starts when a split begins at `i` (i itself when there is none)."""
    m = _SPLIT_RE.match(text, i)
    return m.end() if m else i


# ---------- card numbers
_CARD = re.compile(r"(?<![0-9A-Za-z])\d(?:" + _SPLIT + r"?\d){12,18}(?![0-9A-Za-z])")


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def cards(text: str) -> list[Found]:
    found = []
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and luhn(digits):
            found.append(Found(CARD, m.start(), m.end()))
    return found


# ---------- IBANs
_IBAN_START = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}\d{2}")
IBAN_MIN, IBAN_MAX = 15, 34


def mod97(iban: str) -> bool:
    moved = iban[4:] + iban[:4]
    try:
        number = "".join(str(int(ch, 36)) for ch in moved)
    except ValueError:
        return False
    return int(number) % 97 == 1


def ibans(text: str) -> list[Found]:
    """The longest run after a country code and check digits (split like a card number) that passes
    mod-97: a valid IBAN followed by more words is still found."""
    found = []
    for m in _IBAN_START.finditer(text):
        compact, i, best = m.group().upper(), m.end(), None
        while i < len(text) and len(compact) < IBAN_MAX:
            nxt = _split_at(text, i)
            if nxt > i:
                if nxt < len(text) and text[nxt].isascii() and text[nxt].isalnum():
                    i = nxt
                    continue
                break
            if not (text[i].isascii() and text[i].isalnum()):
                break
            compact += text[i].upper()
            i += 1
            at_end = i == len(text) or not (text[i].isascii() and text[i].isalnum())
            if at_end and len(compact) >= IBAN_MIN and mod97(compact):
                best = i
        if best is not None:
            found.append(Found(IBAN, m.start(), best))
    return found


# ---------- API keys
_B = r"(?<![0-9A-Za-z])"  # no letter or digit right before (an underscore may be: `x_AIza…`)
_E = r"(?![0-9A-Za-z_-])"  # nothing key-like right after (fixed-length shapes)
_KEYS = re.compile("|".join([
    _B + r"AIza[0-9A-Za-z_-]{35}" + _E,
    _B + r"sk-(?=[0-9A-Za-z_-]*\d)[0-9A-Za-z_-]{20,}",  # incl. sk-ant-… and sk-proj-…
    _B + r"gh[pousr]_[0-9A-Za-z]{36}" + _E,
    _B + r"github_pat_[0-9A-Za-z_]{22,}",
    _B + r"tvly-(?=[0-9A-Za-z_-]*\d)[0-9A-Za-z_-]{20,}",
    _B + r"AKIA[0-9A-Z]{16}" + _E,
    _B + r"xox[abprs]-(?=[0-9A-Za-z-]*\d)[0-9A-Za-z-]{10,}",
]))


def keys(text: str) -> list[Found]:
    return [Found(KEY, m.start(), m.end()) for m in _KEYS.finditer(text)]


# ---------- ID numbers next to an ID label
_ID = re.compile(r"(?<![0-9A-Za-z])[A-Za-z0-9](?:[A-Za-z0-9]|[-/.](?=[A-Za-z0-9])){5,23}(?![0-9A-Za-z])")
ID_MIN, ID_MAX, ID_DIGITS = 6, 20, 5


def _id_shaped(token: str) -> bool:
    compact = re.sub(r"[-/.]", "", token)
    return ID_MIN <= len(compact) <= ID_MAX and sum(ch.isdigit() for ch in compact) >= ID_DIGITS


def _has_label(line: str) -> bool:
    """An identity-category phrase on this line; True when the list can't be read (fail closed)."""
    from ..acting import words

    found = words.category_hits("identity", line)
    return found is None or bool(found)


def id_numbers(text: str, is_label: Callable[[str], bool] = _has_label) -> list[Found]:
    found = []
    offset = 0
    lines = text.splitlines(keepends=True)
    labelled = [is_label(line) for line in lines]
    for i, line in enumerate(lines):
        if any(labelled[max(0, i - 1):i + 2]):  # the same line, or one above or below
            found += [Found(ID_NUMBER, offset + m.start(), offset + m.end())
                      for m in _ID.finditer(line) if _id_shaped(m.group())]
        offset += len(line)
    return found


# ---------- secret file names
_SECRET_FILE = re.compile(
    r"(?<![\w.-])(?:\.env(?:\.[\w-]+)?|id_(?:rsa|ed25519|ecdsa|dsa)(?:\.pub)?|credentials\.json"
    r"|secrets\.(?:ya?ml|json|toml)|\.netrc|\.pgpass|wallet\.dat)(?![\w-])"
    r"|[\w-][\w.-]*\.(?:pem|key|p12|pfx|kdbx|gpg|asc)(?![\w-])"
    r"|\.ssh/|\.aws/credentials",
    re.IGNORECASE)


def secret_files(text: str) -> list[Found]:
    return [Found(SECRET_FILE, m.start(), m.end()) for m in _SECRET_FILE.finditer(text)]


# ---------- the formats and money / measurement words of number_rules.toml
@dataclass(frozen=True)
class _Format:
    name: str
    regex: re.Pattern
    near: re.Pattern | None
    near_exact: re.Pattern | None
    luhn: bool
    needs_digit: bool


@dataclass(frozen=True)
class _Rules:
    formats: tuple[_Format, ...]
    sign_before: re.Pattern
    sign_after: re.Pattern
    unit_after: re.Pattern
    context: re.Pattern


def _any_of(items: list[str]) -> str:
    return "(?:" + "|".join(re.escape(i) for i in sorted(items, key=len, reverse=True)) + ")"


def _near(words: list[str], flags: int = 0) -> re.Pattern | None:
    if not words:
        return None
    return re.compile(r"(?<![^\W\d_])" + _any_of(words) + r"(?![^\W\d_])", flags)


@lru_cache(maxsize=4)
def _load(path: Path) -> _Rules | None:
    """The rules, or None when the file is missing, broken or holds an empty list."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        formats = tuple(
            _Format(f["name"], re.compile(r"(?<![0-9A-Za-z])(?:" + f["regex"] + r")(?![0-9A-Za-z])"),
                    _near(f.get("near", []), re.IGNORECASE), _near(f.get("near_exact", [])),
                    bool(f.get("luhn")), bool(f.get("needs_digit")))
            for f in data["format"])
        signs, codes = data["money"]["signs"], data["money"]["codes"]
        units, context = data["measurement"]["units"], data["measurement"]["words"]
        if not (formats and signs and codes and units and context):
            return None
        money = "(?:" + _any_of(signs) + "|(?<![A-Za-z])" + _any_of(codes) + "(?![A-Za-z]))"
        return _Rules(formats, re.compile(money + r"[ \u00a0]?[-+(]?$"),
                      re.compile(r"^[ \u00a0]?" + "(?:" + _any_of(signs) + "|" + _any_of(codes) + r"(?![A-Za-z]))"),
                      re.compile(r"^[ \u00a0]?" + _any_of(units) + r"(?![A-Za-z0-9])"),
                      _near(context, re.IGNORECASE))
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, re.error):
        logger.error("couldn't read %s: every text counts as private", path)
        return None


def rules_readable() -> bool:
    return _load(RULES_FILE) is not None


def listed(text: str) -> list[Found]:
    """The numbers and codes matching a format of the rules file (near its words where it asks)."""
    rules = _load(RULES_FILE)
    if rules is None:
        return [Found(UNREADABLE, 0, len(text))]
    lines = text.splitlines(keepends=True)
    found, offset = [], 0
    for i, line in enumerate(lines):
        around = "".join(lines[max(0, i - 1):i + 2])
        for f in rules.formats:
            if (f.near or f.near_exact) and not ((f.near and f.near.search(around))
                                                 or (f.near_exact and f.near_exact.search(around))):
                continue
            for m in f.regex.finditer(line):
                digits = re.sub(r"\D", "", m.group())
                if (f.needs_digit and not digits) or (f.luhn and not luhn(digits)):
                    continue
                found.append(Found(f.name, offset + m.start(), offset + m.end()))
        offset += len(line)
    return found


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_MONEY_SHAPE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d{1,3}(?:\.\d{3})+,\d{2}|\d+[.,]\d{2}")


def _measured(rules: _Rules, line: str, end: int) -> bool:
    return bool(rules.unit_after.match(line[end:]) or rules.context.search(line))


def money_number(line: str) -> bool:
    """Does this line hold a number that looks like money? True when the rules can't be read."""
    rules = _load(RULES_FILE)
    if rules is None:
        return True
    for m in _NUMBER.finditer(line):
        if rules.sign_before.search(line[:m.start()]) or rules.sign_after.match(line[m.end():]):
            return True
        if not _measured(rules, line, m.end()) and _MONEY_SHAPE.fullmatch(m.group()):
            return True
    return False


_DIGIT_RUN = re.compile(r"\d(?:[ -]?\d)*")  # digits in a row, spaces and dashes allowed


def long_number(line: str, digits: int = 4) -> bool:
    """At least `digits` digits in a row that aren't a measurement. True for any such number when the
    rules can't be read."""
    rules = _load(RULES_FILE)
    return any(sum(c.isdigit() for c in m.group()) >= digits and (rules is None or not _measured(rules, line, m.end()))
               for m in _DIGIT_RUN.finditer(line))


# ---------- all of them
def find(text: str, is_label: Callable[[str], bool] = _has_label) -> list[Found]:
    """Every pattern hit in the text, in text order."""
    if not text:
        return []
    found = (cards(text) + ibans(text) + keys(text) + id_numbers(text, is_label) + secret_files(text)
             + listed(text))
    return sorted(found, key=lambda f: (f.start, -f.end))


def hide(text: str, is_label: Callable[[str], bool] = _has_label) -> str:
    """The text with every card number, IBAN, API key, labelled ID number and listed format replaced by
    "[hidden]" (overlapping hits merged). Secret file names stay: they flag a window, they aren't secrets."""
    spans = sorted((f.start, f.end) for f in find(text, is_label) if f.kind != SECRET_FILE)
    out, at = [], 0
    for start, end in spans:
        if end <= at:
            continue
        out.append(text[at:max(start, at)])
        if start >= at:
            out.append(HIDDEN)
        at = end
    out.append(text[at:])
    return "".join(out)
