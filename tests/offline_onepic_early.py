"""One-picture step 4: the early read as a pixel cache (`capture._warm_picture`, `ocr.warm_cells`) and the wait
for it at Enter (`ocr.settle_early`, setting `ocr_early_grace_s`). Made-up desktop and a fake `read` for the OCR
cells; the stop cases use a fake `tesseract` program (a shell script), so a real process is really killed. No X,
no screen, no network. Text is drawn as thin grey rectangles; each grey value stands for one line of fake text.
Covers: identical pixels are reused, one changed pixel is re-read, the early read runs no rule and decides
nothing, a read finishing within the grace is reused, a read running past it is stopped with its finished cells
kept and nothing blacked for lack of time (the wait is not counted in the look's limit), Esc drops its cells, a
job ending late or failing changes nothing, one grab per Enter look, logs without text or strong boxes."""
import asyncio, logging, os, stat, sys, tempfile, threading, time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.config import Settings, settings
from clicky.privacy import capture as C, ocr as O
from clicky.screen.monitors import MonitorInfo

STATE = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.gettempdir())
SCRATCH = Path(tempfile.mkdtemp(prefix="onepic-early-", dir=STATE))
PASS = []


def check_(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))


W, H = 400, 600
MON = [MonitorInfo(1, 0, 0, W, H)]
TEXT = {40: ("Enter value", 1, 1), 41: ("••••••••", 13, 1), 42: ("Weather today", 2, 1),
        43: ("Plain notes here", 3, 1), 44: ("Some other window", 4, 1), 45: ("New line here", 5, 1)}
READS = []  # (early?, codes in the sheet)
SLOW = {"early_s": 0.0}
STARTED = threading.Event()  # the early job is inside a read
REAL_READ = O.read


def fake_read(sheet, lang, psm, deadline):
    grey = sheet.convert("L")
    codes = [c for c in TEXT if grey.point(lambda v, c=c: 255 if v == c else 0).getbbox()]
    early = O.current_job() is not None
    READS.append((early, tuple(codes)))
    if early:
        STARTED.set()
        time.sleep(SLOW["early_s"])
    words = []
    for code in codes:
        x0, y0, x1, y1 = grey.point(lambda v, c=code: 255 if v == c else 0).getbbox()
        text, block, line = TEXT[code]
        words.append(O.Word(text, (x0, y0, x1 - x0, y1 - y0), 95.0, (block, 1, line)))
    return words


O.read = fake_read


def put(img, code, x, y, w=120, h=14):
    d = ImageDraw.Draw(img)
    for r in ((x, y, x + w - 1, y), (x, y + h - 1, x + w - 1, y + h - 1), (x, y, x, y + h - 1),
              (x + w - 1, y, x + w - 1, y + h - 1)):
        d.rectangle(r, fill=(code, code, code))


def scene(extra=()):
    img = Image.new("RGB", (W, H), "white")
    for code, y in ((43, 60), (42, 220), (44, 380), *extra):
        put(img, code, 20, y)
    return img


class Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


CATCH = Catch()
logging.getLogger("clicky").addHandler(CATCH)
logging.getLogger("clicky").setLevel(logging.DEBUG)


class Fake:
    def __init__(self, picture):
        self.picture, self.grabs, self.lists, self.displays = picture, 0, 0, 0

    def sources(self):
        f = self

        def tree(d):
            f.lists += 1
            return ()

        def grab(x, y, w, h):
            f.grabs += 1
            return f.picture.copy()

        def display():
            f.displays += 1

        async def helper(pid):
            return None

        return C.Sources(monitors=lambda: MON, open_display=display, tree=tree, owner=lambda d: None,
                         active=lambda: None, helper=helper, grab=grab, pixels=lambda *a, **k: None)


def until(cond, limit=5.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def reset(chunk=1200):
    O.cancel_early()
    until(lambda: O._early is None)
    O.clear_cache()
    READS.clear()
    CATCH.lines.clear()
    STARTED.clear()
    SLOW["early_s"] = 0.0
    O.CHUNK_PX = chunk
    C.PIXELS_TAKEN.set(None)


def early(picture, wait=True):
    f = Fake(picture)
    job = C.warm_start(f.sources())
    if wait:
        until(lambda: any("one picture:" in m and "early" in m for m in CATCH.lines))
    return f, job


def look(picture, limit=None):
    f = Fake(picture)
    return f, asyncio.run(C.look(f.sources(), limit_s=limit))


def look_reads():
    return [r for r in READS if not r[0]]


def sent_as_is(shot, picture):
    return shot.sendable and shot.local_image().tobytes() == picture.tobytes()


check_("the grace is a setting, 2 s by default", Settings(_env_file=None).ocr_early_grace_s == 2.0)
check_("one_picture is still off by default", Settings(_env_file=None).one_picture is False)
settings.one_picture = True
settings.ocr_reread_s = 30.0  # one early pass per job unless a case says otherwise

# ---- 1. the early read only fills the cache
reset()
img = scene()
hook = []
C.PIXELS_TAKEN.set(lambda: hook.append(1))
real_region, real_picture = O.check_region, C.PICTURE_CHECK
ruled = []
O.check_region = lambda *a, **k: ruled.append(1)
C.PICTURE_CHECK = lambda *a, **k: ruled.append(1)
f, job = early(img)
O.check_region, C.PICTURE_CHECK = real_region, real_picture
check_("early: one grab, no window list, no display", (f.grabs, f.lists, f.displays) == (1, 0, 0),
       (f.grabs, f.lists, f.displays))
check_("early: it read the cells and kept them", len(O._band_store) >= 3 and job.bands == set(O._band_store))
check_("early: no rule ran, no picture check, no 'checking' hook", ruled == [] and hook == [])
check_("early: the cell log line is numbers only", any("early: one picture:" in m for m in CATCH.lines))

# ---- 2. identical pixels = cache hit
fl, shot = look(img)
check_("at Enter: one grab", fl.grabs == 1, fl.grabs)
check_("identical pixels: no cell is read again", look_reads() == [], look_reads())
check_("...and the picture is sent as grabbed", sent_as_is(shot, img))
check_("...the early job is over, its cells kept", job.done.wait(2) and len(O._band_store) >= 3)

# ---- 3. one changed pixel = that cell is read again
reset()
img = scene()
early(img)
changed = img.copy()
changed.putpixel((30, 226), (0, 0, 0))
_, shot = look(changed)
check_("one pixel changed: only that cell is read again", [r[1] for r in look_reads()] == [(42,)], look_reads())
check_("...and the sent picture has the change", shot.local_image().getpixel((30, 226)) == (0, 0, 0))

# ---- 4. text that appears or goes after the early read is judged on the Enter picture
reset()
early(scene())
secret = scene(extra=((40, 500), (41, 520)))
_, shot = look(secret)
check_("a secret that appears after the early read is blacked", shot.sendable and shot.strong_boxes != ()
       and shot.local_image().tobytes() != secret.tobytes())
spots = [f"{v}" for box in shot.strong_boxes for v in (box,)]
check_("strong boxes are in no log line", not any(s in m for m in CATCH.lines for s in spots))
reset()
early(secret)
_, shot = look(scene())
check_("a secret that went away blacks nothing", sent_as_is(shot, scene()) and shot.strong_boxes == ())

# ---- 5. a read that finishes within the grace is waited for and reused
reset()
img = scene()
SLOW["early_s"] = 0.6
f, job = early(img, wait=False)
STARTED.wait(5)
_, shot = look(img)
check_("a read finishing within 2 s: the look reads nothing itself", look_reads() == [], look_reads())
check_("...sendable, nothing blacked", sent_as_is(shot, img))
check_("...logged as finished", any("early: the look waited" in m and "it finished" in m for m in CATCH.lines),
       [m for m in CATCH.lines if "waited" in m])
check_("...the job was not halted", not job.halted.is_set())

# ---- 6. the wait is not counted in the look's limit (limit 2 s, wait 1.2 s, deadline would be 1.5 s)
reset()
img = scene()
SLOW["early_s"] = 1.2
early(img, wait=False)
STARTED.wait(5)
settings.ocr_early_grace_s = 2.0
real_picture = C.PICTURE_CHECK
seen = {}


def late_check(image, extra=(), deadline=None, **kw):
    seen["left"] = deadline - time.monotonic()
    time.sleep(1.0)  # 1.2 s waited + 1.0 s of work: past the 2 s limit only if the wait were counted
    return real_picture(image, extra, deadline, **kw)


C.PICTURE_CHECK = late_check
_, shot = look(img, limit=2.0)
C.PICTURE_CHECK = real_picture
check_("the wait is added to the OCR deadline", seen.get("left", 0) > 1.2, seen)
check_("...and to the look's limit: still sendable", sent_as_is(shot, img), shot.note())

# ---- 7. a read running past the grace is stopped, its finished cells kept, nothing blacked
O.read = REAL_READ
O._scope = False  # no systemd scope in a test
FAKE = SCRATCH / "tesseract"
HEADER = "level\\tpage_num\\tblock_num\\tpar_num\\tline_num\\tword_num\\tleft\\ttop\\twidth\\theight\\tconf\\ttext\\n"


def fake_tesseract(stuck_call):
    """Run number `stuck_call` sleeps for 30 s; every other run answers 'no words' at once."""
    count = SCRATCH / f"calls-{time.monotonic_ns()}"
    FAKE.write_text(f'#!/bin/sh\necho x >> "{count}"\nif [ "$(wc -l < "{count}")" -eq {stuck_call} ]; then '
                    f'exec sleep 30; fi\ncat > /dev/null\nprintf "{HEADER}"\n')
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IXUSR)
    O.TESSERACT = str(FAKE)
    return count


def calls(count):
    return len(count.read_text().split()) if count.exists() else 0


reset(chunk=1)  # every cell its own run
img = scene()
cells = len(O._cells(img))
count = fake_tesseract(3)
f, job = early(img, wait=False)
until(lambda: calls(count) == 3)
time.sleep(0.2)
kept = len(O._band_store)
t0 = time.monotonic()
_, shot = look(img, limit=2.0)
took = time.monotonic() - t0
check_("two cells were finished when Enter came", kept == 2 and cells == 3, (kept, cells))
check_("a read past 2 s is stopped (the look took about 2 s, not 30)", 1.9 <= took < 4.0, f"{took:.2f}")
check_("...nothing is blacked for lack of time, though the limit was 2 s", sent_as_is(shot, img), shot.note())
check_("...the look read only the unfinished cells", any(f"{cells} cell(s) ({cells - 2} read, 2 reused)" in m
                                                        for m in CATCH.lines),
       [m for m in CATCH.lines if "picture ocr:" in m])
check_("...logged as stopped", any("it was stopped" in m for m in CATCH.lines))
check_("...the job ends, not cancelled, its finished cells kept", job.done.wait(3) and job.halted.is_set()
       and not job.cancelled.is_set() and len(O._band_store) == cells, len(O._band_store))

# ---- 8. Esc drops the early read's cells and kills its run; the next look reads itself
reset(chunk=1)
count = fake_tesseract(3)
f, job = early(img, wait=False)
until(lambda: calls(count) == 3)
time.sleep(0.2)
t0 = time.monotonic()
C.warm_cancel()
check_("Esc: the job ends at once", job.done.wait(3) and time.monotonic() - t0 < 2.0)
check_("Esc: its cells are gone", len(O._band_store) == 0, len(O._band_store))
_, shot = look(img)
check_("...the next look reads every cell itself",
       any(f"{cells} cell(s) ({cells} read, 0 reused)" in m for m in CATCH.lines) and sent_as_is(shot, img))

# ---- 9. a failing early read, a job that ends late, and no early job at all
reset(chunk=1)
FAKE.write_text("#!/bin/sh\nexit 1\n")
f, job = early(img, wait=False)
check_("a failed early read keeps nothing", job.done.wait(5) and len(O._band_store) == 0 and not job.ok)
fake_tesseract(0)
_, shot = look(img)
check_("...and the look is unaffected", sent_as_is(shot, img))
check_("with no early job running there is no wait", O.settle_early(time.monotonic() + 2) == 0.0)
O.read = fake_read
reset()
early(img)
_, shot = look(img)
before = shot.local_image().tobytes()
late = O.start_job()
with O.working_for(late):
    O.warm_cells(scene(extra=((45, 500),)), time.monotonic() + 5)
late.end(True)
check_("a job ending after the look changes nothing in the Shot", shot.local_image().tobytes() == before)

# ---- 10. it repeats while the bar is open and re-reads only what changed
reset()
settings.ocr_reread_s = 0.05
img = scene()
f, job = early(img)
until(lambda: f.grabs >= 3)
check_("it looks again every ocr_reread_s, reading nothing new on an unchanged screen",
       f.grabs >= 3 and len([r for r in READS if r[0]]) == 1, (f.grabs, len(READS)))
C.warm_finish()
check_("Enter (finish) ends it, cells kept", job.done.wait(3) and len(O._band_store) >= 3)
check_("no screen text in any log line", not any(t[0] in m for m in CATCH.lines for t in TEXT.values()))

# ---- 11. the setting off: the old early look, no wait in a look
reset()
settings.one_picture = False
real_look, used = C._look, []


async def old_look(src, monitors, started, limit, progress, early=None):
    used.append(early is not None)
    early.skipped = True


C._look = old_look
job = C.warm_start(Fake(img).sources())
job.done.wait(3)
C._look = real_look
check_("setting off: the early job runs the old look", used == [True] and READS == [], used)

O.cancel_early()
print(f"{sum(PASS)}/{len(PASS)} passed")
