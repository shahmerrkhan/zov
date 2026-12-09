"""One-picture step 2b: `ocr.check_picture` with `private_areas` and the browser-strip fallback. Inside a private
area a line with a money amount, a long number, a card, an IBAN or a labelled ID is blacked (its own box, not the
window); the same text outside stays. A browser strip whose read fails is blacked alone and the rest is sent;
a cancelled, stopped or out-of-time read, and a strong finding with no box, still send nothing. Made-up images
and a fake `read` (no tesseract run, no screen, no network): each grey value stands for one line of fake text.
Run it with EXTRA_TESTS."""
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
    42: ("Weather today", 2, 1), 43: ("Plain notes here", 3, 1),
    60: ("www.irs.gov/refund", 9, 1), 61: ("www.example.org/home", 10, 1),
    70: ("Balance 1,234.56", 20, 1), 71: ("ref 48213907", 21, 1),
    72: ("4111 1111 1111 1111", 22, 1), 73: ("GB82 WEST 1234 5698 7654 32", 23, 1),
    74: ("Passport X7K2M9QP4", 24, 1),
}
BEHAVE = {"strip_error": None, "error": None}

def fake_read(sheet, lang, psm, deadline):
    if psm == 6 and BEHAVE["strip_error"] is not None:  # the browser strip is read with page mode 6
        raise BEHAVE["strip_error"]
    if BEHAVE["error"] is not None:
        raise BEHAVE["error"]
    grey = sheet.convert("L")
    words = []
    for code, (text, block, line) in TEXT.items():
        bbox = grey.point(lambda v, c=code: 255 if v == c else 0).getbbox()
        if bbox:
            x0, y0, x1, y1 = bbox
            words.append(O.Word(text, (x0, y0, x1 - x0, y1 - y0), 95.0, (block, 1, line)))
    return words
O.read = fake_read

def reset():
    O.clear_cache()
    BEHAVE.update(strip_error=None, error=None)
    O.CHUNK_PX = 1200

def canvas(w=400, h=600):
    return Image.new("RGB", (w, h), "white")

def put(img, code, x, y, w=120, h=14):
    d = ImageDraw.Draw(img)  # thin strokes like text (a solid block would turn the cell "dark" and invert it)
    for rect in ((x, y, x + w - 1, y), (x, y + h - 1, x + w - 1, y + h - 1), (x, y, x, y + h - 1),
                 (x + w - 1, y, x + w - 1, y + h - 1)):
        d.rectangle(rect, fill=(code, code, code))
    return (x, y, w, h)

def black(img, box):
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

def same_as_without(img, box, areas):
    """The box comes out the same with the areas as without them: the new rule did nothing there."""
    O.clear_cache()
    base = O.check_picture(img, (), soon())
    O.clear_cache()
    withit = O.check_picture(img, (), soon(), private_areas=areas)
    b = (box[0], box[1], box[0] + box[2], box[1] + box[3])
    return base.ok and withit.ok and base.image.crop(b).tobytes() == withit.image.crop(b).tobytes()

AREA = (0, 0, 400, 300)  # the private area: the top half of a 400x600 picture

# ---- 1. inside a private area: each kind of personal line is blacked, plain text and the rest stay
reset()
img = canvas()
kinds = {"money": put(img, 70, 20, 20, 150), "long number": put(img, 71, 20, 60, 130),
         "card": put(img, 72, 20, 100, 160), "iban": put(img, 73, 20, 140, 200),
         "labelled id": put(img, 74, 20, 180, 160)}
plain = put(img, 43, 20, 230, 140)
below = put(img, 42, 20, 400, 120)
src = img.copy()
CATCH.lines.clear()
res = O.check_picture(img, (), soon(), private_areas=(AREA,))
check("area: ok", res.ok, res.reasons)
for name, box in kinds.items():
    check(f"area: the {name} line is blacked", black(res.image, box))
check("area: plain text inside it stays", intact(res.image, src, plain))
check("area: text below it stays", intact(res.image, src, below))
check("area: the picture is not blacked whole", not all_black(res.image))
check("area: the reason is words", any("private value" in r for r in res.reasons), res.reasons)
check("area: spots counted", res.spots >= len(kinds), res.spots)

# ---- 2. the same text outside the area, or with no area, stays
reset()
img = canvas()
outside = {n: put(img, c, 20, y, w) for n, c, y, w in (("money", 70, 350, 150), ("number", 71, 390, 130),
                                                       ("card", 72, 430, 160), ("iban", 73, 470, 200),
                                                       ("id", 74, 510, 160))}
res = O.check_picture(img, (), soon(), private_areas=(AREA,))
check("outside: ok", res.ok, res.reasons)
check("outside: the same lines outside the area come out as they do without any area",
      all(same_as_without(img, b, (AREA,)) for b in outside.values()))
check("outside: no private-value reason", not any("private value" in r for r in res.reasons), res.reasons)
reset()
img = canvas()
put(img, 70, 20, 20, 150)
put(img, 71, 20, 60, 130)
O.clear_cache()
base = O.check_picture(img, (), soon())
O.clear_cache()
none = O.check_picture(img, (), soon(), private_areas=())
O.clear_cache()
tiny = O.check_picture(img, (), soon(), private_areas=((0, 0, 0, 0), (5000, 5000, 10, 10)))
check("no areas / empty areas / empty or off-picture boxes: the same picture as before",
      base.ok and none.image.tobytes() == base.image.tobytes() == tiny.image.tobytes()
      and none.reasons == base.reasons == tiny.reasons)

# ---- 3. a line is in an area by its middle point; empty and off-picture areas are skipped
reset()
img = canvas()
mid_in = put(img, 70, 20, 290, 150, 14)   # middle y = 297, inside the area (ends at 300)
mid_out = put(img, 71, 20, 316, 130, 14)  # middle y = 323, outside
areas = (AREA, (0, 0, 0, 0), (5000, 5000, 10, 10))
res = O.check_picture(img, (), soon(), private_areas=areas)
check("middle point: a line whose middle is inside is blacked", res.ok and black(res.image, mid_in))
check("middle point: a line whose middle is outside comes out as without areas", same_as_without(img, mid_out, areas))

# ---- 4. a strip that can't be read: that strip only is blacked, the rest is sent
reset()
img = canvas(400, 300)
strip_line = put(img, 61, 20, 40, 160)
page = put(img, 43, 20, 200)
src = img.copy()
BEHAVE["strip_error"] = O.OcrError("tesseract failed on the strip")
CATCH.lines.clear()
res = O.check_picture(img, (), soon(), strips=((0, 0, 400, 300),))
strip_h = O._window_rules().strip_px
check("strip fail: still ok", res.ok, res.reasons)
check("strip fail: the top strip is black", all(res.image.getpixel((x, y)) == (0, 0, 0)
                                                  for x in (0, 200, 399) for y in (0, strip_h - 1)))
check("strip fail: the rest of the picture stays", intact(res.image, src, (0, strip_h, 400, 300 - strip_h))
      and intact(res.image, src, page))
check("strip fail: not blacked whole", not all_black(res.image))
check("strip fail: the reason is words", "browser strip not read" in res.reasons, res.reasons)
text = "\n".join(CATCH.lines)
check("strip fail: the log says so with pixel sizes", f"400x{strip_h} px" in text, text[-300:])
check("strip fail: no screen text in the log", not any(w in text for w in ("example.org", "irs.gov", "Plain notes")))
reset()
img = canvas(500, 400)
put(img, 61, 120, 140, 160)
page = put(img, 43, 120, 330)
src = img.copy()
BEHAVE["strip_error"] = O.OcrError("tesseract failed on the strip")
res = O.check_picture(img, (), soon(), strips=((100, 100, 300, 250),))
check("strip fail at an offset: that window's strip is black, the page stays",
      res.ok and all(res.image.getpixel(p) == (0, 0, 0) for p in ((100, 100), (399, 100), (100, 100 + strip_h - 1)))
      and intact(res.image, src, page))
reset()
BEHAVE["strip_error"] = O.OcrError("tesseract failed on the strip")
res = O.check_picture(img, (), soon(), strips=((100, 100, 300, 5),))
check("strip fail: a window shorter than the strip gets its own height", res.ok and res.image.getpixel((100, 104)) == (0, 0, 0)
      and intact(res.image, src, (100, 110, 300, 100)))

# ---- 5. cancelled, stopped and a bug in a strip read still send nothing (out of time blacks only the strip line)
for name, exc in (("cancelled", O.OcrError("cancelled")), ("stopped", O.OcrError("stopped"))):
    reset()
    img = canvas(400, 300)
    put(img, 61, 20, 40, 160)
    BEHAVE["strip_error"] = exc
    res = O.check_picture(img, (), soon(), strips=((0, 0, 400, 300),))
    check(f"strip {name}: not ok and all black", not res.ok and all_black(res.image), res.reasons)
reset()
img = canvas(400, 300)
put(img, 61, 20, 40, 160)
BEHAVE["strip_error"] = O.OutOfTime("the look's time is over")
res = O.check_picture(img, (), soon(), strips=((0, 0, 400, 300),))
check("strip out of time: only the strip's top line is black, the rest is sent",
      res.ok and res.image.getpixel((200, 5)) == (0, 0, 0) and not all_black(res.image), res.reasons)
reset()
img = canvas(400, 300)
put(img, 61, 20, 40, 160)
saved_hit = O._address_hit
def buggy(*a, **k):
    raise KeyError("a bug")
O._address_hit = buggy
res = O.check_picture(img, (), soon(), strips=((0, 0, 400, 300),))
O._address_hit = saved_hit
check("strip crash: not ok and all black", not res.ok and all_black(res.image))
reset()
img = canvas()
put(img, 43, 20, 100)
BEHAVE["error"] = O.OcrError("tesseract can't run")
res = O.check_picture(img, (), soon(), private_areas=(AREA,))
check("failed main read with areas: not ok and all black", not res.ok and all_black(res.image))
reset()
BEHAVE["error"] = O.OutOfTime("the look's time is over")
res = O.check_picture(img, (), soon(), private_areas=(AREA,))
check("out of time with areas: not ok and all black", not res.ok and all_black(res.image))

# ---- 6. strong findings with no box still send nothing
reset()
saved_region = O.check_region
O.check_region = lambda *a, **k: O.Region((), "password dots", (), 1, 0, 0, 1, (), 1)
res = O.check_picture(canvas(), (), soon(), private_areas=(AREA,))
O.check_region = saved_region
check("no usable box: not ok, all black", not res.ok and all_black(res.image)
      and "strong finding without a box" in res.reasons)
reset()
O._address_hit = lambda *a, **k: ("the page's address (government)", None)
res = O.check_picture(canvas(400, 300), (), soon(), strips=((0, 0, 400, 300),))
O._address_hit = saved_hit
check("address without a box: not ok, all black", not res.ok and all_black(res.image))

# ---- 7. a private strip still blacks its line (not the fallback)
reset()
img = canvas(400, 300)
strip_line = put(img, 60, 20, 40, 160)
page = put(img, 43, 20, 200)
src = img.copy()
res = O.check_picture(img, (), soon(), strips=((0, 0, 400, 300),))
check("private address: its line is blacked, the page stays", res.ok and black(res.image, strip_line)
      and intact(res.image, src, page) and "browser strip not read" not in res.reasons)

# ---- 8. logs: words and numbers only
reset()
img = canvas()
put(img, 70, 20, 20, 150); put(img, 72, 20, 100, 160)
CATCH.lines.clear()
O.check_picture(img, (), soon(), private_areas=(AREA,))
text = "\n".join(CATCH.lines)
check("logs: a numbers-only line for the private areas", "private area" in text, text[-300:])
check("logs: no screen text", not any(w in text for w in ("Balance", "1,234", "4111", "GB82", "48213907", "Passport")))

# ---- 9. signature and source stay clean; the old window flow and check_region are untouched
sig = inspect.signature(O.check_picture)
check("private_areas is a keyword input with an empty default",
      "private_areas" in sig.parameters and sig.parameters["private_areas"].default == ())
check("no look, no verdicts, no all_black in the signature",
      not any(k in sig.parameters for k in ("look", "verdicts", "all_black")), list(sig.parameters))
src_text = inspect.getsource(O.check_picture)
check("check_picture never reads look.verdicts or all_black", "verdicts" not in src_text and "all_black" not in src_text)
check("old window check still blacks a whole window on a strong finding",
      "spots = [(0, 0, *part.size)] if why" in inspect.getsource(O._check_windows))

print(f"{sum(PASS)}/{len(PASS)} passed")
