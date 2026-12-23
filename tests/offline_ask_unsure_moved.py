"""A piece is remembered by its exact pixels: the real check (tesseract on this machine) on made-up screens, the
same faint line drawn at other places, in several sizes, light and dark. Skipped without tesseract."""
import os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw, ImageFont
from clicky.privacy import ocr as O
from clicky.privacy import unsure
from clicky.privacy import pii; pii.installed = lambda: False  # rules only: the model has its own suite

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

if not os.path.exists(O.TESSERACT):
    print("SKIP tesseract is not installed\n0/0 passed")
    sys.exit(0)

def spots(text, px, bg, fg, at, size=(1000, 500)):
    image = Image.new("RGB", size, (bg,) * 3)
    ImageDraw.Draw(image).text(at, text, font=ImageFont.load_default(px), fill=(fg,) * 3)
    O.clear_cache()
    found = O.check_picture(image, deadline=time.monotonic() + 60)
    return unsure.collect(image, found.asks)

TEXT = "total 17 28 39 40 51 62 units"  # a long number: hidden as unsure at any size
for px in (12, 18, 30):
    for shade, bg, fg in (("light", 245, 40), ("dark", 30, 220)):
        name = f"{px}px {shade}"
        first = spots(TEXT, px, bg, fg, (40, 60))
        check(f"{name}: listed", len(first) == 1, len(first))
        if len(first) != 1:
            continue
        for at in ((40, 200), (317, 61), (433, 391)):
            moved = spots(TEXT, px, bg, fg, at)
            check(f"{name}: the same piece at {at}", [s.key for s in moved] == [first[0].key], len(moved))
        other = spots(TEXT.replace("62", "63"), px, bg, fg, (40, 60))
        check(f"{name}: one changed digit is a new piece", all(s.key != first[0].key for s in other))
print(f"{sum(PASS)}/{len(PASS)} passed")
