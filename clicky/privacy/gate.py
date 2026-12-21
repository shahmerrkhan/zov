"""The gate (plan-privacy §4 step 5): the only kinds of text and image that may leave the machine.

Every part of an outgoing model or search request is one of the gate's own types, made only here:
- `UserWords`: the user's own typed or spoken words (transcripts, the name reply);
- `ClearedText`: screen-derived text after the window check's word lists and patterns;
- `FixedText`: Clicky's own prompt templates (string literals and ALL_CAPS constants only; the
  no-bypass scan finds every `fixed` / `fill` / `plain_system_prompt` call however the gate is
  imported or renamed, and refuses any other use of those names);
- `ModelText`: Gemini's own earlier answers, made only from the reply to a request that passed the
  gate this session;
- `SearchText`: web search results; `CodeText`: Code mode's closing text; `RestoredText`: drafts and
  requests reloaded from disk after a restart (marked restored);
- `Prompt`: a prompt put together from gate-typed parts (`prompt`, `fill`);
- `SystemPrompt`: the system prompt, from `FixedText` and `ModelText` parts (or a `Prompt` of only those);
- `ClearedPixels` (masked full-size pixels, local only) and `ClearedImage` (the encoded image that
  may be sent, only when the look's OCR check passed: N2).

Every text type is a `str` subclass that only this module can construct, so any change made outside
the gate's helpers (`+`, `.strip()`, an f-string, slicing) gives a plain `str`, which the door
refuses. The same holds for `ClearedImage` (a `bytes` subclass) and `ClearedPixels`. The gate also
remembers what it made (B3R R9): a gate text made around the key (`str.__new__`) or retyped afterwards
(`__class__`), or an image made around it (`bytes.__new__`), is refused like plain text.

Every text gets the D7 pass when it is made and again at the door: card numbers (Luhn), IBANs
(mod 97) and API-key shapes become "[hidden]". The word lists are never applied to `UserWords`.

`check_request` / `seal` / `is_sealed` are for the provider door (`llm/door.py`) and the provider
clients only. The makers (`user_words`, `restored`, `search_text`, `code_text`, `model_reply`,
`from_mask`, `seal`) and the private names (`_KEY`, `_same`, `_image`, `sendable`, `local_copy`) are
used outside this module only at the sites the no-bypass scan approves, never through `getattr`,
`setattr`, `__dict__`, `__new__` or a `__class__` change; no other underscore name of this module, nor
the gate's own attributes (`_kinds`, `_origin`, `_gate_seal`), is used outside it at all (R9). Nothing here is sent anywhere, logged with its text, or stored on disk.
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import re
import string
import weakref
from typing import Any, Self

from ..acting import words
from . import patterns

HIDDEN = patterns.HIDDEN
PRIVATE_WINDOW = "private window"

_KEY = object()  # only this module holds it: the gate types can't be made anywhere else

# Every gate text this module made, by (id, type) (B3R R9): one made around the key (`str.__new__`) or
# given a gate type afterwards (`__class__`) isn't here, so it is refused like plain text. A str subclass
# can be weakly held, so an entry goes when its text does.
_made: weakref.WeakValueDictionary[tuple[int, type], Any] = weakref.WeakValueDictionary()
# Digests of every ClearedImage this module encoded (a bytes subclass can't be weakly held): an image made
# around the key (`bytes.__new__`) isn't here, so the door refuses it.
_encoded: set[bytes] = set()


def _image_digest(data: bytes) -> bytes:
    return hashlib.blake2b(bytes(data), digest_size=20).digest()


def _ours(value: object) -> bool:
    """`value` is a gate text this module made, still of the type it was made as."""
    return _made.get((id(value), type(value))) is value


class Refused(Exception):
    """The door won't send this request. `str(exc)` names the part (never its text)."""


# ---------------------------------------------------------------------------------------------------
# D7: the strong-pattern pass


def strong_hide(text: str) -> str:
    """Card numbers, IBANs and API-key shapes replaced by "[hidden]" (D7). No word list, no ID rule:
    this runs on the user's own words too, where "password" must stay."""
    if not text:
        return text
    spans = sorted((f.start, f.end) for f in patterns.cards(text) + patterns.ibans(text) + patterns.keys(text))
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


# ---------------------------------------------------------------------------------------------------
# The text types


class GateText(str):
    """Base of the gate's text types. Constructed only by this module."""

    kind = "gate text"
    hide_on_make = True  # the D7 pass when made (model replies: only at the door, see ModelText)

    def __new__(cls, value: str, key: object = None, origin: int = 0) -> Self:
        if key is not _KEY:
            raise TypeError("only the privacy gate makes gate text")
        obj = super().__new__(cls, strong_hide(str(value)) if cls.hide_on_make else str(value))
        obj._origin = origin
        _made[(id(obj), cls)] = obj
        return obj

    def __reduce__(self):  # a pickled or copied gate text comes back as plain text
        return (str, (str(self),))


class UserWords(GateText):
    kind = "user words"


class ClearedText(GateText):
    kind = "cleared text"


class FixedText(GateText):
    kind = "fixed text"


class ModelText(GateText):
    """Gemini's own answer. Shown and typed as written; the D7 pass runs when it goes back out
    through the door (history, summaries), not when it arrives."""

    kind = "model text"
    hide_on_make = False


class SearchText(GateText):
    kind = "search text"


class CodeText(GateText):
    kind = "code text"


class RestoredText(GateText):
    kind = "restored text"
    restored = True


class Prompt(GateText):
    """Put together by the gate from gate-typed parts; it records the kinds of part it holds (`_kinds`),
    so the door can tell a history answer or a system prompt made only of allowed parts (plan §15 R2)."""

    kind = "prompt"
    _kinds: frozenset[str] | None = None  # None: unknown parts (refused wherever kinds are checked)


class SystemPrompt(GateText):
    kind = "system prompt"
    _kinds: frozenset[str] | None = None


TEXT_TYPES = (UserWords, ClearedText, FixedText, ModelText, SearchText, CodeText, RestoredText, Prompt)
HISTORY_USER_TYPES = (UserWords, RestoredText)
# A history answer: Gemini's answer, a restored draft, or what Clicky showed for a typed plan (a Prompt put
# together by the gate from the plan's model-text pieces, their short box labels and the user's name).
HISTORY_ANSWER_TYPES = (ModelText, RestoredText, Prompt)
SEARCH_CONTEXT_TYPES = (SearchText, Prompt)
SYSTEM_PARTS = (FixedText, ModelText, Prompt)
QUERY_TYPES = (UserWords, ModelText, Prompt)

# Part kinds (plan §15 R2, F4, F5). Cleared text counts as a label only when it is short and one line.
LABEL_KIND, SCREEN_KIND = "cleared label", "cleared text"
LABEL_MAX = 80
HISTORY_ANSWER_KINDS = frozenset({ModelText.kind, FixedText.kind, LABEL_KIND, UserWords.kind, RestoredText.kind})
SYSTEM_KINDS = frozenset({FixedText.kind, ModelText.kind})


def _kinds_of(value: GateText) -> frozenset[str] | None:
    """The part kinds a gate text stands for: a prompt's recorded ones, else its own type's."""
    if type(value) in (Prompt, SystemPrompt):
        return value._kinds
    if type(value) is ClearedText:
        return frozenset({LABEL_KIND if len(value) <= LABEL_MAX and "\n" not in value else SCREEN_KIND})
    return frozenset({value.kind})


def _with_kinds(obj: GateText, kinds: frozenset[str] | None) -> GateText:
    if type(obj) in (Prompt, SystemPrompt):
        obj._kinds = kinds
    return obj


def _union(parts) -> frozenset[str] | None:
    out: set[str] = set()
    for part in parts:
        kinds = _kinds_of(part)
        if kinds is None:
            return None
        out |= kinds
    return frozenset(out)


def _same(kind: type, value: str, like: GateText | None = None) -> GateText:
    obj = kind(value, _KEY, like._origin if like is not None else 0)
    if kind in (Prompt, SystemPrompt):  # a changed prompt holds the same kinds of part
        _with_kinds(obj, _kinds_of(like) if like is not None and type(like) is kind else None)
    return obj


def _gate_text(value: object) -> bool:
    return type(value) in TEXT_TYPES and _ours(value)


# ---------- makers


def user_words(text: str) -> UserWords:
    """The user's own typed or spoken words. The word lists don't apply (D7)."""
    return UserWords(text or "", _KEY)


def fixed(text: str) -> FixedText:
    """One of Clicky's own prompt templates (a string literal or an ALL_CAPS constant: scanned)."""
    return FixedText(text or "", _KEY)


def cleared(text: str | None) -> ClearedText:
    """Screen-derived text (element names, box text, button text, page text) after step 2's checks:
    a word-list hit hides the whole text, a pattern hit only the match. An unreadable word list hides
    everything (fail closed)."""
    if not text:
        return ClearedText("", _KEY)
    if words.privacy_hits(text):
        return ClearedText(HIDDEN, _KEY)
    return ClearedText(patterns.hide(text), _KEY)


def title(text: str | None, private: bool) -> ClearedText:
    """A window title for a prompt: "private window" for a private one (never its words), else the
    title cleaned like any screen text. An empty or unreadable title counts as private (U4)."""
    if private or not text or not text.strip():
        return ClearedText(PRIVATE_WINDOW, _KEY)
    return cleared(text)


def search_text(text: str | None) -> SearchText:
    """Web search results (titles, snippets, site names): D7 pass only (D8)."""
    return SearchText(text or "", _KEY)


def site_of(url: GateText) -> SearchText:
    """A search result's site name (its address's host, without "www."), keeping the result's type: the
    door stays the only place search text is made (plan §15 R3). Plain text is refused."""
    if type(url) is not SearchText or not _ours(url):
        raise Refused("a site name comes only from a search result's address")
    plain = str(url).strip()
    rest = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", plain)
    host = re.split(r"[/?#]", rest, maxsplit=1)[0].rsplit("@", 1)[-1]
    host = host.split("]")[0].lstrip("[") if host.startswith("[") else host.split(":")[0]
    return _same(SearchText, (host.lower() or plain).removeprefix("www."), url)


def code_text(text: str | None) -> CodeText:
    """Code mode's closing text, for the spoken summary only (D8)."""
    return CodeText(text or "", _KEY)


def restored(text: str | None) -> RestoredText:
    """A draft, request or earlier piece reloaded from disk after a restart (D8)."""
    return RestoredText(text or "", _KEY)


def label(text: GateText | None) -> ClearedText | None:
    """A box label for a prompt, from screen text or a restored label, re-checked against the word
    lists and patterns. A label that fails the check is dropped (None)."""
    if text is None:
        return None
    if type(text) not in (ClearedText, RestoredText) or not _ours(text):
        raise Refused("a box label must be cleared or restored text")
    plain = str(text)
    if plain == HIDDEN or words.privacy_hits(plain) or patterns.find(plain):
        return None
    return ClearedText(plain, _KEY)


# ---------- helpers that keep the type


def _need(value: object, what: str = "text") -> GateText:
    if not _gate_text(value) and not (type(value) is SystemPrompt and _ours(value)):
        raise Refused(f"{what} is not gate text")
    return value  # type: ignore[return-value]


def trim(text: GateText, chars: str | None = None) -> GateText:
    _need(text)
    return _same(type(text), str(text).strip(chars), text)


def upper_first(text: GateText) -> GateText:
    """The first character upper-cased (a piece's label in the bubble), same type."""
    _need(text)
    plain = str(text)
    return _same(type(text), plain[:1].upper() + plain[1:], text)


def fill_slot(text: GateText, slot: str, value: GateText | None) -> GateText:
    """`slot` (a literal placeholder such as {MY_NAME}) replaced by `value` (gate text), keeping the
    text's type. With no value the slot is left out, and so is its line if nothing else is on it."""
    _need(text)
    plain = str(text)
    if slot not in plain:
        return text
    if value is not None and str(value):
        _need(value, "the slot's value")
        if type(value) is not type(text):  # another type inside: a prompt holding both kinds (R2)
            kinds = _union((text, value))
            return _with_kinds(Prompt(plain.replace(slot, str(value)), _KEY), kinds)
        filled = _same(type(text), plain.replace(slot, str(value)), text)
        if type(text) in (Prompt, SystemPrompt):  # both prompts: the result holds both sets of kinds (R9)
            _with_kinds(filled, _union((text, value)))
        return filled
    lines = []
    for line in plain.split("\n"):
        if slot in line:
            line = re.sub(r"[ \t]+", " ", line.replace(slot, "")).strip()
            if not line:
                continue
        lines.append(line)
    return _same(type(text), "\n".join(lines).rstrip(), text)


def read_json(text: GateText) -> object:
    """The JSON object inside a reply (from its first "{" to its last "}"), with every string in it
    keeping the reply's type (a plan's pieces stay model text); None when there is none. Parsing is
    the gate's, so text taken out of an answer is still that answer's."""
    _need(text)
    plain = str(text)
    start, end = plain.find("{"), plain.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(plain[start:end + 1])
    except ValueError:
        return None
    kind = type(text)

    def keep(value: object) -> object:
        if isinstance(value, str):
            return _same(kind, value, text)
        if isinstance(value, list):
            return [keep(v) for v in value]
        if isinstance(value, dict):
            return {k: keep(v) for k, v in value.items()}
        return value

    return keep(data)


def cut(text: GateText, start: int | None = None, end: int | None = None) -> GateText:
    _need(text)
    return _same(type(text), str(text)[start:end], text)


def head_tail(text: GateText, limit: int, gap: str = " … ") -> GateText:
    """The text, or its first and last `limit // 2` characters with " … " between (box text)."""
    _need(text)
    plain = str(text)
    if len(plain) <= limit:
        return text
    half = limit // 2
    return _same(type(text), plain[:half] + gap + plain[-half:], text)


def quote(text: GateText) -> GateText:
    """JSON quoting for prompts (`json.dumps(..., ensure_ascii=False)`), same type."""
    _need(text)
    return _same(type(text), json.dumps(str(text), ensure_ascii=False), text)


def join(sep: str, parts: list[GateText] | tuple[GateText, ...]) -> GateText:
    """Parts of one type joined by `sep` (a short literal separator)."""
    parts = list(parts)
    if not parts:
        return FixedText("", _KEY)
    kind = type(_need(parts[0]))
    for part in parts:
        if type(_need(part)) is not kind:
            raise Refused("join takes parts of one type")
    if not isinstance(sep, str) or len(sep) > 8 or any(ch.isalnum() for ch in sep):
        raise Refused("join's separator must be a short literal without letters or digits")
    joined = _same(kind, sep.join(str(p) for p in parts), parts[0])
    return _with_kinds(joined, _union(parts)) if kind is Prompt else joined


_DRAFT_JUNK = re.compile(r"\[POINT[^\]]*\]?|\[NEED_SCREEN\]|\[REVISION\]", re.IGNORECASE)


def clean_draft(text: GateText) -> GateText:
    """The draft as it should be shown and typed: no stray tags, no surrounding blank lines."""
    _need(text)
    return _same(type(text), _DRAFT_JUNK.sub("", str(text)).strip(), text)


def speakable(text: GateText) -> GateText:
    """What Piper should read (pointing tag, links, code blocks and markdown removed), same type."""
    from ..tts.piper import speakable as for_piper

    _need(text)
    return _same(type(text), for_piper(str(text)), text)


def plain_math(text: GateText) -> GateText:
    """The answer with every $...$ equation written as readable text (no LaTeX), same type: for the voice,
    the memory and the follow-up context."""
    from ..llm.math_tex import to_plain

    _need(text)
    return _same(type(text), to_plain(str(text)), text)


def one_line(text: GateText) -> GateText:
    """Line breaks turned into spaces, same type."""
    _need(text)
    return _same(type(text), str(text).replace("\n", " "), text)


def reword(original: ModelText, rewording: ModelText) -> ModelText:
    """A spoken-summary rewording of an answer: itself a reply to a gated request (a new ModelText)."""
    if type(original) is not ModelText or type(rewording) is not ModelText or not (_ours(original) and _ours(rewording)):
        raise Refused("reword takes model text")
    return rewording


def prompt(*parts: GateText) -> Prompt:
    """A prompt put together from gate-typed parts, in order."""
    for part in parts:
        _need(part, "a prompt part")
    return _with_kinds(Prompt("".join(str(p) for p in parts), _KEY), _union(parts))


_FORMATTER = string.Formatter()


def fill(template: str, **values: Any) -> Prompt:
    """`template` (a string literal: scanned) with `{name}` places filled by gate text or numbers."""
    for _, name, spec, conversion in _FORMATTER.parse(template):
        if name is None:
            continue
        if spec or conversion or name not in values:
            raise Refused("fill takes plain {name} places with a value for each")
    out = {}
    for name, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) and not _gate_text(value):
            raise Refused(f"fill value {name!r} is not gate text or a number")
        out[name] = str(value)
    texts = [v for v in values.values() if _gate_text(v)]
    kinds = _union(texts)
    return _with_kinds(Prompt(template.format(**out), _KEY),
                       None if kinds is None else kinds | {FixedText.kind})  # the template is Clicky's own


def system_prompt(*parts: GateText) -> SystemPrompt:
    """The system prompt from Clicky's own text, the memory summary (model text) and prompts."""
    for part in parts:
        if type(part) not in SYSTEM_PARTS or not _ours(part):
            raise Refused("a system prompt part must be fixed text, model text or a prompt")
        kinds = _kinds_of(part)
        if kinds is None or not kinds <= SYSTEM_KINDS:
            raise Refused("a system prompt may hold only Zov's own text and Gemini's own answers")
    return _with_kinds(SystemPrompt("".join(str(p) for p in parts), _KEY), _union(parts))


def plain_system_prompt(text: str) -> SystemPrompt:
    """A system prompt that is one of Clicky's own constants (scanned like `fixed`)."""
    return _with_kinds(SystemPrompt(text or "", _KEY), frozenset({FixedText.kind}))


# ---------------------------------------------------------------------------------------------------
# Model replies (ModelText) — made only by the door from a sealed request's reply (S49)

_serials = itertools.count(1)
_passed: set[int] = set()  # serials of requests that passed the gate this session


def _new_serial() -> int:
    serial = next(_serials)
    _passed.add(serial)
    return serial


def model_reply(text: str, serial: int) -> ModelText:
    """For the door only: the reply to the request with this serial (it must have passed)."""
    if serial not in _passed:
        raise Refused("a reply to a request that didn't pass the gate")
    return ModelText(text or "", _KEY, serial)


def from_this_session(text: object) -> bool:
    return type(text) is ModelText and _ours(text) and text._origin in _passed


def forget_session() -> None:
    """Clicky is exiting (or a test resets): no earlier reply counts any more."""
    _passed.clear()


# ---------------------------------------------------------------------------------------------------
# Images


# What the gate knows about each ClearedPixels it made: (the exact pixel bytes it was made with, sendable).
# Held here, not on the object, so no attribute anyone can set decides whether a look may leave, and a
# swapped pixel buffer no longer matches (plan §15 R2, F2). The pixels are immutable bytes, so they can't
# be edited in place: every use gets its own image copy.
_pixel_facts: weakref.WeakKeyDictionary[Any, tuple[bytes, bool]] = weakref.WeakKeyDictionary()


class ClearedPixels:
    """Masked full-size pixels (local only; never sent as they are). `sendable` is True only when the
    look's OCR check passed (N2); `origin` is the image's top-left on the desktop. Frozen: nothing can
    be set on it; its pixels are immutable bytes the gate checks before every use."""

    __slots__ = ("__weakref__", "_data", "_size", "_spots", "origin")

    def __init__(self, image, origin: tuple[int, int], sendable: bool, key: object = None, spots: tuple = ()) -> None:
        if key is not _KEY:
            raise TypeError("only the privacy gate makes cleared pixels")
        rgb = image if image.mode == "RGB" else image.convert("RGB")
        data = rgb.tobytes()
        object.__setattr__(self, "_data", data)
        object.__setattr__(self, "_spots", tuple(spots))  # unsure spots the user may approve (privacy/unsure.py)
        object.__setattr__(self, "_size", (int(rgb.size[0]), int(rgb.size[1])))
        object.__setattr__(self, "origin", (int(origin[0]), int(origin[1])))
        _pixel_facts[self] = (data, bool(sendable))

    @property
    def _image(self):
        """A fresh RGB image of the pixels (a copy: editing it changes nothing here)."""
        from PIL import Image

        return Image.frombytes("RGB", self._size, self._data)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("cleared pixels can't be changed")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("cleared pixels can't be changed")

    @property
    def sendable(self) -> bool:
        facts = _pixel_facts.get(self)
        return bool(facts is not None and facts[1])

    @property
    def size(self) -> tuple[int, int]:
        return self._size

    def local_copy(self):
        """A copy of the masked pixels for local use only (tests, the by-hand check). Never sent:
        a PIL image or bytes made from it is not a ClearedImage."""
        return self._image


class ClearedImage(bytes):
    """An encoded masked image that may be sent (JPEG)."""

    def __new__(cls, data: bytes, width: int, height: int, key: object = None) -> Self:
        if key is not _KEY:
            raise TypeError("only the privacy gate makes cleared images")
        obj = super().__new__(cls, data)
        obj.width, obj.height = width, height
        _encoded.add(_image_digest(obj))
        return obj

    def __reduce__(self):
        return (bytes, (bytes(self),))


def from_mask(image, origin: tuple[int, int], sendable: bool, spots: tuple = ()) -> ClearedPixels:
    """For `privacy/` only (scanned): the mask's output. `spots`: what it blacked only for being unsure."""
    return ClearedPixels(image, origin, sendable, _KEY, spots)


def _pixels(value: object) -> ClearedPixels:
    """The cleared pixels, checked: made by the gate and unchanged since (fingerprint)."""
    if type(value) is not ClearedPixels:
        raise Refused("not cleared pixels")
    facts = _pixel_facts.get(value)
    if facts is None or value._data is not facts[0] or len(value._data) != value._size[0] * value._size[1] * 3:
        raise Refused("the cleared pixels were changed after the mask made them")
    return value  # type: ignore[return-value]


def offers(pixels: ClearedPixels, areas) -> list[tuple[int, str, Any, tuple[int, int, int, int]]]:
    """The unsure spots inside `areas` ((x, y, width, height) on the desktop: what is about to be sent), as
    (number, why, preview, box on the desktop). The preview is for the screen only: it shows exactly what
    approving would uncover, on the blacked picture."""
    from . import unsure

    px = _pixels(pixels)
    if not px.sendable or not px._spots:
        return []
    ox, oy = px.origin
    blacked = px._image
    out = []
    for number, spot in enumerate(px._spots):
        left, top, right, bottom = spot.box
        for x, y, w, h in areas:
            clip = (max(left, x - ox), max(top, y - oy), min(right, x - ox + w), min(bottom, y - oy + h))
            if clip[2] > clip[0] and clip[3] > clip[1]:
                preview = blacked.crop(clip)
                unsure.paste(preview, spot.parts, clip[:2])
                out.append((number, spot.why, preview, (clip[0] + ox, clip[1] + oy, clip[2] - clip[0],
                                                        clip[3] - clip[1])))
                break
    return out


def uncover(pixels: ClearedPixels, approved) -> ClearedPixels:
    """The same look with the approved spots (numbers from `offers`) uncovered and nothing else changed.
    Only what the look itself recorded can be uncovered; the result has nothing left to offer."""
    from . import unsure

    px = _pixels(pixels)
    chosen = set(approved)
    parts = [p for n, spot in enumerate(px._spots) if n in chosen for p in spot.parts]
    kept = [p for n, spot in enumerate(px._spots) if n not in chosen for p in spot.parts]
    image = px._image
    unsure.paste(image, parts, keep=kept)
    return ClearedPixels(image, px.origin, px.sendable, _KEY)


def crop(pixels: ClearedPixels, box: tuple[int, int, int, int]) -> ClearedPixels:
    """The part (x, y, width, height in desktop pixels) of a cleared look; outside it is black."""
    from PIL import Image

    px = _pixels(pixels)
    x, y, w, h = (int(v) for v in box)
    w, h = max(1, w), max(1, h)
    ox, oy = px.origin
    out = Image.new("RGB", (w, h), (0, 0, 0))
    out.paste(px._image.crop((x - ox, y - oy, x - ox + w, y - oy + h)), (0, 0))
    return ClearedPixels(out, (x, y), px.sendable, _KEY)


def resize(pixels: ClearedPixels, long_side: int) -> ClearedPixels:
    """Shrunk so the long side fits `long_side` (never grown)."""
    from PIL import Image

    px = _pixels(pixels)
    image = px._image
    if max(image.size) > long_side:
        scale = long_side / max(image.size)
        image = image.resize((max(1, int(image.size[0] * scale)), max(1, int(image.size[1] * scale))),
                             Image.Resampling.LANCZOS)
    return ClearedPixels(image, px.origin, px.sendable, _KEY)


RING, BADGES = "ring", "badges"
RING_RADIUS = 9


def mark(pixels: ClearedPixels, kind: str, **how: Any) -> ClearedPixels:
    """Clicky's own fixed marks drawn on a copy: `ring` (x, y in image pixels: the close-up ring) or
    `badges` (marks, origin: Act's numbered badges and outlines from hands/marks.py). Never copies in
    other pixels."""
    from PIL import ImageDraw

    px = _pixels(pixels)
    image = px._image
    if kind == RING:
        x, y, r = float(how["x"]), float(how["y"]), RING_RADIUS
        ImageDraw.Draw(image).ellipse((x - r, y - r, x + r, y + r), outline=(255, 0, 0), width=3)
    elif kind == BADGES:
        from ..hands import marks as hand_marks

        image = hand_marks.draw_marks(image, how["marks"], how.get("origin", px.origin))
    else:
        raise Refused(f"unknown mark {kind!r}")
    return ClearedPixels(image, px.origin, px.sendable, _KEY)


def encode(pixels: ClearedPixels, quality: int = 75, long_side: int | None = None) -> ClearedImage | None:
    """The JPEG that may be sent, or None when this look may not leave the machine (OCR didn't pass:
    N2). Shrinks first when `long_side` is given."""
    import io

    px = _pixels(pixels)
    if not px.sendable:
        return None
    if long_side is not None:
        px = resize(px, long_side)
    image = px._image
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=int(quality))
    return ClearedImage(buffer.getvalue(), image.size[0], image.size[1], _KEY)


PADDED_QUALITY = 90  # a second JPEG save of the same picture: little extra loss


def pad_square(image: ClearedImage, sizes: frozenset[tuple[int, int]]) -> tuple[ClearedImage, float] | None:
    """For the Groq client only (scanned): a wide cleared image with black added below it to a square, the
    picture staying top left, and the factor that maps a 0-1000 y on the square back onto the original.

    Takes only an image this module encoded (exact type and digest). Its size is read from the JPEG itself,
    never from `width` / `height`; None when that size isn't in `sizes` or isn't wider than tall. It only
    adds black, so what the mask hid stays hidden."""
    import io

    from PIL import Image

    if type(image) is not ClearedImage or _image_digest(image) not in _encoded:
        raise Refused("an image isn't a cleared image")
    source = Image.open(io.BytesIO(bytes(image)))
    width, height = source.size
    if (width, height) not in sizes or width <= height:
        return None
    square = Image.new("RGB", (width, width), (0, 0, 0))
    square.paste(source.convert("RGB"), (0, 0))
    buffer = io.BytesIO()
    square.save(buffer, format="JPEG", quality=PADDED_QUALITY)
    return ClearedImage(buffer.getvalue(), width, width, _KEY), width / height


# ---------------------------------------------------------------------------------------------------
# The door's check and seal


def _check_text(value: object, allowed: tuple[type, ...], what: str) -> GateText:
    if type(value) not in allowed:
        raise Refused(f"{what} is {'plain text' if isinstance(value, str) else type(value).__name__}, "
                      "not one of the gate's types")
    if not _ours(value):
        raise Refused(f"{what} wasn't made by the gate (made around it or retyped)")
    if type(value) is ModelText and not from_this_session(value):
        raise Refused(f"{what} is model text that didn't come from a gated request")
    return value  # type: ignore[return-value]


def _again(value: GateText) -> GateText:
    """The last-line D7 pass at the door (same type; model text included)."""
    return _same(type(value), strong_hide(str(value)), value)


def check_request(request: Any, system: object) -> tuple[Any, SystemPrompt]:
    """For the door: (a copy of the request with every text part passed again through D7, the system
    prompt). Raises Refused on any part that isn't one of the gate's types."""
    from ..llm.gemini import ConversationTurn, GeminiRequest, LabeledImage

    if type(request) is not GeminiRequest:
        raise Refused("not a model request")
    if type(system) is not SystemPrompt or not _ours(system):
        raise Refused("the system prompt is plain text, not one of the gate's types")
    if not (_kinds_of(system) is not None and _kinds_of(system) <= SYSTEM_KINDS):
        raise Refused("the system prompt holds parts other than Zov's own text and Gemini's answers")
    user_prompt = _again(_check_text(request.user_prompt, TEXT_TYPES, "the prompt"))
    images = []
    for image in request.images:
        if type(image) is not LabeledImage:
            raise Refused("an image part isn't a labelled image")
        if type(image.data) is not ClearedImage or _image_digest(image.data) not in _encoded:
            raise Refused("an image isn't a cleared image")
        images.append(LabeledImage(image.data, _again(_check_text(image.label, TEXT_TYPES, "an image label"))))
    history = []
    for turn in request.history:
        if type(turn) is not ConversationTurn:
            raise Refused("a history turn isn't a conversation turn")
        answer = _check_text(turn.assistant_text, HISTORY_ANSWER_TYPES, "a history answer")
        if type(answer) is Prompt and not (_kinds_of(answer) is not None and _kinds_of(answer) <= HISTORY_ANSWER_KINDS):
            raise Refused("a history answer holds parts that aren't Gemini's answers, labels or the user's words")
        history.append(ConversationTurn(
            _again(_check_text(turn.user_text, HISTORY_USER_TYPES, "a history question")), _again(answer)))
    search_context = request.search_context
    if search_context is not None:
        search_context = _again(_check_text(search_context, SEARCH_CONTEXT_TYPES, "the search context"))
    if request.image_detail not in (None, "low", "medium", "high"):
        raise Refused("unknown image detail")
    copy = dataclasses.replace(request, user_prompt=user_prompt, images=images, history=history,
                               search_context=search_context)
    return copy, _again(system)  # type: ignore[return-value]


def check_query(query: object) -> GateText:
    """For the door: a web search query (the user's words or a model-written query), D7-passed."""
    return _again(_check_text(query, QUERY_TYPES, "the search query"))


_sealed: weakref.WeakValueDictionary[int, Any] = weakref.WeakValueDictionary()


@dataclasses.dataclass(frozen=True)
class Seal:
    serial: int
    system: SystemPrompt | None
    digest: bytes = b""


def _digest(request: Any, system: object) -> bytes:
    """A hash of every part as it is now: text and type of the prompt, labels, history, search context,
    image detail and system prompt, and every image's bytes (plan §15 R2, F3)."""
    h = hashlib.blake2b(digest_size=20)

    def add(value: object) -> None:
        if value is None:
            h.update(b"N;")
            return
        data = bytes(value) if isinstance(value, (bytes, bytearray)) else str(value).encode("utf-8", "surrogatepass")
        h.update(f"{type(value).__name__}:{len(data)}:".encode())
        h.update(data)

    from ..llm.gemini import GeminiRequest

    if type(request) is GeminiRequest:
        add(request.user_prompt)
        h.update(f"images:{len(request.images)};".encode())
        for image in request.images:
            add(type(image).__name__)
            add(image.data)
            add(image.label)
        h.update(f"history:{len(request.history)};".encode())
        for turn in request.history:
            add(type(turn).__name__)
            add(turn.user_text)
            add(turn.assistant_text)
        add(request.search_context)
        add(request.image_detail)
    else:  # a search query
        add(request)
    add(system)
    return h.digest()


def seal(request: Any, system: SystemPrompt | None = None) -> int:
    """For the door only (scanned): mark this exact checked request (and its system prompt) sealed, with
    a digest of every part. Returns the serial its reply's ModelText will carry."""
    serial = _new_serial()
    object.__setattr__(request, "_gate_seal", Seal(serial, system, _digest(request, system)))
    _sealed[id(request)] = request
    return serial


def is_sealed(request: object, system: object = None) -> bool:
    """For provider clients: this exact object was sealed by the door (with this system prompt) and no
    part of it has changed since (the digest is recomputed)."""
    if _sealed.get(id(request)) is not request:
        return False
    stamp = getattr(request, "_gate_seal", None)
    if not isinstance(stamp, Seal) or (system is not None and stamp.system is not system):
        return False
    return _digest(request, stamp.system) == stamp.digest


def serial_of(request: object) -> int | None:
    stamp = getattr(request, "_gate_seal", None) if is_sealed(request) else None
    return stamp.serial if stamp is not None else None
