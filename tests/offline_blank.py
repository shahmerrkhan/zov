"""The shared "is this box empty?" test (clicky/writing/blank.py) and its copy in the
accessibility helper. Pure functions only: nothing on the desktop is touched."""
import importlib.util, os, sys, unicodedata
sys.path.insert(0, sys.argv[1])
from types import SimpleNamespace as NS
from clicky.writing import blank as B

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
def box(text="", length=None, **kw):
    return NS(text=text, length=len(text or "") if length is None else length, **kw)

# --- empty
check("no text at all is empty", B.is_empty(box("")))
check("spaces, tabs and line breaks are empty", B.is_empty(box(" \t\n\r\n  ")))
check("no-break and other Unicode spaces are empty", B.is_empty(box("  　 ")))
check("zero-width characters are empty", B.is_empty(box("​‌‍⁠")))
check("the BOM is empty", B.is_empty(box("﻿")))
check("soft hyphen and direction marks are empty", B.is_empty(box("­‎‏‪‬")))
check("lone combining marks are empty", B.is_empty(box("́̈⃝")))
check("variation selectors are empty", B.is_empty(box("️︎")))
check("blank letters (Hangul fillers, blank Braille, Mongolian separator) are empty",
      all(B.is_empty(box(ch)) for ch in B.BLANK_LETTERS) and len(B.BLANK_LETTERS) == 6)
check("line and paragraph separators are empty", B.is_empty(box("  ")))
check("a mix of all of them is empty", B.is_empty(box(" ​﻿́ㅤ\n⠀")))
check("placeholders that are all checked empty blocks: empty",
      B.is_empty(box("  \n", placeholders=2, blocks_empty=True)))

# --- content
check("a letter is content", not B.is_empty(box("a")))
check("one letter among invisible ones is content", not B.is_empty(box("​​ x ﻿")))
check("a punctuation mark is content", not B.is_empty(box(".")))
check("an emoji is content", not B.is_empty(box("\U0001f600")))
check("a private-use (icon font) character is content", not B.is_empty(box("")))
check("a base letter with a combining mark is content", not B.is_empty(box("é")))
check("the object placeholder itself is content", not B.is_empty(box("￼")))
for what in ("image", "link", "chip", "attachment"):
    b = box(" ", placeholders=1, blocks_empty=False, objects=(what,))
    check(f"an embedded {what} is content", not B.is_empty(b) and B.holds_only_objects(b))
check("placeholders the helper couldn't check are content", not B.is_empty(box("", length=1, placeholders=1)))
check("a box with only objects isn't 'only objects' when it is empty", not B.holds_only_objects(box(" ")))
check("a box with visible text isn't 'only objects'", not B.holds_only_objects(box("hi", placeholders=1)))

# --- unreadable and long
check("an unreadable box is not empty", not B.is_empty(box(None, length=0)))
check("an unreadable box isn't 'only objects' either", not B.holds_only_objects(box(None, length=0)))
check("a box over 2000 characters is not empty, even when the part read is blank",
      not B.is_empty(box(" " * 50, length=B.FULL_READ_LIMIT + 1)))
check("exactly 2000 blank characters is still empty", B.is_empty(box(" " * 2000)))
check("the limit is 2000", B.FULL_READ_LIMIT == 2000)
check("an object without the fields is not empty (no text known)", not B.is_empty(NS()))

# --- the log note: counts, codes and roles, never text
b = box("​ ", codes=(0x200B, 0xA0), objects=("image",), placeholders=1)
note = B.blank_note(b)
check("the note has the count and the codes", note.startswith("2 chars U+200B U+00A0"), note)
check("the note names the object roles", note.endswith("objects: image"), note)
check("no note for a box with visible text", B.blank_note(box("secret words", codes=(1,))) == "")
check("no note for an unreadable or zero-length box", B.blank_note(box(None, length=3)) == "" and B.blank_note(box("")) == "")
many = box(" " * 100, codes=tuple([0x20] * 100))
check("the note shows at most 32 codes", B.blank_note(many).count("U+0020") == B.CODES_LIMIT and "…" in B.blank_note(many))
check("one char is singular", B.blank_note(box(" ", codes=(0x20,))).startswith("1 char U+0020"))

# --- the helper's copy must not drift
path = os.path.join(sys.argv[1], "clicky", "writing", "atspi_helper.py")
spec = importlib.util.spec_from_file_location("atspi_helper_copy", path)
H = importlib.util.module_from_spec(spec); spec.loader.exec_module(H)
check("helper: the same invisible categories", H.INVISIBLE_CATEGORIES == B.INVISIBLE_CATEGORIES)
check("helper: the same blank letters", H.BLANK_LETTERS == B.BLANK_LETTERS)
check("helper: the same log limits", (H.CODES_LIMIT, H.ROLES_LIMIT) == (B.CODES_LIMIT, B.ROLES_LIMIT))
check("helper: the read limit matches (head + tail)", H.TEXT_HEAD + H.TEXT_TAIL == B.FULL_READ_LIMIT)
diff = [hex(cp) for cp in range(0x110000)
        if not 0xD800 <= cp <= 0xDFFF and H.invisible(chr(cp)) != B.invisible(chr(cp))]
check("helper: `invisible` agrees on every Unicode character", diff == [], diff[:5])
sample = ["", " ", "a", "​﻿", "ㅤ", "x́", ""]
check("helper: its blank test agrees with has_visible", all(H._blank(s) == (not B.has_visible(s)) for s in sample))
check("helper: placeholders are set aside in its blank test", H._blank("￼ ￼") and not H._blank("￼ a"))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
