"""What the OCR check hides in the old look (one_picture off) is solid black in the finished picture, whatever
the text and background colours, and a window on top is not painted. Made-up images; the real check_screen,
with its per-window read replaced by a fixed box (no tesseract, no screen, no network)."""
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw, ImageFont
from clicky.privacy import check as C
from clicky.privacy import ocr as O

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

SIZE = (600, 200)
HIDE = (20, 40, 400, 40)                  # in the lower window's own coordinates (it is at 0, 0)
TOP = (300, 30, 200, 100)                 # a window above it, covering part of the box
FONT = ImageFont.load_default(24)

def verdict(frame, box):
    return C.Verdict(frame, frame, C.CLEAR, box=box)

LOOK = C.Look(verdicts=(verdict(1, (0, 0, *SIZE)), verdict(2, TOP)))

def picture(bg, fg):
    image = Image.new("RGB", SIZE, (bg,) * 3)
    draw = ImageDraw.Draw(image)
    draw.text((30, 48), "pass tiger 4111 1111 1111", font=FONT, fill=(fg,) * 3)
    draw.rectangle((300, 30, 499, 129), fill=(200, 120, 40))
    draw.text((310, 48), "on top", font=FONT, fill=(20, 20, 20))
    return image

def region_for(boxes, strong=""):
    def fake(pixels, deadline, browser=False, picture=False):
        if pixels.size == SIZE:
            return O.Region(boxes, strong, ("phrase",))
        return O.Region((), "")
    return fake

def painted(image, boxes, strong=""):
    O.check_region = region_for(boxes, strong)
    O.clear_cache()
    return O.check_screen(image, LOOK).image

def only_black(image, box):
    return set(image.crop(box).getdata()) == {(0, 0, 0)}

x, y, w, h = HIDE
SHOWN = (x, y, 300, y + h)                # the part of the box no window covers
for name, bg, fg in (("grey text", 255, 120), ("light grey text", 255, 170), ("dark background", 30, 235),
                     ("mid-grey background", 110, 255)):
    image = picture(bg, fg)
    out = painted(image, (HIDE,))
    check(f"{name}: every visible pixel of the box is solid black", only_black(out, SHOWN),
          len(set(out.crop(SHOWN).getdata())))
    check(f"{name}: the window on top is untouched",
          out.crop((300, 30, 500, 130)).tobytes() == image.crop((300, 30, 500, 130)).tobytes())
    out = painted(image, (), "card number")
    check(f"{name}: a whole hidden window is solid black",
          only_black(out, (0, 0, 300, 200)) and only_black(out, (500, 0, 600, 200)))

print(f"{sum(PASS)}/{len(PASS)} passed")
