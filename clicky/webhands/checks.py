"""The safety rules for the web hands. The extension only reports what it sees; Zov decides here.

Page text is looked at and thrown away: nothing in this file logs it, stores it or passes it on.
"""

from __future__ import annotations

import itertools
import unicodedata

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
