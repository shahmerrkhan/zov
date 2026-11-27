"""The phrase rule (plan-privacy §6, S46): how a list entry matches a text in the privacy check.

Both lists (the pinned Write list and acting/sensitive_words.txt) go through it:
  - an entry matches only as a WHOLE phrase: its words in a row in the text, each one a whole word
    (so "card number" doesn't match "scorecard numbers" and "top up" doesn't match "top upcoming");
  - each word matches as written or, when the entry has more than INFLECT_MAX letters (spaces left
    out) and isn't written with `=`, with ONE ending from its language's table below, optionally after
    dropping a final vowel or soft sign (пароль → пароля, hasło → hasła, passport → passports,
    Rechnung → Rechnungen). An ending is an inflection from the table, never any run of letters, so
    "my account" doesn't match "my accountant" and "private key" doesn't match "private keynote";
  - scripts written without spaces keep the old match-anywhere rule (acting/words.py).

Words come in already normalised by acting/words.py (`normalize`: lower case, accents and
punctuation removed); the tables are folded the same way when this module loads.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

INFLECT_MAX = 4  # letters: an entry this short (or written with `=`) takes no ending

# Endings by language tag, as written (folded on load). A tag the table doesn't know, or a language
# without inflection (Vietnamese, Hindi, the no-space scripts), takes no ending.
_ENDINGS = {
    "en": "s es ed d ing ies ied er ers",
    "de": "e en n s es er ern em",
    "nl": "en s e n",
    "fr": "s x e es",
    "es": "s es a as o os",
    "pt": "s es a as o os",
    "it": "i e a o",
    "ro": "ul ului ii ilor le a e i",
    "sv": "en et er ar or na n s t",
    "no": "en et er ene ne e s",
    "da": "en et er ene ne e s",
    "fi": "n a t ssa lla lle ksi ni si",
    "pl": "a u y i e ie em om ach ami ow owi ą ę",
    "cs": "a u y i e em ou ach ami um ovi ě",
    "hu": "t ot at et ok ek ja je nak nek ban ben ra re hoz hez val vel",
    "tr": "i ı u ü ler lar in ın un ün nin nın ni nı e a de da",
    "el": "σ ς ν ου ων ες ας η α ο ι οι",
    "ru": "а я у ю ы и е ом ем ой ей ов ев ам ям ами ями ах ях ую ая ое ые ого его ому ему ых их ым им",
    "uk": "а я у ю и і е ом ем ой ей ів ам ям ами ями ах ях у ю ий ого ому их им",
    "id": "nya",
    "ms": "nya",
}
# A final letter that may be dropped before the ending (Slavic, Italian, Spanish, Portuguese case and
# plural forms; English y → ies and e → ing).
_DROPS = {
    "en": "ey",
    "es": "aeiou", "pt": "aeiou", "it": "aeiou",
    "pl": "aeiouyą", "cs": "aeiouy",
    "ru": "аеиоуыэюяьй", "uk": "аеиоуюяьйі",
}


def fold(text: str) -> str:
    """One word folded like acting/words.normalize (lower case, accents removed)."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if unicodedata.category(ch) != "Mn").casefold()


def languages(tag: str) -> tuple[str, ...]:
    """The languages a line's tag covers: "no/da" → ("no", "da")."""
    return tuple(p for p in re.split(r"[/_-]", tag.lower()) if p)


@lru_cache(maxsize=64)
def table(tag: str) -> tuple[frozenset[str], str]:
    """(the endings, the letters that may be dropped first) for a language tag; both languages of a
    combined tag apply."""
    endings: set[str] = set()
    drops = ""
    for lang in languages(tag):
        endings |= {fold(e) for e in _ENDINGS.get(lang, "").split()}
        drops += fold(_DROPS.get(lang, ""))
    return frozenset(endings), drops


def may_inflect(entry_words: tuple[str, ...], exact: bool) -> bool:
    """An entry takes endings when it isn't `=` and has more than INFLECT_MAX letters."""
    return not exact and sum(ch.isalnum() for w in entry_words for ch in w) > INFLECT_MAX


def word_matches(want: str, got: str, endings: frozenset[str], drops: str) -> bool:
    """`got` (a text word) is `want` as written, or `want` with one ending (after an optional
    dropped final letter)."""
    if got == want:
        return True
    if not endings:
        return False
    if got.startswith(want) and got[len(want):] in endings:
        return True
    if len(want) > 1 and want[-1] in drops:
        stem = want[:-1]
        return got.startswith(stem) and got[len(stem):] in endings
    return False


def phrase_in(entry_words: tuple[str, ...], tag: str, inflect: bool, words: list[str]) -> bool:
    """The entry's words in a row in `words`, each a whole word (with an ending when `inflect`)."""
    n = len(entry_words)
    if n == 0 or n > len(words):
        return False
    endings, drops = table(tag) if inflect else (frozenset(), "")
    for i in range(len(words) - n + 1):
        if all(word_matches(entry_words[k], words[i + k], endings, drops) for k in range(n)):
            return True
    return False
