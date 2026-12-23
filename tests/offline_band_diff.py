"""Why a look re-reads what the early read finished: the one numbers-only 'changed since the early read' log line
(share of pixels, box, overlap with a Zov window). Made-up images and a fake read only: no screen, no tesseract,
no network, nothing typed."""
import logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.privacy import ocr as O
from clicky.privacy import pii; pii.installed = lambda: False  # rules only: the model has its own suite

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ---------------------------------------------------------------- a log catcher
class Catch(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []
    def emit(self, record):
        self.lines.append(record.getMessage())
    def find(self, start):
        return [m for m in self.lines if m.startswith(start)]
CATCH = Catch()
logging.getLogger("clicky.privacy.ocr").addHandler(CATCH)
logging.getLogger("clicky.privacy.ocr").setLevel(logging.INFO)

# ---------------------------------------------------------------- a fake read
# Ink is drawn as rectangles in a unique grey; the fake read "reads" each grey it finds as one word.
TEXT = {}   # grey -> text
CONF = {}   # grey -> confidence
READS = []  # one entry per fake read: (sheet size, the greys it found)
def ink(draw, box, grey, text="word", conf=95):
    """A rectangle of 'text': a checkerboard of the grey and white (a solid block would be one flat colour,
    which is not ink: a column through it is flat), in every row and column."""
    x0, y0, x1, y1 = box
    for y in range(y0, y1 + 1, 2):
        for x in range(x0 + (y - y0) % 4, x1 + 1, 4):
            draw.rectangle((x, y, min(x + 1, x1), min(y + 1, y1)), fill=(grey, grey, grey))
    TEXT[grey], CONF[grey] = text, conf
def fake_read(image, lang, psm, deadline):
    if deadline <= time.monotonic():
        raise O.OutOfTime("out of time")
    gray = image.convert("L")
    found = []
    for grey in sorted(TEXT):
        box = gray.point(lambda v, g=grey: 255 if v == g else 0).getbbox()
        if box:
            found.append(O.Word(TEXT[grey], (box[0], box[1], box[2] - box[0], box[3] - box[1]), CONF[grey], (grey, 1, 1)))
    READS.append((image.size, tuple(w.line[0] for w in found)))
    return found
O.read = fake_read
def soon(s=20.0):
    return time.monotonic() + s

# ---------------------------------------------------------------- a Gmail-like page
def page(size=(1000, 700)):
    """A top bar (search box), a sidebar of five labels, a mail list with a line under each row, all on white."""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    ink(d, (200, 10, 700, 40), 20, "search")
    for i in range(5):
        ink(d, (20, 100 + i * 50, 150, 114 + i * 50), 31 + i, f"label{i}")
    for i in range(8):
        y = 100 + i * 40
        ink(d, (260, y, 900, y + 14), 50 + i, f"mail{i}")
        d.line((240, y + 30, 960, y + 30), fill=(230, 230, 230))
    return img

from clicky.privacy import check as K

BUBBLE = (700, 20, 250, 120)  # a Zov window drawn over the page's top right (x, y, w, h)
def look_for(own=()):
    """A look of one page window (id 1, 1000x700); Zov windows in `own` are above it, as at Enter."""
    verdicts = [K.Verdict(1, 1, K.CLEAR, box=(0, 0, 1000, 700), app_class="app")]
    verdicts += [K.Verdict(100 + i, 100 + i, K.CLEAR, box=b, app_class="clicky") for i, b in enumerate(own)]
    return K.Look(tuple(verdicts), origin=(0, 0), own_boxes=tuple(own))
def early_read(img):
    """What the early job does: its look has no Zov window; the job ends well and hands its tiles on."""
    job = O.start_job()
    with O.working_for(job):
        O.check_screen(img, look_for())
    job.end(True)
def real_look(img, own=()):
    CATCH.lines.clear()
    O.check_screen(img, look_for(own))
    return CATCH.find("privacy: window 1")
def fresh():
    O.clear_cache(); READS.clear(); TEXT.clear(); CONF.clear(); CATCH.lines.clear()
    return page()

# A: only a Zov window overlay differs
img = fresh()
early_read(img)
lines = real_look(img, [BUBBLE])
check("A: Zov's bubble over the page: one 'changed since the early read' line", len(lines) == 1, str(lines))
check("A: it says the box overlaps a Zov window", len(lines) == 1 and "overlaps a Zov window: yes" in lines[0], str(lines))
check("A: the share is small but not zero", len(lines) == 1 and 0 < float(lines[0].split("read: ")[1].split("%")[0]) < 20, str(lines))
check("A: the box sits inside the bubble's tiles (x 688-960, y 16-144)",
      len(lines) == 1 and "box 688,16 272x128" in lines[0], str(lines))

# B: only page content changed (the Zov window is over blank page, so it changes no pixel)
img = fresh()
early_read(img)
moved = page()
ImageDraw.Draw(moved).rectangle((260, 115, 261, 115), fill=(50, 50, 50))  # a mail row grows by one pixel
lines = real_look(moved, [(800, 600, 150, 80)])
check("B: page content changed: one line", len(lines) == 1, str(lines))
check("B: it says the box does NOT overlap a Zov window", len(lines) == 1 and "overlaps a Zov window: no" in lines[0], str(lines))
early_read(img)
lines = real_look(moved, [])
check("B: same with no Zov window at all: still a line, overlap no", len(lines) == 1 and "overlaps a Zov window: no" in lines[0], str(lines))
lines = real_look(moved, [])
check("B: a second look has no line (the early read's tiles are used once)", lines == [], str(lines))

# C: nothing changed -> answered from the early read, no line
img = fresh()
early_read(img)
lines = real_look(img, [])
check("C: an unchanged page is answered from the early read: no line", lines == [], str(lines))

# D: no early read -> no line
img = fresh()
lines = real_look(img, [BUBBLE])
check("D: no early read: nothing to compare, no line", lines == [], str(lines))

# E: nothing from the page in the line; a cancelled early job keeps no tiles; clear_cache drops them
img = fresh()
early_read(img)
lines = real_look(img, [BUBBLE])
check("E: the line holds numbers and yes/no only", len(lines) == 1 and not any(t in lines[0] for t in TEXT.values()))
img = fresh()
job = O.start_job()
with O.working_for(job):
    O.check_screen(img, look_for())
job.cancel()
job.end(False)
check("E: a cancelled early job keeps no tiles", not O._early_tiles)
img = fresh()
early_read(img)
check("E: a finished one keeps one window's tiles", len(O._early_tiles) == 1)
O.clear_cache()
check("E: clear_cache drops them", not O._early_tiles)

# F: the log never changes the answer, and a broken log never stops a look
img = fresh()
early_read(img)
plain = O.check_screen(img, look_for([BUBBLE]))
O.clear_cache()
early_read(img)
broken = O._tile_map
O._tile_map = lambda *a, **k: 1 / 0
try:
    again = O.check_screen(img, look_for([BUBBLE]))
finally:
    O._tile_map = broken
check("F: a failing tile map doesn't stop the look or change its answer",
      again.private == plain.private and again.blacked == plain.blacked)

# G: the cost on a full-size window
big = Image.new("RGB", (1920, 1055), "white")
bd = ImageDraw.Draw(big)
for i in range(60):
    bd.rectangle((300, 20 + i * 17, 1500, 28 + i * 17), fill=(0, 0, 0) if i % 3 else (40, 40, 40))
t0 = time.monotonic()
O._tile_map(big, (0, 0, 1920, 1055))
took = time.monotonic() - t0
check("G: the tiles of a full-size window take under half a second", took < 0.5, f"{took:.3f} s")

print(f"{sum(PASS)}/{len(PASS)} passed")
