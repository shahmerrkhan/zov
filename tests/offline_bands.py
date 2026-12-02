"""Screen check speed, steps 1-2: the numbers-only OCR log lines, the cut into cells, the band cache, reuse of
an early job's bands, Esc, and the backstop. Made-up images and a fake read only: no screen, no tesseract,
no network, nothing typed."""
import logging, os, sys, threading, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.privacy import ocr as O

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

# ---------------------------------------------------------------- step 1: the log lines
O.clear_cache()
CATCH.lines.clear()
img = page()
O.check_region(img, soon())
cut = CATCH.find("privacy: band cut:")
check("step 1: one 'band cut' line says how many pieces the window was cut into", len(cut) == 1, str(cut))
check("step 1: it holds counts, sizes and short hashes only (no word from the page)",
      len(cut) == 1 and "hashes" in cut[0] and not any(t in cut[0] for t in TEXT.values()))
CATCH.lines.clear()
d = ImageDraw.Draw(img)
ink(d, (300, 600, 500, 620), 88, "blurred", 20)
O.clear_cache()
O.check_region(img, soon())
rule = CATCH.find("privacy: blacked by rule:")
check("step 1: a 'blacked by rule' line says which rule blacked how many spots and pixels",
      len(rule) == 1 and "unreadable spot 1 spot(s)" in rule[0] and "text area" in rule[0], str(rule))
check("step 1: it holds numbers only", len(rule) == 1 and not any(t in rule[0] for t in TEXT.values() if t != "unreadable"))


# ---------------------------------------------------------------- step 2: the cut, both ways
from clicky.privacy import check as K
from clicky.privacy import capture as C
from clicky.config import settings
img = page()
cells = O._cells(img)
rows_only = O._bands(img)
check("cut: a Gmail-like page (top bar, sidebar, one mail list) is cut into more than one band", len(cells) > 1, str(cells))
check("cut: it is cut into more than today's rows-only cut (which gives %d)" % len(rows_only), len(cells) > len(rows_only), str(cells))
check("cut: the top bar, 5 sidebar labels and 8 mail rows (each row sits between flat lines) are 14 cells", len(cells) == 14, str(len(cells)))
check("cut: no cell is all flat, and a cell never covers ink of another (each ink rect lies in one cell)",
      all(any(c[0] <= b[0] and c[1] <= b[1] and c[2] >= b[2] and c[3] >= b[3] for c in cells)
          for b in [(200, 10, 701, 41)] + [(20, 100 + i * 50, 151, 115 + i * 50) for i in range(5)] + [(260, 100 + i * 40, 901, 115 + i * 40) for i in range(8)]))
check("cut: a blank window has no cell", O._cells(Image.new("RGB", (300, 200), "white")) == [])
big = Image.new("RGB", (1920, 1055), "white")
bd = ImageDraw.Draw(big)
for i in range(60):
    bd.rectangle((300, 20 + i * 17, 1500, 28 + i * 17), fill=(0, 0, 0) if i % 3 else (40, 40, 40))
t0 = time.monotonic()
O._cells(big)
took = time.monotonic() - t0
check("cut: a full-size window is cut in under a second", took < 1.0, f"{took:.2f} s")

# ---------------------------------------------------------------- step 2: one changed pixel re-reads only its band
O.clear_cache()
READS.clear(); CATCH.lines.clear()
first = O.check_region(page(), soon())
check("cache: the first look reads every cell (all in one sheet read here)", len(READS) == 1 and len(READS[0][1]) == 1 + 5 + 8, str(READS))
READS.clear(); CATCH.lines.clear()
again = O.check_region(page(), soon())
check("cache: the same page again reads nothing", READS == [], str(READS))
check("cache: and gives the same answer", again == first)
changed = page()
changed.putpixel((151, 140), (255, 255, 254))  # one pixel beside the second sidebar label, in its own cell's padding
READS.clear()
O.check_region(changed, soon())
check("cache: one changed pixel re-reads one sheet, holding only the cell it is in", len(READS) == 1 and READS[0][1] == (32,), str(READS))
changed2 = page()
ImageDraw.Draw(changed2).rectangle((260, 115, 261, 115), fill=(50, 50, 50))  # a mail row grows by one pixel
READS.clear()
O.check_region(changed2, soon())
check("cache: a changed mail row re-reads only the mail list, not the sidebar or the bar",
      len(READS) == 1 and all(g >= 50 for g in READS[0][1]), str(READS))
moved = Image.new("RGB", (1000, 700), "white")
d = ImageDraw.Draw(moved)
for i in range(5):
    ink(d, (20, 300 + i * 50, 150, 314 + i * 50), 31 + i, f"label{i}")  # the sidebar moved down 200 px
READS.clear()
res = O.check_region(moved, soon())
check("cache: a cell that moved (a scrolled page) is still found by its pixels", READS == [] or all(g < 31 or g > 35 for g in READS[0][1]), str(READS))

# ---------------------------------------------------------------- step 2: the log line
O.clear_cache()
CATCH.lines.clear()
look = K.Look((K.Verdict(1, 2, K.CLEAR, box=(0, 0, 1000, 700), app_class="App"),), deadline=soon())
O.check_screen(page(), look)
line = CATCH.find("privacy: bands:")
check("log: a first look says 'bands: N total, A reused from early, B re-read, C blacked by backstop'",
      len(line) == 1 and line[0].startswith("privacy: bands: 14 total, 0 reused from early, 14 re-read, 0 blacked by backstop"), str(line))
CATCH.lines.clear()
O.check_screen(page(), look)
line = CATCH.find("privacy: bands:")
check("log: the same page again: all reused, none re-read (answered whole from the window cache)",
      len(line) == 1 and "none cut" in line[0], str(line))
O._cache.clear()  # forget the whole-window answer, keep the bands
CATCH.lines.clear()
O.check_screen(page(), look)
line = CATCH.find("privacy: bands:")
check("log: bands alone answer a look: 14 total, 0 re-read (reused from earlier looks)",
      len(line) == 1 and "14 total, 0 reused from early, 0 re-read, 0 blacked by backstop, 14 reused from earlier looks" in line[0], str(line))

# ---------------------------------------------------------------- step 2: reuse of an early job's bands at Enter
O.clear_cache()
job = O.start_job()
CATCH.lines.clear()
with O.working_for(job):
    O.check_screen(page(), look)
job.end(True)
check("early: the early job read every cell", len(READS) >= 1 and job.bands and len(job.bands) == 14, str(len(job.bands)))
check("early: its 'early bands' line says how many it read",
      any(m.startswith("privacy: early bands: 14 total, 0 already known, 14 read") for m in CATCH.lines), str(CATCH.find("privacy: early bands")))
READS.clear(); CATCH.lines.clear()
real = page()
real.putpixel((151, 140), (255, 255, 254))  # the screen changed a little before Enter
O.check_screen(real, look)
line = CATCH.find("privacy: bands:")
check("early: at Enter only the changed cell is read; the rest comes from the early job",
      len(READS) == 1 and READS[0][1] == (32,) and len(line) == 1
      and line[0].startswith("privacy: bands: 14 total, 13 reused from early, 1 re-read, 0 blacked by backstop"), str(line) + str(READS))

# ---------------------------------------------------------------- step 2: Esc drops only that job's bands
O.clear_cache()
first = O.start_job()
with O.working_for(first):
    O.check_region(page(), soon())
first.end(True)
second = O.start_job()
other = Image.new("RGB", (1000, 700), "white")
d = ImageDraw.Draw(other)
ink(d, (200, 10, 700, 40), 20, "search")
ink(d, (300, 300, 800, 320), 90, "another")
with O.working_for(second):
    O.check_region(other, soon())
added = set(second.bands)
check("esc: the second job added just the one cell the first did not know", len(added) == 1, str(len(added)))
second.cancel()
check("esc: cancelling it drops the bands it added", all(O._band_get(k) is None for k in added))
READS.clear()
O.check_region(page(), soon())
check("esc: what the first job finished is still there (nothing is read again)", READS == [], str(READS))
READS.clear()
O.check_region(other, soon())
check("esc: the dropped cell is read again", len(READS) == 1 and READS[0][1] == (90,), str(READS))
third = O.start_job()
third.cancel()
with O.working_for(third):
    try:
        O.check_region(other, soon())
        wrote = True
    except O.OcrError:
        wrote = False
check("esc: a cancelled job stores nothing afterwards", not third.bands)

# ---------------------------------------------------------------- step 2: Enter stops the early job after the group it is on
def tall(n=70):
    t = Image.new("RGB", (1000, 40 * n + 20), "white")
    td = ImageDraw.Draw(t)
    for i in range(n):
        ink(td, (100, 20 + i * 40, 900, 34 + i * 40), 100 + i, f"line{i}")
    return t
TALL = tall()
CELLS70 = O._cells(TALL)
GROUPS = O._cell_groups(CELLS70, list(range(70)))
N1 = len(GROUPS[0])
check("tall: the tall page is cut into 70 cells that need three sheets", len(CELLS70) == 70 and len(GROUPS) == 3, str([len(g) for g in GROUPS]))
O.clear_cache()
READS.clear()
job = O.start_job()
real_fake = O.read
def read_then_finish(image, lang, psm, deadline):
    found = real_fake(image, lang, psm, deadline)
    job.finish()  # Enter is pressed while the first sheet is being read
    return found
O.read = read_then_finish
tl = K.Look((K.Verdict(1, 2, K.CLEAR, box=(0, 0, 1000, TALL.height), app_class="App"),), deadline=soon())
with O.working_for(job):
    O.check_screen(TALL, tl)
O.read = real_fake
job.end(True)
check("enter: the early job read the one sheet it was on and then stopped", len(READS) == 1, str(len(READS)))
READS.clear(); CATCH.lines.clear()
O.check_screen(TALL, tl)
line = CATCH.find("privacy: bands:")
check("enter: the look then reads only the cells the early job did not reach, reusing the rest",
      len(READS) == len(O._cell_groups(CELLS70, list(range(N1, 70)))) and len(line) == 1 and f"70 total, {N1} reused from early, {70 - N1} re-read" in line[0], str(line))

# ---------------------------------------------------------------- step 2: the backstop
O.clear_cache()
READS.clear(); CATCH.lines.clear()
calls = []
def late_second(image, lang, psm, deadline):
    calls.append(1)
    if len(calls) >= 2:
        raise O.OutOfTime("out of time")  # the backstop: the second sheet is stuck
    return real_fake(image, lang, psm, deadline)
O.read = late_second
shown = O.check_screen(TALL, tl)
O.read = real_fake
cells70 = CELLS70
def grey_in(cell, grey):
    return any(p == (grey, grey, grey) for p in shown.image.crop(cell).getdata())
def all_black(cell):
    return all(p == (0, 0, 0) for p in shown.image.crop(cell).getdata())
check("backstop: a cell of the first sheet keeps its ink", grey_in(cells70[0], 100) and grey_in(cells70[N1 - 1], 100 + N1 - 1))
check("backstop: a cell of the stuck sheets is black", all_black(cells70[-1]) and all_black(cells70[N1]))
check("backstop: only the stuck cells are black: %d kept, %d blacked" % (N1, 70 - N1),
      sum(all_black(c) for c in cells70) == 70 - N1 and sum(grey_in(c, 100 + i) for i, c in enumerate(cells70)) == N1)
line = CATCH.find("privacy: bands:")
check("backstop: the log says how many were blacked by the backstop",
      len(line) == 1 and f"70 total, 0 reused from early, {N1} re-read, {70 - N1} blacked by backstop" in line[0], str(line))
check("backstop: the stuck cells were not stored (a later look reads them)", len(O._band_store) == N1, str(len(O._band_store)))
READS.clear()
O.check_screen(TALL, tl)
check("backstop: no retry loop: the one later look reads the stuck cells once and is done",
      len(READS) == len(O._cell_groups(CELLS70, list(range(N1, 70)))), str(len(READS)))
check("backstop: the setting is 15 s and the look limit follows it", settings.ocr_backstop_s == 15.0 and C.LOOK_LIMIT_S == 15.0)

# ---------------------------------------------------------------- step 2: the early job keeps re-reading
import asyncio
from clicky.screen.monitors import MonitorInfo
looks = []
real_look = C._look
async def fake_look(src, monitors, started, limit, progress, early=None):
    looks.append(time.monotonic())
    early.ok = True
    if len(looks) == 3:
        early.finish()  # Enter
settings.ocr_reread_s = 0.05
C._look = fake_look
job = O.start_job()
src = C.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, 100, 100)])
t0 = time.monotonic()
asyncio.run(C._warm_look(job, src, 5.0))
C._look = real_look
check("loop: the early job looks again and again until Enter, then stops", len(looks) == 3, str(len(looks)))
check("loop: it comes back at once when Enter is pressed during its wait (not after a full 2 s)", time.monotonic() - t0 < 1.0)
check("loop: what it read well stays kept", job.ok)
job.end(True)

print(f"{sum(PASS)}/{len(PASS)} passed")
