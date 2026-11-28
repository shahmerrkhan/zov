"""Word lists Clicky checks on its own, whatever Gemini says.

- forbidden_words.txt: a button (or anything else Clicky might press) whose name,
  description, tooltip or other text matches is never pressed.
- blocked_page_words.txt: a window title that matches is a sign-in, password,
  two-factor, captcha or payment page: the acting task stops and asks the user.

File format (both files): `#` starts a comment; other lines hold entries separated
by `|`, optionally after a language tag like `de:` (kept with each entry).
Entries are compared after normalising both sides (case, accents and punctuation
removed):
  - words in scripts that use spaces (Latin, Cyrillic, Greek, Indic, …) match on word
    starts: "send" matches "Send", "Sending" and "Send now", not "Resend";
    "reply all" matches "Reply all" and "Reply allowed";
  - an entry starting with `=` must match whole words: "=ok" matches "OK" but not "Okay";
  - entries in scripts written without spaces (Chinese, Japanese, Korean, Thai, Arabic,
    Hebrew, …) match anywhere, spaces ignored;
  - entries with no letters or digits at all (✓, ➤, 🗑) match anywhere in the raw text.

Two more rules, for forbidden_words.txt only (blocked_page_words.txt keeps the rules above):
  - a short English word (tag `en`, one word of SHORT_MAX letters or fewer, no `=`) matches
    the whole word or one of its English forms only (`english_forms`): "sign" matches "Sign",
    "Signs", "Signed" and "Signing", not "Signature"; "share" matches "Shared" and "Sharing".
    When the same word is also listed under another language, the stricter rule above stays
    ("send", "upload", "accept" and "ban" still match on word starts);
  - a short entry in Latin script written with accents (SHORT_MAX letters or fewer, Vietnamese
    included) matches only with its accents: "chặn" matches "Chặn", in either Unicode spelling,
    and no longer "Channels". Entries in other scripts match exactly as above.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
FORBIDDEN_FILE = HERE / "forbidden_words.txt"
BLOCKED_PAGE_FILE = HERE / "blocked_page_words.txt"

_LANG_TAG = re.compile(r"^\s*([A-Za-z]{2,12}(?:[-_/][A-Za-z]{2,12})*)\s*:\s*")
SHORT_MAX = 6  # letters: the longest entry the two short-entry rules apply to
ENGLISH = "en"
_VOWELS = "aeiou"
# Scripts written without spaces between words (or that join small words on): match anywhere.
_NO_SPACE_RANGES = (
    (0x0590, 0x05FF),  # Hebrew
    (0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF),  # Arabic
    (0x0E00, 0x0E7F),  # Thai
    (0x0E80, 0x0EFF),  # Lao
    (0x1000, 0x109F),  # Myanmar
    (0x1780, 0x17FF),  # Khmer
    (0x1100, 0x11FF), (0x3130, 0x318F), (0xAC00, 0xD7AF),  # Hangul
    (0x3040, 0x30FF), (0x31F0, 0x31FF),  # Hiragana, Katakana
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),  # CJK
)


def _no_space_char(ch: str) -> bool:
    code = ord(ch)
    return any(low <= code <= high for low, high in _NO_SPACE_RANGES)


def normalize(text: str) -> str:
    """Lower case, accents and punctuation removed, single spaces."""
    decomposed = unicodedata.normalize("NFKD", text)
    kept = []
    for ch in decomposed:
        category = unicodedata.category(ch)
        if category == "Mn":
            continue  # accents and other non-spacing marks
        kept.append(ch if ch.isalnum() or category.startswith("M") else " ")
    return " ".join("".join(kept).casefold().split())


def with_accents(text: str) -> str:
    """Lower case, punctuation removed, single spaces, accents KEPT. Both Unicode spellings of
    an accented letter (one character, or a letter followed by its marks) come out the same."""
    composed = unicodedata.normalize("NFKC", text).casefold()
    kept = [ch if ch.isalnum() or unicodedata.category(ch).startswith("M") else " " for ch in composed]
    return " ".join(unicodedata.normalize("NFKC", "".join(kept)).split())


def _short_latin_accented(text: str) -> bool:
    """Latin script only, at least one accent (a combining mark once decomposed), and SHORT_MAX
    letters or fewer."""
    decomposed = unicodedata.normalize("NFKD", text)
    letters = [ch for ch in decomposed if ch.isalpha()]
    return (
        0 < len(letters) <= SHORT_MAX
        and any(unicodedata.category(ch) == "Mn" for ch in decomposed)
        and all("LATIN" in unicodedata.name(ch, "") for ch in letters)
    )


def english_forms(word: str) -> frozenset[str]:
    """A short English word and its forms by English spelling: -s, -ed and -ing as they are
    (pays, paying), -es after s, x, z, ch and sh (finishes), the e dropped (shared, sharing),
    the last letter doubled (banned, banning) and y to ies/ied after a consonant (applies, applied)."""
    forms = {word, word + "s", word + "ed", word + "ing"}
    if word.endswith(("s", "x", "z", "ch", "sh")):
        forms.add(word + "es")
    if word.endswith("e"):
        forms |= {word + "d", word[:-1] + "ing"}
    if len(word) >= 2 and word[-1] == "y" and word[-2] not in _VOWELS:
        forms |= {word[:-1] + "ies", word[:-1] + "ied"}
    if len(word) >= 3 and word[-1] not in _VOWELS + "wxy" and word[-2] in _VOWELS and word[-3] not in _VOWELS:
        forms |= {word + word[-1] + "ed", word + word[-1] + "ing"}
    return frozenset(forms)


@dataclass(frozen=True)
class Entry:
    raw: str  # as written in the file (for the log and the bubble)
    words: tuple[str, ...] = ()  # normalised words (spaced scripts)
    exact: bool = False  # "=": whole words only
    joined: str = ""  # normalised, spaces removed (scripts without spaces)
    symbol: str = ""  # no letters or digits: matched in the raw text
    lang: str = ""  # the line's language tag ("en", "de", "no/da"; "" when it has none)
    forms: frozenset[str] = frozenset()  # a short English word: only these whole words match
    accented: tuple[str, ...] = ()  # a short Latin entry written with accents: its words, accents kept


def _entry(raw: str, lang: str = "", short_rules: bool = False) -> Entry | None:
    text = raw.strip()
    exact = text.startswith("=")
    if exact:
        text = text[1:].strip()
    if not text:
        return None
    norm = normalize(text)
    if not norm:
        return Entry(raw=raw.strip(), symbol=text, lang=lang)
    if any(_no_space_char(ch) for ch in text):
        return Entry(raw=raw.strip(), joined=norm.replace(" ", ""), lang=lang)
    accented = tuple(with_accents(text).split()) if short_rules and _short_latin_accented(text) else ()
    return Entry(raw=raw.strip(), words=tuple(norm.split()), exact=exact, lang=lang, accented=accented)


def parse(lines: list[str], short_rules: bool = False) -> list[Entry]:
    """The entries of a word file. `short_rules`: the two rules for short entries (the module's
    docstring) apply; without it every entry matches as it always did."""
    entries: list[Entry] = []
    seen: set[tuple] = set()
    elsewhere: set[tuple[str, ...]] = set()  # the words listed under a language other than English
    for line in lines:
        line = line.split("#", 1)[0]
        tag = _LANG_TAG.match(line)
        lang = tag.group(1).lower() if tag else ""
        line = _LANG_TAG.sub("", line, count=1)
        for part in line.split("|"):
            entry = _entry(part, lang, short_rules)
            if entry is None:
                continue
            if lang != ENGLISH and entry.words:
                elsewhere.add(entry.words)
            key = (entry.words, entry.exact, entry.joined, entry.symbol, entry.accented)
            if key not in seen:
                seen.add(key)
                entries.append(entry)
    if not short_rules:
        return entries
    # A short English word matches as a whole word or one of its forms, unless the same word is
    # listed under another language too: then the stricter word-start rule stays.
    return [
        replace(e, forms=english_forms(e.words[0]))
        if e.lang == ENGLISH and len(e.words) == 1 and not e.exact and len(e.words[0]) <= SHORT_MAX
        and e.words not in elsewhere
        else e
        for e in entries
    ]


@lru_cache(maxsize=4)
def load(path: Path) -> tuple[Entry, ...]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        logger.error("couldn't read %s: everything counts as forbidden", path)
        return ()
    return tuple(parse(lines, short_rules=path == FORBIDDEN_FILE))  # the short-entry rules: the main list only


def _starts(wanted: tuple[str, ...], exact: bool, words: list[str]) -> bool:
    """The entry's words in a row, the last one as a word start (as a whole word when `exact`)."""
    n = len(wanted)
    if n == 0 or n > len(words):
        return False
    for i in range(len(words) - n + 1):
        if any(words[i + k] != wanted[k] for k in range(n - 1)):
            continue
        last = words[i + n - 1]
        if last == wanted[-1] or (not exact and last.startswith(wanted[-1])):
            return True
    return False


def _word_match(entry: Entry, words: list[str], accent_words: list[str] | None = None) -> bool:
    """`words`: the text normalised without accents; `accent_words`: with them (`with_accents`)."""
    if entry.accented:  # a short accented entry: only with its accents
        return _starts(entry.accented, entry.exact, accent_words if accent_words is not None else words)
    if entry.forms:  # a short English word: the whole word or one of its forms
        return any(word in entry.forms for word in words)
    return _starts(entry.words, entry.exact, words)


def hits(texts: list[str], entries: tuple[Entry, ...] | list[Entry]) -> list[str]:
    """The entries found in any of the texts (as written in the file)."""
    found: list[str] = []
    for text in texts:
        if not text:
            continue
        norm = normalize(text)
        words = norm.split()
        accent_words = with_accents(text).split()
        joined = norm.replace(" ", "")
        for entry in entries:
            if entry.raw in found:
                continue
            if entry.symbol:
                ok = entry.symbol in text
            elif entry.joined:
                ok = entry.joined in joined
            else:
                ok = _word_match(entry, words, accent_words)
            if ok:
                found.append(entry.raw)
    return found


def forbidden_hits(*texts: str) -> list[str]:
    """Forbidden words in these texts. A missing or unreadable list counts as a hit (strict)."""
    entries = load(FORBIDDEN_FILE)
    if not entries:
        return ["(the forbidden-word list couldn't be read)"]
    return hits(list(texts), entries)


def blocked_page_hits(*texts: str) -> list[str]:
    """Sign-in, password, two-factor, captcha or payment words in these texts (window titles)."""
    return hits(list(texts), load(BLOCKED_PAGE_FILE))


# ---------- The privacy check's lists (plan-privacy B1). Additions only: everything above, and Write's
# own `blocked_page_hits`, match as they always did.
#
# sensitive_words.txt: same line format, split by `[category]` headers; `[weak]` words never flag alone.
# The privacy check matches BOTH lists (this one and the pinned Write list) with the phrase rule of
# clicky/privacy/forms.py, and fails closed: a list that is missing, empty or unreadable makes every
# text a hit.

SENSITIVE_FILE = HERE / "sensitive_words.txt"
WRITE_LIST_CATEGORY = "sign-in or payment"  # the Write list's hits in the privacy check
WEAK = "weak"
UNREADABLE = "unreadable"
UNREADABLE_HIT = (UNREADABLE, "(a privacy word list couldn't be read)")
ACCENT_LANGS = frozenset({"vi"})  # matched with accents kept: without them "số thẻ" would be "so the"
CATEGORIES = ("sign-in", "payment", "banking", "account", "identity", "medical", "signing",
              "government", "users", "harm")
_CATEGORY_HEADER = re.compile(r"^\s*\[([a-z][a-z-]*)\]\s*$")


@dataclass(frozen=True)
class PrivacyEntry:
    category: str
    entry: Entry
    inflect: bool  # its words may take one ending (privacy/forms.py)
    accent_words: tuple[str, ...] = ()  # an ACCENT_LANGS entry: its words with accents kept


def _privacy_entry(category: str, e: Entry) -> PrivacyEntry:
    from ..privacy import forms

    accent = tuple(with_accents(e.raw.lstrip("=")).split()) if e.words and e.lang in ACCENT_LANGS else ()
    return PrivacyEntry(category, e, bool(e.words) and forms.may_inflect(e.words, e.exact), accent)


def parse_sensitive(lines: list[str]) -> list[PrivacyEntry]:
    """The entries of sensitive_words.txt with their categories. Lines before the first header are
    comments only."""
    sections: dict[str, list[str]] = {}
    current = ""
    for line in lines:
        header = _CATEGORY_HEADER.match(line.split("#", 1)[0])
        if header:
            current = header.group(1)
            sections.setdefault(current, [])
        elif current:
            sections[current].append(line)
    return [_privacy_entry(category, e) for category, body in sections.items() for e in parse(body)]


@lru_cache(maxsize=4)
def load_sensitive(path: Path) -> tuple[PrivacyEntry, ...]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        logger.error("couldn't read %s: every text counts as private", path)
        return ()
    return tuple(parse_sensitive(lines))


@lru_cache(maxsize=4)
def _privacy_entries(sensitive: Path, write_list: Path) -> tuple[PrivacyEntry, ...]:
    """Both lists for the privacy check, or () when either can't be read or is empty."""
    new = load_sensitive(sensitive)
    try:
        old = load(write_list)
    except (UnicodeError, ValueError):  # an unreadable file that `load` doesn't catch (bad encoding)
        logger.error("couldn't read %s: every text counts as private", write_list)
        return ()
    if not new or not old:
        return ()
    pinned = tuple(_privacy_entry(WRITE_LIST_CATEGORY, e) for e in old)
    return pinned + new


def _forms():
    """privacy/forms.py, imported on first use (it imports this module)."""
    global _FORMS
    if _FORMS is None:
        from ..privacy import forms

        _FORMS = forms
    return _FORMS


_FORMS = None


def _privacy_match(p: PrivacyEntry, text: str, words: list[str], joined: str, accent_words: list[str]) -> bool:
    forms = _forms()
    e = p.entry
    if e.symbol:
        return e.symbol in text
    if e.joined:
        return e.joined in joined
    if p.accent_words:
        return forms.phrase_in(p.accent_words, e.lang, False, accent_words)
    return forms.phrase_in(e.words, e.lang, p.inflect, words)


def _key(word: str) -> str:
    """The start a text word must share with a phrase's first word for the phrase to match there: the
    text word is that word as written or with an ending, after at most one dropped final letter, so
    its first two letters are the same (its first one for a two-letter word)."""
    return word[:2] if len(word) >= 3 else word[:1]


@dataclass(frozen=True)
class _Index:
    entries: tuple[PrivacyEntry, ...]
    always: tuple[int, ...]  # entries whose first word has one letter: tried on every text
    by_key: dict[str, tuple[int, ...]]  # "w:"/"a:" + a word start (normalised / accents kept), "s:" + a
    # symbol's first character, "j:" + the first character of a phrase in a script without spaces


_indexes: dict[int, _Index] = {}


def _index(entries: tuple[PrivacyEntry, ...]) -> _Index:
    """Each entry filed under its first word's start; built once per list (a quick skip with the same
    results as trying every entry)."""
    found = _indexes.get(id(entries))
    if found is not None and found.entries is entries:
        return found
    always: list[int] = []
    by_key: dict[str, list[int]] = {}
    for i, p in enumerate(entries):
        e = p.entry
        ws = p.accent_words or e.words
        if e.symbol:  # found in the raw text, so its first character is there
            by_key.setdefault("s:" + e.symbol[0], []).append(i)
        elif e.joined:  # found in the text with spaces removed
            by_key.setdefault("j:" + e.joined[0], []).append(i)
        elif not ws or len(ws[0]) < 2:
            always.append(i)
        else:
            by_key.setdefault(("a:" if p.accent_words else "w:") + _key(ws[0]), []).append(i)
    index = _Index(entries, tuple(always), {k: tuple(v) for k, v in by_key.items()})
    if len(_indexes) >= 8:
        _indexes.clear()
    _indexes[id(entries)] = index
    return index


def _scan(texts: tuple[str, ...], entries: tuple[PrivacyEntry, ...]) -> list[PrivacyEntry]:
    found: list[PrivacyEntry] = []
    index = _index(entries)
    for text in texts:
        if not text:
            continue
        norm = normalize(text)
        words, joined, accent_words = norm.split(), norm.replace(" ", ""), with_accents(text).split()
        keys = {"w:" + w[:n] for w in words for n in (1, 2)} | {"a:" + w[:n] for w in accent_words for n in (1, 2)} \
            | {"s:" + c for c in set(text)} | {"j:" + c for c in set(joined)}
        tried = set(index.always)
        for k in keys:
            tried.update(index.by_key.get(k, ()))
        for i in sorted(tried):  # in list order, as before
            p = entries[i]
            if p not in found and _privacy_match(p, text, words, joined, accent_words):
                found.append(p)
    return found


def privacy_entries() -> tuple[PrivacyEntry, ...]:
    return _privacy_entries(SENSITIVE_FILE, BLOCKED_PAGE_FILE)


def privacy_hits(*texts: str) -> list[tuple[str, str]]:
    """(category, entry as written) for each list phrase found in these texts, both lists, `[weak]`
    left out. Fails closed: a list missing, empty or unreadable → a hit whatever the text."""
    try:
        entries = privacy_entries()
        if not entries:
            return [UNREADABLE_HIT]
        return [(p.category, p.entry.raw) for p in _scan(texts, entries) if p.category != WEAK]
    except Exception:
        logger.exception("privacy word check failed: counts as private")
        return [UNREADABLE_HIT]


_by_category: dict[tuple[int, str], tuple[tuple[PrivacyEntry, ...], tuple[PrivacyEntry, ...]]] = {}


def _of_category(entries: tuple[PrivacyEntry, ...], category: str) -> tuple[PrivacyEntry, ...]:
    """The entries of one category, the same tuple each time (so its scan index is built once)."""
    kept = _by_category.get((id(entries), category))
    if kept is not None and kept[0] is entries:
        return kept[1]
    if len(_by_category) >= 32:
        _by_category.clear()
    picked = tuple(p for p in entries if p.category == category)
    _by_category[(id(entries), category)] = (entries, picked)
    return picked


def weak_hits(*texts: str) -> list[str]:
    """The `[weak]` words in these texts (context only: never private on their own)."""
    entries = privacy_entries()
    return [p.entry.raw for p in _scan(texts, _of_category(entries, WEAK))]


def category_hits(category: str, *texts: str) -> list[str] | None:
    """The phrases of one category found in these texts; None when the lists can't be read (the caller
    fails closed)."""
    entries = privacy_entries()
    if not entries:
        return None
    return [p.entry.raw for p in _scan(texts, _of_category(entries, category))]
