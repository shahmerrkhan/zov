"""One-picture step 1: `ocr.check_picture`. A strong finding blacks only its own block; only failed OCR or the
look's time limit with nothing read sends nothing (a deadline in the middle blacks only the cells not read yet and sends the rest). Made-up images and a fake `read` (no tesseract run, no screen, no network).
Text is drawn as flat grey rectangles; each grey value stands for one line of fake text, so the cut into
cells and the boxes are the real ones. The sealed suites (offline_privacy_ocr, offline_bands) are run
unchanged as the regression check; their fixtures are not edited. Each test image is built here."""
import inspect, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.privacy import ocr as O

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# grey value -> (fake text, block number, line number)
TEXT = {
    40: ("Enter value", 1, 1), 41: ("••••••••", 13, 1),
    42: ("Weather today", 2, 1), 43: ("Plain notes here", 3, 1), 44: ("Some other window", 4, 1),
    50: ("Bank account statement", 5, 1), 51: ("ref 48213907", 6, 1),
    52: ("Password", 7, 1), 53: ("Next page", 8, 1),
    60: ("www.irs.gov/refund", 9, 1),
}
CALLS = []
BEHAVE = {"crash_on": None, "error": None, "slow_on": None, "late_on": None, "late": False}

def fake_read(sheet, lang, psm, deadline):
    grey = sheet.convert("L")
    codes = [c for c in TEXT if grey.point(lambda v, c=c: 255 if v == c else 0).getbbox()]
    CALLS.append(tuple(codes))
    if BEHAVE["error"] is not None:
        raise BEHAVE["error"]
    if BEHAVE["late"]:
        raise O.OutOfTime("the deadline already passed")
    for code in codes:
        if code == BEHAVE["late_on"]:
            BEHAVE["late"] = True  # the deadline hits in this run; every run after it is out of time too
            raise O.OutOfTime("the look's time is over")
        if code == BEHAVE["crash_on"]:
            raise RuntimeError("boom with secret words")
        if code == BEHAVE["slow_on"]:
            raise O.OcrError("a run hit its time limit")
    words = []
    for code in codes:
        x0, y0, x1, y1 = grey.point(lambda v, c=code: 255 if v == c else 0).getbbox()
        text, block, line = TEXT[code]
        words.append(O.Word(text, (x0, y0, x1 - x0, y1 - y0), 95.0, (block, 1, line)))
    return words
O.read = fake_read

def reset():
    O.clear_cache()
    CALLS.clear()
    BEHAVE.update(crash_on=None, error=None, slow_on=None, late_on=None, late=False)
    O.CHUNK_PX = 1200

def canvas(w=400, h=600):
    return Image.new("RGB", (w, h), "white")

def put(img, code, x, y, w=120, h=14):
    d = ImageDraw.Draw(img)  # thin strokes like text (a solid block would turn the cell "dark" and invert it)
    d.rectangle((x, y, x + w - 1, y), fill=(code, code, code))
    d.rectangle((x, y + h - 1, x + w - 1, y + h - 1), fill=(code, code, code))
    d.rectangle((x, y, x, y + h - 1), fill=(code, code, code))
    d.rectangle((x + w - 1, y, x + w - 1, y + h - 1), fill=(code, code, code))
    return (x, y, w, h)

def black(img, box):
    """Every stroke of the box is gone: the box's edge pixels are black."""
    x, y, w, h = box
    return all(img.getpixel(p) == (0, 0, 0) for p in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)))

def intact(out, src, box):
    b = (box[0], box[1], box[0] + box[2], box[1] + box[3])
    return out.crop(b).tobytes() == src.crop(b).tobytes()

def all_black(img):
    return img.getextrema() == ((0, 0), (0, 0), (0, 0))

class Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []
    def emit(self, record):
        self.lines.append(record.getMessage())
CATCH = Catch()
logging.getLogger("clicky").addHandler(CATCH)
logging.getLogger("clicky").setLevel(logging.DEBUG)

def soon(s=30.0):
    return time.monotonic() + s

# ---- 1. password dots (text) next to a label
reset()
img = canvas()
label = put(img, 40, 20, 100)
dots = put(img, 41, 20, 116)
far1 = put(img, 42, 20, 300)
far2 = put(img, 43, 220, 450)
below = put(img, 44, 20, 150)      # same cell, more than a line height under the dots: stays
src = img.copy()
res = O.check_picture(img, (), soon())
check("dots: ok and a picture", res.ok and isinstance(res, O.Picture))
check("dots: a line in the same cell, past the margin, stays", intact(res.image, src, below))
check("dots: the dot row is blacked", black(res.image, dots))
check("dots: the label line next to it is blacked", black(res.image, label))
check("dots: text elsewhere stays, pixel for pixel", intact(res.image, src, far1) and intact(res.image, src, far2))
check("dots: the picture is not blacked whole", not all_black(res.image) and res.spots >= 1)
check("dots: the reason is words", "password dots" in res.reasons, res.reasons)
reg = O.check_region(src, soon(), picture=True)
check("dots: the finding has a box and none is missing", reg.strong == "password dots" and reg.strong_boxes
      and reg.unboxed == 0)
check("dots: the input image was not changed", img.tobytes() == src.tobytes())

# ---- 2. margin: one line height, cut to the cell
reset()
img = canvas()
a = put(img, 40, 20, 100)
b = put(img, 41, 20, 116)
n = put(img, 42, 20, 200)
res = O.check_picture(img, (), soon())
cells = O._cells(img)
cx, cy, cw, ch = O._cover(a, cells, img.size)
mine = next(c for c in cells if c[0] <= a[0] < c[2] and c[1] <= a[1] < c[3])
check("margin: a box is cut to its own cell, never into the next", cy >= mine[1] and cy + ch <= mine[3]
      and cx >= mine[0] and cx + cw <= mine[2], f"{(cx, cy, cw, ch)} in {mine}")
check("margin: one line height each side (when the cell has room)",
      O._cover((100, 100, 50, 14), [(0, 0, 400, 400)], (400, 400)) == (86, 86, 78, 42))
check("margin: a box is clamped to the picture",
      O._cover((0, 0, 50, 14), [(0, 0, 400, 400)], (400, 400))[:2] == (0, 0))
check("margin: the next cell's text stays", intact(res.image, img, n))

# ---- 3. a hard phrase next to a long number
reset()
img = canvas()
phrase = put(img, 50, 20, 100, 160)
number = put(img, 51, 20, 118, 100)
far = put(img, 42, 20, 320)
other = put(img, 44, 220, 450)
src = img.copy()
res = O.check_picture(img, (), soon())
check("phrase+number: ok", res.ok, res.reasons)
check("phrase+number: the phrase row is blacked", black(res.image, phrase))
check("phrase+number: the number row (its own block) is blacked", black(res.image, number))
check("phrase+number: other text stays", intact(res.image, src, far) and intact(res.image, src, other))
check("phrase+number: the reason is words", any("phrase next to a number" in r for r in res.reasons), res.reasons)
reg = O.check_region(src, soon(), picture=True)
check("phrase+number: a box for the strong finding", reg.strong_boxes and reg.unboxed == 0)

reset()
img = canvas()
TEXT[54] = ("account 4821", 6, 1)
TEXT[55] = ("3907 5521", 6, 2)
p = put(img, 50, 20, 100, 160)
r1 = put(img, 54, 20, 118, 100)
r2 = put(img, 55, 20, 134, 100)
f = put(img, 42, 20, 330)
src = img.copy()
res = O.check_picture(img, (), soon())
check("split number: both rows and the phrase are blacked",
      res.ok and black(res.image, r1) and black(res.image, r2) and black(res.image, p))
check("split number: text elsewhere stays", intact(res.image, src, f))
del TEXT[54], TEXT[55]

# ---- 4. the page's address (toolbar strip)
reset()
img = canvas(400, 300)
strip = put(img, 60, 20, 40, 160)
page = put(img, 42, 20, 200)
src = img.copy()
res = O.check_picture(img, (), soon(), strips=((0, 0, 400, 300),))
check("address: ok", res.ok, res.reasons)
check("address: the strip's line is blacked", black(res.image, strip))
check("address: page text stays", intact(res.image, src, page))
check("address: the picture is not blacked whole", not all_black(res.image))
check("address: the reason is words", any("address" in r for r in res.reasons), res.reasons)
reg = O.check_region(src, soon(), browser=True)
check("address: region gives a box for it", reg.strong and reg.strong_boxes and reg.unboxed == 0)
reset()
img = canvas(500, 400)
strip = put(img, 60, 120, 140, 160)
page = put(img, 42, 120, 330)
res = O.check_picture(img, (), soon(), strips=((100, 100, 300, 250),))
check("address: a window at an offset is found and its line blacked", res.ok and black(res.image, strip))

# ---- 5. dots from the pixels (label + drawn dots)
reset()
img = canvas()
label = put(img, 52, 20, 100)
d = ImageDraw.Draw(img)
for k in range(8):
    d.ellipse((24 + 18 * k, 150, 24 + 18 * k + 9, 159), fill=(0, 0, 0))
dotbox = (24, 150, 18 * 7 + 10, 10)
button = put(img, 53, 20, 260, 60)
far = put(img, 42, 20, 400)
src = img.copy()
res = O.check_picture(img, (), soon())
check("pixel dots: ok", res.ok, res.reasons)
check("pixel dots: the dots and the label are blacked", black(res.image, dotbox) and black(res.image, label))
check("pixel dots: a button further down and other text stay", intact(res.image, src, button)
      and intact(res.image, src, far))

# ---- 6. caller's extra boxes
reset()
img = canvas()
t = put(img, 42, 20, 100)
res = O.check_picture(img, ((200, 300, 50, 50),), soon())
check("extra boxes: blacked, the rest stays", res.ok and black(res.image, (200, 300, 50, 50))
      and not black(res.image, t))

# ---- 7. a crashing cell
reset()
O.CHUNK_PX = 1
img = canvas()
bad = put(img, 42, 20, 100)
ok1 = put(img, 43, 20, 250)
ok2 = put(img, 44, 20, 400)
src = img.copy()
BEHAVE["crash_on"] = 42
CATCH.lines.clear()
res = O.check_picture(img, (), soon())
check("crash: still ok, that cell only is blacked", res.ok and black(res.image, bad))
check("crash: the other cells stay", intact(res.image, src, ok1) and intact(res.image, src, ok2))
check("crash: the reason is cell_error", "cell_error" in res.reasons, res.reasons)
check("crash: no retry (the crashing cell was read once)", sum(1 for c in CALLS if 42 in c) == 1, CALLS)
check("crash: the log says the error type, not its message",
      any("RuntimeError" in m for m in CATCH.lines) and not any("secret" in m for m in CATCH.lines))
reset()
O.CHUNK_PX = 1
BEHAVE["slow_on"] = 42
res = O.check_picture(img, (), soon())
check("backstop: a run over its own limit blacks its cell only",
      res.ok and black(res.image, bad) and intact(res.image, src, ok1))
reset()
BEHAVE["error"] = RuntimeError("everything is broken")
res = O.check_picture(img, (), soon())
check("all cells crash: not ok, all black", not res.ok and all_black(res.image) and res.reasons)

# ---- 8. failed OCR and the time limit send nothing
reset()
BEHAVE["error"] = O.OcrError("tesseract can't run")
res = O.check_picture(img, (), soon())
check("failed OCR: not ok and the picture is all black", not res.ok and all_black(res.image))
reset()
BEHAVE["error"] = O.OutOfTime("the look's time is over")
res = O.check_picture(img, (), soon())
check("time limit before any cell was read: not ok and all black",
      not res.ok and all_black(res.image) and "not read in time" in res.reasons)
# the deadline hits in the middle: the cells read stay, the stuck cell and those after it are black, the rest is sent
reset()
O.CHUNK_PX = 1
img = canvas()
first = put(img, 43, 20, 100)
stuck = put(img, 42, 20, 250)
after = put(img, 44, 20, 400)
src = img.copy()
BEHAVE["late_on"] = 42
res = O.check_picture(img, (), soon())
check("deadline in the middle: still ok and a picture", res.ok and not all_black(res.image))
check("deadline in the middle: the stuck cell and the cell after it are black",
      black(res.image, stuck) and black(res.image, after))
check("deadline in the middle: the cell already read stays", intact(res.image, src, first))
check("deadline in the middle: the reason says a band wasn't read", "band not read" in res.reasons, res.reasons)
# a strong finding in a cell that was read, and a stuck cell: both are blacked, the read neighbour stays
reset()
O.CHUNK_PX = 1
img = canvas()
safe = put(img, 43, 220, 40)
lab = put(img, 40, 20, 100)
dots = put(img, 41, 20, 116)
stuck = put(img, 42, 20, 400)
src = img.copy()
BEHAVE["late_on"] = 42
res = O.check_picture(img, (), soon())
check("deadline + strong finding: ok, the dots and the stuck cell are black, a read neighbour stays",
      res.ok and black(res.image, dots) and black(res.image, stuck) and intact(res.image, src, safe))
# nothing usable stays not ok even when only cells were stuck (one cell, out of time at once)
reset()
img = canvas()
put(img, 42, 20, 100)
BEHAVE["late_on"] = 42
res = O.check_picture(img, (), soon())
check("deadline with every cell stuck: not ok and all black", not res.ok and all_black(res.image))
reset()
saved = O.read
def cancelled(*a, **k):
    raise O.OcrError("cancelled")
O.read = cancelled
res = O.check_picture(img, (), soon())
O.read = saved
check("cancelled: not ok and all black", not res.ok and all_black(res.image))

# ---- 9. a strong finding with no box = failed OCR
reset()
saved_region = O.check_region
O.check_region = lambda *a, **k: O.Region((), "password dots", (), 1, 0, 0, 1, (), 1)
res = O.check_picture(canvas(), (), soon())
O.check_region = saved_region
check("no usable box: not ok, all black",
      not res.ok and all_black(res.image) and "strong finding without a box" in res.reasons)
reset()
saved_hit = O._address_hit
O._address_hit = lambda *a, **k: ("the page's address (government)", None)
res = O.check_picture(canvas(400, 300), (), soon(), strips=((0, 0, 400, 300),))
O._address_hit = saved_hit
check("address without a box: not ok, all black", not res.ok and all_black(res.image))
reset()
def buggy(*a, **k):
    raise KeyError("a bug")
O.check_region = buggy
res = O.check_picture(canvas(), (), soon())
O.check_region = saved_region
check("a bug in the rules: not ok, all black", not res.ok and all_black(res.image))

# ---- 10. no verdicts, no window list
sig = inspect.signature(O.check_picture)
check("no look, no verdicts, no all_black in the signature",
      not any(k in sig.parameters for k in ("look", "verdicts", "all_black")), list(sig.parameters))
src_text = inspect.getsource(O.check_picture)
check("check_picture never reads look.verdicts or all_black", "verdicts" not in src_text and "all_black" not in src_text)

# ---- 11. cache: a second look gives the same result
reset()
img = canvas()
put(img, 40, 20, 100)
put(img, 41, 20, 116)
put(img, 42, 20, 300)
first = O.check_picture(img, (), soon())
n_first = len(CALLS)
second = O.check_picture(img, (), soon())
check("cache: the second look reads nothing again", len(CALLS) == n_first and n_first > 0, (n_first, len(CALLS)))
check("cache: the same picture and reasons", first.image.tobytes() == second.image.tobytes()
      and first.reasons == second.reasons and first.ok and second.ok)
r1 = O.check_region(img, soon(), picture=True)
O.clear_cache()
r2 = O.check_region(img, soon(), picture=True)
check("cache: a cached read gives the same strong boxes as a fresh one",
      r1.strong_boxes == r2.strong_boxes and r1.strong_boxes)

# ---- 12. every strong finding has a box
reset()
img = canvas()
put(img, 40, 20, 100); put(img, 41, 20, 116)
put(img, 50, 20, 300, 160); put(img, 51, 20, 318, 100)
reg = O.check_region(img, soon(), picture=True)
check("every strong finding has a box (none unboxed)", reg.strong and reg.unboxed == 0 and len(reg.strong_boxes) >= 3)

# ---- 12b. strong boxes: local only
reset()
img = canvas()
lab = put(img, 40, 20, 100)
dots = put(img, 41, 20, 116)
res = O.check_picture(img, (), soon())
check("strong boxes: a strong finding returns its box(es) (x, y, w, h)",
      res.ok and len(res.strong_boxes) >= 1 and all(len(b) == 4 for b in res.strong_boxes), res.strong_boxes)
check("strong boxes: they cover the dots", any(b[0] <= dots[0] and b[1] <= dots[1] and b[0] + b[2] >= dots[0] + dots[2]
      and b[1] + b[3] >= dots[1] + dots[3] for b in res.strong_boxes))
check("strong boxes: not in the repr", "strong_boxes" not in repr(res) and str(res.strong_boxes[0]) not in repr(res))
check("strong boxes: not in the reasons", not any(str(res.strong_boxes[0][0]) in r or "(" in r for r in res.reasons))
reset()
img = canvas()
put(img, 43, 20, 100)
res = O.check_picture(img, (), soon())
check("strong boxes: none without a strong finding", res.ok and res.strong_boxes == ())

# ---- 13. the logs: words only
text = "\n".join(CATCH.lines)
check("logs: no screen text in the log", not any(w in text for w in (
    "Enter value", "Weather", "48213907", "irs.gov", "Bank account", "Password", "secret")))
check("logs: the picture check logs a numbers-only line", "picture ocr:" in text)
import re
check("logs: no strong box (four numbers in a tuple) in the log", "strong_boxes" not in text
      and not re.search(r"\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)", text))

# ---- 14. the old path is untouched
check("old window check still blacks a whole window on a strong finding",
      "spots = [(0, 0, *part.size)] if why" in inspect.getsource(O._check_windows))
check("Region's new fields default to nothing", O.Region().strong_boxes == () and O.Region().unboxed == 0)

print(f"{sum(PASS)}/{len(PASS)} passed")
