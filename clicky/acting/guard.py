"""Fixed rules for the keys Zov may send while it types a draft: every key goes through `key_allowed`.
None of them can be loosened by a setting or by anything Gemini answers.

Only the few keys the typing code needs. Enter, Ctrl+Enter, Delete, Alt+F4, Ctrl+W, Ctrl+Q (and
anything else not listed) are never sent. Shift+Enter only as a line break between lines, in a box
accessibility confirms is multi-line.
"""

from __future__ import annotations

import unicodedata

CLOSEUP_LIMIT_S = 2.0  # the backup click's close-up look: no click when it runs out

LINE_BREAK_KEY = "shift+Return"
# Every key the typing code may send (typer.py). Anything else is refused.
ALLOWED_KEYS = frozenset({
    "ctrl+Home", "ctrl+End",  # to the start or end of a box
    "ctrl+a", "ctrl+v", "ctrl+shift+v",  # select all, paste (terminals: Ctrl+Shift+V)
    "BackSpace", "ctrl+z",  # a follow-up rewrite: remove Clicky's own selected text, undo a surprise
    LINE_BREAK_KEY,
})
# Never sent, whatever the allowlist says (a second line of defence if it's ever edited).
_BANNED_KEYSYMS = frozenset({"return", "kp_enter", "enter", "iso_enter", "linefeed", "delete", "kp_delete"})
_BANNED_COMBOS = frozenset({"alt+f4", "ctrl+w", "ctrl+q", "ctrl+shift+w", "ctrl+shift+q", "ctrl+f4"})


def key_allowed(key: str, line_break_ok: bool = False) -> bool:
    """May the typing code send this xdotool key? Shift+Enter only with `line_break_ok`."""
    if key not in ALLOWED_KEYS:
        return False
    parts = [p.strip().lower() for p in key.split("+")]
    if "+".join(parts) in _BANNED_COMBOS:
        return False
    if key == LINE_BREAK_KEY:
        return line_break_ok
    return not any(p in _BANNED_KEYSYMS for p in parts)


def text_safe_for_keys(text: str) -> bool:
    """Text xdotool may type key by key: no control characters except line breaks
    (handled separately), no Unicode line or paragraph separators. A "\\r" would be
    typed as Enter and a tab could move focus onto a Send button."""
    for ch in text:
        if ch == "\n":
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") and ch not in ("‍", "‌"):
            return False
    return True
