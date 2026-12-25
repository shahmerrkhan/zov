"""The safety rules for the web hands. The extension only reports what it sees; Zov decides here.

Page text is looked at and thrown away: nothing in this file logs it, stores it or passes it on.
"""

from __future__ import annotations

import itertools
import re
import time
import unicodedata
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

from ..acting import words

# What a person can read or hear on an item. Its HTML name and its description are not here: the first
# is never shown, the second doesn't say what the item is.
NAMING = ("label", "visible", "title", "value", "alt", "inner")


class Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def readable(text: object) -> bool:
    """Does it hold a letter, digit, sign or symbol? Blanks, invisible characters and the private
    codes that icon fonts use say nothing."""
    return isinstance(text, str) and any(unicodedata.category(c)[0] in "LNPS" for c in text)


# Letters that draw nothing at all (Hangul fillers). Every other invisible character has the category Cf.
_BLANK_LETTERS = "\u115f\u1160\u3164\uffa0"
# Alphabets with letters that look the same.
_ALIKE = ("LATIN", "CYRILLIC", "GREEK", "COPTIC", "ARMENIAN", "CHEROKEE")


def as_read(*texts: str) -> list[str]:
    """The texts, and each one again as the eye reads it: without characters that can't be seen, which
    would hide a word from a word list ("De-lete" with an invisible hyphen)."""
    seen = ["".join(c for c in text if unicodedata.category(c) != "Cf" and c not in _BLANK_LETTERS) for text in texts]
    return [*texts, *(new for new, text in zip(seen, texts, strict=True) if new != text)]


def _look_alike(text: str) -> bool:
    """Does one word mix alphabets whose letters look the same? Then it may not say what it seems to.
    Two letters are a unit (a Greek "mu" before "m")."""
    for word in re.findall(r"[^\W\d_]{3,}", unicodedata.normalize("NFKC", "".join(as_read(text)[-1:]))):
        if len({name for c in word for name in _ALIKE if unicodedata.name(c, "").startswith(name)}) > 1:
            return True
    return False


def names(item: dict) -> list[str]:
    """Every readable text that names the item."""
    texts = item.get("texts")
    texts = texts if isinstance(texts, dict) else {}
    found = [texts[key] for key in NAMING if readable(texts.get(key))]
    if not found and item.get("input") == "submit":
        found = ["submit"]  # the browser itself writes "Submit" on one that has no words
    return found


def check_named(item: dict) -> None:
    """A button Zov can't name is a button Zov can't judge."""
    if item.get("role") != "text box" and not names(item):
        raise Refused("unnamed")


# Things that take a click themselves, whatever they sit in.
CONTROLS = frozenset({"button", "input", "select", "textarea", "summary", "iframe", "frame", "object",
                      "embed", "audio", "video"})


def _another(node: dict, outside: dict, item: dict) -> bool:
    """Is this part, on top of the item at the spot, a control of its own? `outside` is what holds it."""
    if node.get("own"):
        return False  # the box behind an item that is itself a label
    return bool(
        node.get("tag") in CONTROLS or (node.get("tag") == "a" and node.get("href"))
        or node.get("control") or node.get("role") or node.get("onclick") or node.get("tabindex")
        or (node.get("editable") and not item.get("editable"))
        or (node.get("cursor") == "pointer" and outside.get("cursor") != "pointer")
    )


def _chain(look: dict) -> list[dict]:
    """What is at the spot, from the top down to the item. Raises Refused unless the item is there."""
    under = look.get("under")
    chain = under.get("chain") if isinstance(under, dict) else None
    if not isinstance(chain, list) or not chain or not all(isinstance(node, dict) for node in chain):
        raise Refused("covered")
    if under.get("uncovered") is not True or chain[-1].get("item") is not True:
        raise Refused("covered")
    return chain


def check_on_top(look: dict) -> None:
    """With the mouse already there: the item itself is on top, or a plain part of it (its icon or text)."""
    chain = _chain(look)
    if any(_another(node, outside, chain[-1]) for node, outside in itertools.pairwise(chain)):
        raise Refused("covered")


KNOWN = frozenset({"link", "button", "text box", "password box", "checkbox", "radio button", "dropdown",
                   "file picker", "tab", "menu item", "option", "switch"})
LABEL_MAX = 40  # characters: longer than this is a block of the page, not a button


def check_kind(look: dict) -> None:
    """Something of unknown kind is clicked only if it plainly acts as a button: a pointing hand, and a
    short name that can be read. (That it is really on top holds for every kind: `check_on_top`.)"""
    if look.get("role") in KNOWN:
        return
    full = look.get("full")
    lengths = [full.get(key) for key in ("label", "visible")] if isinstance(full, dict) else [None]
    texts = look.get("texts") if isinstance(look.get("texts"), dict) else {}
    words = f"{look.get('label')} {texts.get('visible')}" if look.get("label") else str(texts.get("visible") or "")
    if (_chain(look)[0].get("cursor") != "pointer"
            or not all(type(length) is int and length <= LABEL_MAX for length in lengths)
            or not any(c.isalnum() for c in words)):
        raise Refused("look_only")


# Fields only you fill in: the browsers' own names for them (the HTML standard's autofill values).
PRIVATE_FIELDS = frozenset({"current-password", "new-password", "one-time-code"})


def _address_words(url: object) -> str:
    """The part of an address that names the page: its path, and a "#/..." route some sites use instead."""
    try:
        parts = urlsplit(url if isinstance(url, str) else "")
    except ValueError:
        raise Refused("unchecked") from None
    if parts.scheme not in ("http", "https", "file"):
        return ""
    route = parts.fragment if parts.fragment.startswith(("/", "!/")) else ""
    return unquote(f"{parts.path} {route}")


def stop_words() -> list[str]:
    """The stop words as written, for the extension to look for beside each box: it tells only which of
    these it found, never the page's words, which may repeat what you typed."""
    return [entry.raw.lstrip("=").strip() for entry in words.load(words.BLOCKED_PAGE_FILE)]


def _private_field(field: object) -> bool:
    if not isinstance(field, dict):
        raise Refused("unchecked")
    hints = str(field.get("autocomplete") or "").lower().split()
    if field.get("type") == "password" or any(h in PRIVATE_FIELDS or h.startswith("cc-") for h in hints):
        return True
    # A password shown as plain text: the box's own names, or the words beside it, say what it is for.
    return bool(words.blocked_page_hits(*as_read(str(field.get("words") or ""))))


def _holders(frames: list[dict], at: object) -> list[dict]:
    """The frame numbered `at` and every frame around it, up to the page. Raises Refused if that can't be told."""
    found: list[int] = []
    while at is not None:
        if type(at) is not int or not 0 <= at < len(frames) or at in found:
            raise Refused("unchecked")
        found.append(at)
        at = frames[at].get("parent")
    return [frames[i] for i in found]


def unread_frame(look: dict) -> bool:
    """Is there a frame the page shows that couldn't be read? Worth one more look before refusing."""
    frames = look.get("frames")
    if not isinstance(frames, list) or not all(isinstance(f, dict) for f in frames):
        return False  # nothing to go by: `check_page` refuses it
    try:
        return any(f.get("read") is not True and _shown(frames, i) for i, f in enumerate(frames))
    except Refused:
        return False


def _shown(frames: list[dict], at: int) -> bool:
    return not any(f.get("shown") is False for f in _holders(frames, at))


def check_page(look: dict) -> None:
    """Sign-in, password, payment and captcha pages are yours. Every frame of the page counts, read this
    moment: its title, its address and the fields it shows, on screen or not; then the item itself."""
    _check_frames(look.get("frames"), look.get("frame"))
    texts = look.get("texts") if isinstance(look.get("texts"), dict) else {}
    if words.blocked_page_hits(*as_read(str(look.get("label") or ""), *(str(text or "") for text in texts.values()))):
        raise Refused("stop_item")


def _check_frames(frames: object, at: object) -> None:
    """`at`: the frame the item is in. Raises Refused on a page to stay out of, or one that can't be told."""
    if not isinstance(frames, list) or not all(isinstance(f, dict) for f in frames) \
            or not words.load(words.BLOCKED_PAGE_FILE):
        raise Refused("unchecked")
    around = _holders(frames, at)
    if not around or around[-1] is not frames[0] or not all(f.get("read") is True for f in around):
        raise Refused("unchecked")
    hidden_hit = dark = False
    for i, frame in enumerate(frames):
        hidden = not _shown(frames, i)
        dark = dark or (frame.get("read") is not True and not hidden)
        if words.blocked_page_hits(*as_read(str(frame.get("title") or ""), _address_words(frame.get("url")))):
            if not hidden:
                raise Refused("stop_page")
            hidden_hit = True
        fields = frame.get("fields")
        if not isinstance(fields, list):
            raise Refused("unchecked")
        if any(_private_field(field) for field in fields) and not hidden:
            raise Refused("stop_page")
    # The word "password" on show anywhere and a plain text box on show: the extension's one yes/no.
    password_page = frames[0].get("password_page")
    if password_page is True:
        raise Refused("stop_page")
    if password_page is not False:
        raise Refused("unchecked")
    if dark:
        raise Refused("unchecked")  # a frame on show that wasn't read could hold a password box
    if hidden_hit:
        raise Refused("stop_hidden")


def check_look(look: dict) -> None:
    """Everything a fresh look must pass before a click, whatever the item says."""
    check_page(look)
    check_on_top(look)
    check_kind(look)


# What Zov asks about first, each with its own part of ask_words.txt.
ASK_FILE = Path(__file__).with_name("ask_words.txt")
FAMILIES = ("send", "pay", "delete", "merge", "comment")
TEXT_CUT = 500  # characters: the extension cuts a text here, so one this long wasn't read to its end


@lru_cache(maxsize=4)
def load_asks(path: Path) -> dict[str, list[words.Entry]]:
    """The entries of each of the five. Empty when the file or any one of the five is missing."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    parts: dict[str, list[str]] = {}
    current = ""
    for line in lines:
        header = re.match(r"\s*\[(\w+)\]\s*$", line)
        if header:
            current = header.group(1)
        elif current:
            parts.setdefault(current, []).append(line)
    found = {name: words.parse(parts.get(name, []), short_rules=True) for name in FAMILIES}
    return found if all(found.values()) else {}


def _plain(text: str, limit: int) -> str:
    """Page text for the bubble: one line, nothing invisible, not long."""
    text = " ".join("".join(c if c.isprintable() and unicodedata.category(c) != "Cf" else " " for c in text).split())
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def question(look: dict) -> tuple[str, str, str] | None:
    """What to ask before clicking this (the question, yes, no), or None when it needs no asking.
    Every text counts, also the ones that aren't its name, and then what the popup around it says.
    Raises Refused when the list can't be read, or the look doesn't say what popup there is."""
    asks = load_asks(ASK_FILE)
    if not asks:
        raise Refused("no_ask_words")
    popup = look.get("popup", False)  # None: it sits in no popup
    if popup is not None and not (isinstance(popup, dict) and isinstance(popup.get("text"), list)
                                  and isinstance(popup.get("long"), bool)):
        raise Refused("unchecked")
    every = [str(text) for text in (look.get("texts") or {}).values() if text]
    said = [*names(look), str(look.get("label") or ""), *every]
    around = [str(line) for line in popup["text"]] if popup else []

    def first(texts: list[str]) -> tuple[str, str] | None:
        return next(((family, text) for family in FAMILIES for text in texts
                     if words.hits(as_read(text), asks[family])), None)

    found = first(said)
    if found is None:
        in_popup = first(around)
        if in_popup:  # it isn't the button that says it: never "Send" as the yes
            found = ("", in_popup[1])
        else:
            cut = next((text for text in said if len(text) >= TEXT_CUT or _look_alike(text)), None)
            cut = cut or next((line for line in around if _look_alike(line)), None)
            if cut is None and popup and popup["long"]:
                cut = "a popup too long to check"
            if cut is None and look.get("unread") is not True:
                return None
            found = ("", cut or str(look.get("label") or "") or "a button")
    family, matched = found
    name = _plain((names(look) or [matched])[0], 60)
    also = "" if _plain(matched, 60) == name else f" ({_plain(matched, 60)})"
    try:
        site = urlsplit(look["frames"][0]["url"]).hostname or ""
    except (ValueError, TypeError, KeyError, IndexError):
        site = ""
    where = f" on {_plain(site, 80)}" if site else ""
    yes, no = ("Send", "Don't send") if family == "send" else ("Do it", "Don't")
    return f"May I press \u201c{name}\u201d{also}{where}?", yes, no


# Marks that wrap an address or end its sentence, but aren't part of it.
_EDGES_START = "<([{\"'\u201c\u2018"
_EDGES_END = ">)]}\"'\u201d\u2019.,;:!?"


def check_open(url: str, request: str, local_http: bool = False) -> None:
    """Zov opens only an https address that stands, letter for letter, in the user's own request."""
    if not request:
        raise Refused("no_request")
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise Refused("not_https") from None
    here = local_http and parts.scheme == "http" and host in ("127.0.0.1", "localhost")
    if not host or not (parts.scheme == "https" or here) or any(unicodedata.category(c) == "Cf" for c in url):
        raise Refused("not_https")
    if url not in (part for word in request.split() for part in (word, word.lstrip(_EDGES_START).rstrip(_EDGES_END))):
        raise Refused("not_in_request")


# A web address written without https or www: "example.org/x". Many programs turn one into a link.
_BARE_LINK = re.compile(r"(?<![\w@-])(?:[\w-]+\.)+[^\W\d_]{2,}(?![\w@])(?:[/?#]\S*)?")


def _bare_links(text: str) -> set[str]:
    found = {link.rstrip(_EDGES_END).casefold() for link in _BARE_LINK.findall("".join(as_read(text)[-1:]))}
    return found | {re.split(r"[/?#]", link)[0] for link in found}


def check_text(text: str, request: str) -> None:
    """Typed text may hold an email address, phone number or link only if the user's request holds it.
    (What the box already held isn't asked for: it never leaves the browser.)"""
    from ..writing.fill import made_up_contacts  # here, not above: it loads far more than the terminal needs

    if not request:
        raise Refused("no_request")
    if made_up_contacts(as_read(text), [request]) or _bare_links(text) - _bare_links(request):
        raise Refused("made_up")


MAX_STEPS, MAX_SECONDS, MAX_TABS = 30, 300.0, 4  # the project's numbers for one task


class Request:
    """What the user asked for, in their own words, and what Zov has used up on it. Only a new request
    from the user starts the counting again."""

    def __init__(self, text: str, clock: Callable[[], float] = time.monotonic) -> None:
        self.text = text
        self.steps = 0
        self.tabs = 0
        self._clock = clock
        self._started = clock()
        self._paused_at: float | None = None

    def pause(self) -> None:
        self._paused_at = self._clock()

    def resume(self) -> None:
        if self._paused_at is not None:
            self._started += self._clock() - self._paused_at
            self._paused_at = None

    def check(self) -> None:
        """Raises Refused when nothing more may be done for it."""
        if self.steps >= MAX_STEPS:
            raise Refused("limit_steps")
        if self._clock() - self._started >= MAX_SECONDS:
            raise Refused("limit_time")
        if self.tabs > MAX_TABS:  # a page's own script opened more than were allowed
            raise Refused("limit_tabs")

    def check_new_tab(self) -> None:
        if self.tabs >= MAX_TABS:
            raise Refused("limit_tabs")


class ModelItem(NamedTuple):
    """One line of the list a model may see. `label` is text the privacy gate has cleared."""

    n: int
    role: str
    label: str
    filled: bool


def for_model(reply: dict) -> list[ModelItem]:
    """The only way a list reaches a model: from the browser's reply to `list`, with everything private left
    out. A private page, or one Zov wouldn't act on, gives nothing; so does anything that can't be checked.
    A private frame gives none of its items, and an item with a private text is dropped whole."""
    from ..privacy import check, gate  # here, not above: far more than the terminal needs

    frames, items = reply.get("frames"), reply.get("items")
    try:
        _check_frames(frames, 0)
        if any(check.title_category(t) for t in as_read(str(frames[0].get("title") or ""))) or check.address_category(str(frames[0].get("url") or "")):
            return []
        private = {i for i, frame in enumerate(frames) if check.address_category(str(frame.get("url") or ""))
                   or check.text_category(*as_read(str(frame.get("title") or "")))}
        shown = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or type(item.get("n")) is not int or not isinstance(item.get("texts"), dict):
                continue
            around = _holders(frames, item.get("frame"))
            if not around or any(frame is frames[i] for frame in around for i in private):
                continue
            # The texts as they are, before anything is hidden in them. The label is cut short, so a number or
            # address in it may be cut too: the longer texts are looked at as well.
            raw = str(item.get("label") or "")
            if check.text_category(*as_read(raw, *(str(text or "") for text in item["texts"].values()))):
                continue
            label = gate.label(gate.cleared(raw))
            if label is None:
                continue
            role = item["role"] if item.get("role") in KNOWN else "clickable"
            shown.append(ModelItem(item["n"], role, label, bool(item.get("filled"))))
        return shown
    except Refused:
        return []
