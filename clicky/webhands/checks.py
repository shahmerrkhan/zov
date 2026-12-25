"""The safety rules for the web hands. The extension only reports what it sees; Zov decides here.

Page text is looked at and thrown away: nothing in this file logs it, stores it or passes it on.
"""

from __future__ import annotations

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
