"""The unsure spots through a whole look, one_picture off and on: only unhidden pieces differ from the blacked
picture, a changed or private piece stays black, nothing is held for a caller that never unhides, and nothing is
logged or written. Made-up
images; fake windows and grab; the real check with its OCR lines made up."""
import asyncio, builtins, logging, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageChops, ImageDraw
from clicky.config import settings
from clicky.privacy import capture as P
from clicky.privacy import check as C
from clicky.privacy import gate
from clicky.privacy import ocr as O
from clicky.screen.monitors import MonitorInfo

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

SIZE = (800, 600)
def page(first=60, second=96):
    image = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(image)
    for y, w in ((100, first), (300, second), (500, 90), (516, 60)):
        for x in range(40, 40 + w, 12):
            draw.rectangle((x, y + 2, x + 7, y + 11), fill=(40, 40, 40))
    return image

NOISE = page()
SCREEN = [NOISE]
# two unsure spots far apart, and a card number with an unsure line touching it
LINES = [("blur gr xq", 40, 100, 40), ("Bus 4410 leaves", 40, 300, 70),
         ("4111 1111 1111 1111", 40, 500, 95), ("zz qq vv", 40, 516, 40)]
O._read_cells = lambda image, deadline, picture=False: (
    [O._Line(t, (x, y, 200, 14), c, (i, 0)) for i, (t, x, y, c) in enumerate(LINES)], [], [], [])

LOOK = C.Look(verdicts=(C.Verdict(1, 1, C.CLEAR, box=(0, 0, *SIZE)),))
P._read_x = lambda src, disp: P._Read([], None, False, None)
P._paint = lambda src, disp, before, helper, boxes, origin, size: (
    LOOK, SCREEN[0].copy(), C.FALLBACK, before, True, None)
P._same_screen = lambda a, b: True

class Disp:
    def close(self): pass

SOURCES = P.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, *SIZE)], open_display=Disp,
                    grab=lambda x, y, w, h: SCREEN[0].copy(), active=lambda: None)

def look(remembered=None):
    async def go():
        token = P.REMEMBERED.set(remembered)
        try:
            return await P.look(SOURCES)
        finally:
            P.REMEMBERED.reset(token)
    O.clear_cache()
    return asyncio.run(go())

AREA = [(0, 0, *SIZE)]
records = []
class Keep(logging.Handler):
    def emit(self, record): records.append(record.getMessage())
logging.getLogger().addHandler(Keep())
logging.getLogger().setLevel(logging.DEBUG)

def changed(a, b):
    return ImageChops.difference(a, b).getbbox()

def inside(box, outer):
    return box and box[0] >= outer[0] and box[1] >= outer[1] and box[2] <= outer[2] and box[3] <= outer[3]

written = []
real_open = builtins.open
def spy_open(file, mode="r", *a, **k):
    if any(c in mode for c in "wax+"):
        written.append(str(file))
    return real_open(file, mode, *a, **k)

for one in (False, True):
    settings.one_picture = one
    name = "one_picture on" if one else "one_picture off"
    SCREEN[0] = page()
    plain = look(None)
    check(f"{name}: a caller that never unhides holds nothing", plain.sendable and not plain.pixels._spots
          and not gate.hidden(plain.pixels, AREA))
    builtins.open = spy_open
    shot = look(frozenset())
    listed = gate.hidden(shot.pixels, AREA)
    builtins.open = real_open
    check(f"{name}: two pieces listed, never the card or the line touching it",
          sorted(h[1] for h in listed) == sorted([O.ASK_FAINT, O.ASK_UNSURE]), [h[1] for h in listed])
    areas = [h[2].width * h[2].height for h in listed]
    check(f"{name}: largest first", areas == sorted(areas, reverse=True), areas)
    blacked = shot.local_image()
    check(f"{name}: hidden by default, the same picture as for a caller that never unhides",
          changed(blacked, plain.local_image()) is None)
    key = {h[1]: h[0] for h in listed}[O.ASK_FAINT]
    preview = {h[1]: h[2] for h in listed}[O.ASK_FAINT]
    after = look(frozenset({key})).local_image()
    box = changed(blacked, after)
    check(f"{name}: unhiding changes only that piece", box is not None and inside(box, (34, 94, 246, 120)), box)
    check(f"{name}: what is sent is the preview, pixel for pixel",
          any(changed(after.crop((x, y, x + preview.width, y + preview.height)), preview) is None
              for x in range(34, 48) for y in range(94, 108)))
    check(f"{name}: it is still listed, so it can be hidden again",
          key in [h[0] for h in gate.hidden(look(frozenset({key})).pixels, AREA)])
    check(f"{name}: hidden again, the picture is blacked as before", changed(look(frozenset()).local_image(), blacked)
          is None)
    SCREEN[0] = page(first=72)
    fresh = look(frozenset({key}))
    check(f"{name}: changed content is hidden again", changed(fresh.local_image(), look(None).local_image()) is None
          and key not in [h[0] for h in gate.hidden(fresh.pixels, AREA)])
    SCREEN[0] = page()
    LINES[:] = [("password hunter2", 40, 100, 40)] + LINES[1:]
    private = look(frozenset({key}))
    check(f"{name}: a remembered piece that now reads as private stays black and unlisted",
          changed(private.local_image().crop((0, 90, 800, 130)), blacked.crop((0, 90, 800, 130))) is None
          and key not in [h[0] for h in gate.hidden(private.pixels, AREA)])
    LINES[0] = ("blur gr xq", 40, 100, 40)
    card = LOOK.verdicts[0]
    shot = look(frozenset({key}))
    screens = shot.cut_screens(1)
    check(f"{name}: encoded screens carry the list", len(screens.hidden) == 2 and screens.note == shot.note())
    region = shot.cut_region(0, 0, 800, 200)
    check(f"{name}: a region lists only its own pieces", [h[1] for h in region.hidden] == [O.ASK_FAINT])
    check(f"{name}: no pixels in the shot's repr", "Image" not in repr(shot.pixels))

check("nothing was written to disk during the looks", not written, written)
check("logs hold no preview data", not any("Image" in r or "blur" in r or "4410" in r for r in records))
print(f"{sum(PASS)}/{len(PASS)} passed")
