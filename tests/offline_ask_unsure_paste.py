"""The unsure spots through a whole look, one_picture off and on: only approved spots differ from the blacked
picture, nothing else changes, nothing is held unless someone will ask, and nothing is logged or written. Made-up
images; fake windows and grab; the real check with its OCR lines made up."""
import asyncio, builtins, logging, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageChops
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
NOISE = Image.effect_noise(SIZE, 60).convert("RGB")
# two unsure spots far apart, and a card number with an unsure line touching it
LINES = [("blur gr xq", 40, 100, 40), ("Bus 4410 leaves", 40, 300, 70),
         ("4111 1111 1111 1111", 40, 500, 95), ("zz qq vv", 40, 516, 40)]
O._read_cells = lambda image, deadline, picture=False: (
    [O._Line(t, (x, y, 200, 14), c, (i, 0)) for i, (t, x, y, c) in enumerate(LINES)], [], [], [])

LOOK = C.Look(verdicts=(C.Verdict(1, 1, C.CLEAR, box=(0, 0, *SIZE)),))
P._read_x = lambda src, disp: P._Read([], None, False, None)
P._paint = lambda src, disp, before, helper, boxes, origin, size: (
    LOOK, NOISE.copy(), C.FALLBACK, before, True, None)
P._same_screen = lambda a, b: True

class Disp:
    def close(self): pass

SOURCES = P.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, *SIZE)], open_display=Disp,
                    grab=lambda x, y, w, h: NOISE.copy(), active=lambda: None)

def look(asking):
    async def go():
        token = P.ASKING.set(asking)
        try:
            return await P.look(SOURCES)
        finally:
            P.ASKING.reset(token)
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
    plain = look(False)
    check(f"{name}: not asking holds and offers nothing", plain.sendable and not gate.offers(plain.pixels, AREA)
          and not plain.pixels._spots)
    builtins.open = spy_open
    shot = look(True)
    offers = gate.offers(shot.pixels, AREA)
    builtins.open = real_open
    check(f"{name}: two spots offered, never the card or the line touching it",
          [o[1] for o in offers] == [O.ASK_FAINT, O.ASK_UNSURE] and all(o[3][1] < 400 for o in offers),
          [(o[1], o[3]) for o in offers])
    before = shot.local_image()
    check(f"{name}: the offered picture is the same as without asking", changed(before, plain.local_image()) is None)
    first = gate.uncover(shot.pixels, {offers[0][0]}).local_copy()
    x, y, w, h = offers[0][3]
    check(f"{name}: approving one changes only that spot", inside(changed(before, first), (x, y, x + w, y + h)),
          changed(before, first))
    check(f"{name}: the approved spot is the original pixels",
          changed(first.crop((x, y, x + w, y + h)), NOISE.crop((x, y, x + w, y + h))) is None)
    check(f"{name}: the preview is exactly what gets uncovered",
          changed(offers[0][2], first.crop((x, y, x + w, y + h))) is None)
    check(f"{name}: approving nothing changes nothing", changed(before, gate.uncover(shot.pixels, set()).local_copy()) is None)
    both = gate.uncover(shot.pixels, {o[0] for o in offers})
    check(f"{name}: nothing under the card is ever uncovered",
          changed(before.crop((0, 460, *SIZE)), both.local_copy().crop((0, 460, *SIZE))) is None)
    check(f"{name}: an uncovered look offers nothing more", not gate.offers(both, AREA))
    check(f"{name}: a made-up number uncovers nothing", changed(before, gate.uncover(shot.pixels, {7}).local_copy()) is None)
    check(f"{name}: a spot outside what is sent isn't offered",
          [o[1] for o in gate.offers(shot.pixels, [(0, 0, 800, 200)])] == [O.ASK_FAINT])

    screens = shot.cut_screens(1)
    sent = screens.approve({offers[0][0]})
    check(f"{name}: encoded screens carry the offers and re-cut from the same look",
          len(screens.offers) == 2 and bytes(sent[0].image_data) != bytes(screens[0].image_data)
          and not sent.offers and sent.note == screens.note)
    region = shot.cut_region(0, 0, 800, 200)
    check(f"{name}: a region offers only its own spots",
          [o[1] for o in region.offers] == [O.ASK_FAINT]
          and bytes(region.approve({region.offers[0][0]}).image_data) != bytes(region.image_data))
    check(f"{name}: no original pixels in the shot's repr", "Image" not in repr(shot.pixels))

check("nothing was written to disk during the looks", not written, written)
check("logs hold no preview data", not any("Image" in r or "blur" in r or "4410" in r for r in records))
print(f"{sum(PASS)}/{len(PASS)} passed")
