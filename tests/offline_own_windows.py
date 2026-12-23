"""Clicky's own windows and the look's race check (privacy branch): the blue dot, the input bar, the bubble and
the pill moving, appearing or taking the keyboard no longer make the look retake or turn black, but they stay
masked on both paths; the early check still fills the cache on a still window. Fake X11 trees, fake grabs
and fake compositor pixmaps only: no real screen, no network, nothing typed."""
import asyncio, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.acting import windows as WN
from clicky.privacy import capture as C, check as K, ocr as O
from clicky.screen.monitors import MonitorInfo

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
def run(c): return asyncio.run(c)

W_, H_ = 1920, 1080
MON = [MonitorInfo(1, 0, 0, W_, H_)]
ME = os.getpid()
NORMAL = (K.NORMAL_TYPE,)
def xw(fid, x, y, w, h, title="notes - Mousepad", pid=None, override=False):
    return WN.XWindow(fid, None if override else fid + 1, viewable=True, x=x, y=y, width=w, height=h, depth=24,
                      override=override, opacity=None, extents=(0, 0, 0, 0), pid=pid or (5000 + fid),
                      app_class="App", title=title, workspace=0, types=() if override else NORMAL)
def own(fid, x, y, w, h, override=True):
    return xw(fid, x, y, w, h, title="Clicky", pid=ME, override=override)
COLOURS = {}
def colour(fid):
    return COLOURS.setdefault(fid, ((fid * 47) % 200 + 40, (fid * 91) % 200 + 40, (fid * 13) % 200 + 40))
def screen_of(tree):
    img = Image.new("RGB", (W_, H_), (1, 2, 3))
    d = ImageDraw.Draw(img)
    for w in tree or ():
        d.rectangle((w.x, w.y, w.x + w.width - 1, w.y + w.height - 1), fill=colour(w.frame_id))
    return img

class Fake:
    """`trees`: the window list for each read in order (the last repeats). `actives`: the active window for each
    read, the same way."""
    def __init__(self, trees, owner=None, actives=(None,)):
        self.trees, self.owner_id, self.actives = list(trees), owner, list(actives)
        self.reads, self.now = 0, self.trees[0]
        self.grabbed = None
    def sources(self):
        f = self
        def tree(d):
            t = f.trees[min(f.reads, len(f.trees) - 1)]; f.reads += 1; f.now = t; return t
        def active():
            return f.actives[min(max(f.reads - 1, 0), len(f.actives) - 1)]
        def pixels(d, fid, w, h, name_only=False):
            return None if name_only else Image.new("RGB", (w, h), colour(fid))
        async def helper(pid): return None
        def grab(x, y, w, h):
            f.grabbed = screen_of(f.now)  # what X shows at the moment of the grab
            return f.grabbed
        return C.Sources(monitors=lambda: MON, open_display=lambda: None, tree=tree, owner=lambda d: f.owner_id,
                         active=active, helper=helper, grab=grab, pixels=pixels)

REAL_OCR_CHECK = C.OCR_CHECK
def ocr_ok(image, look): return C.OcrResult(True)
C.OCR_CHECK = ocr_ok
def black_at(shot, *points):
    img = shot.local_image()
    return all(img.getpixel(p) == (0, 0, 0) for p in points)

DESK = xw(1, 0, 0, W_, H_, title="Desktop")
DESK = WN.XWindow(DESK.frame_id, DESK.client_id, viewable=True, x=0, y=0, width=W_, height=H_, depth=24,
                  override=False, opacity=None, extents=(0, 0, 0, 0), pid=4999, app_class="App", title="Desktop",
                  workspace=0, types=("_NET_WM_WINDOW_TYPE_DESKTOP",))
GMAIL = xw(10, 100, 100, 1200, 800, title="Inbox - Mail")
OTHER = xw(30, 1400, 100, 400, 300)

# ---------------------------------------------------------------- the race check ignores Clicky's own windows
dot_a, dot_b = own(900, 500, 500, 48, 48), own(900, 530, 520, 48, 48)
for label, owner in (("own pixels", 77), ("screen grab", None)):
    f = Fake([(DESK, GMAIL, dot_a), (DESK, GMAIL, dot_b)], owner=owner)
    shot = run(C.look(f.sources()))
    check(f"{label}: the blue dot moving between the two reads: no retake, not black", shot.retakes == 0
          and C.NOTE_RACE not in shot.notes and shot.sendable and not shot.look.all_black, (shot.retakes, shot.notes))
    f = Fake([(DESK, GMAIL), (DESK, GMAIL, own(901, 600, 900, 600, 120, override=False))], owner=owner)
    shot = run(C.look(f.sources()))
    check(f"{label}: a Clicky bubble appearing during the look: no retake, not black", shot.retakes == 0
          and C.NOTE_RACE not in shot.notes and not shot.look.all_black, (shot.retakes, shot.notes))
    bar = own(902, 600, 900, 600, 120, override=False)
    f = Fake([(DESK, GMAIL, bar), (DESK, GMAIL)], owner=owner)
    shot = run(C.look(f.sources()))
    check(f"{label}: a Clicky bar disappearing during the look: no retake", shot.retakes == 0
          and C.NOTE_RACE not in shot.notes, (shot.retakes, shot.notes))
    for a, b, what in ((GMAIL.client_id, bar.client_id, "from the browser to Clicky's bar"),
                       (bar.client_id, GMAIL.client_id, "from Clicky's bar back to the browser")):
        f = Fake([(DESK, GMAIL, bar)], owner=owner, actives=[a, b])
        shot = run(C.look(f.sources()))
        check(f"{label}: the active window flipping {what}: no retake", shot.retakes == 0
              and C.NOTE_RACE not in shot.notes, (shot.retakes, shot.notes))

# ---------------------------------------------------------------- a real change still counts
OTHER_MOVED, OTHER_MOVED2 = xw(30, 1410, 100, 400, 300), xw(30, 1420, 100, 400, 300)
for label, owner in (("own pixels", 77), ("screen grab", None)):
    f = Fake([(DESK, GMAIL, OTHER), (DESK, GMAIL, OTHER_MOVED), (DESK, GMAIL, OTHER_MOVED), (DESK, GMAIL, OTHER_MOVED2)],
             owner=owner)
    shot = run(C.look(f.sources()))
    check(f"{label}: another app's window changing twice: all black with the 'kept changing' note",
          shot.look.all_black and C.NOTE_RACE in shot.notes and shot.retakes == 1, (shot.retakes, shot.notes))
    f = Fake([(DESK, GMAIL, OTHER), (DESK, GMAIL, OTHER_MOVED), (DESK, GMAIL, OTHER_MOVED), (DESK, GMAIL, OTHER_MOVED)],
             owner=owner)
    shot = run(C.look(f.sources()))
    check(f"{label}: another app's window changing once: one retake, then fine", shot.retakes == 1
          and not shot.look.all_black, (shot.retakes, shot.notes))
    f = Fake([(DESK, GMAIL)], owner=owner, actives=[GMAIL.client_id, OTHER.client_id])
    f.trees = [(DESK, GMAIL, OTHER)]
    shot = run(C.look(f.sources()))
    check(f"{label}: the active window moving between two other apps still retakes", shot.retakes == 1,
          shot.retakes)

# ---------------------------------------------------------------- Clicky's windows stay masked on both paths
bubble = own(910, 200, 200, 300, 150, override=False)  # a normal Clicky window in the grab
dot = own(911, 1000, 600, 48, 48)
f = Fake([(DESK, GMAIL, bubble, dot)], owner=None)
shot = run(C.look(f.sources()))
check("screen grab: Clicky's bubble and dot, standing still, are black", shot.path == K.FALLBACK
      and black_at(shot, (250, 250), (400, 300), (1020, 620)))
check("screen grab: the browser around them is not", shot.local_image().getpixel((700, 800)) == colour(10))

moved_bubble = own(910, 600, 700, 300, 150, override=False)  # the bubble moved down-right between the reads
moved_dot = own(911, 1100, 650, 48, 48)
f = Fake([(DESK, GMAIL, bubble, dot), (DESK, GMAIL, moved_bubble, moved_dot)], owner=None)
shot = run(C.look(f.sources()))
check("screen grab: moved windows (no retake) are black where they were", shot.retakes == 0
      and black_at(shot, (250, 250), (1020, 620)))
check("screen grab: ...and where they are after the grab", black_at(shot, (700, 750), (1120, 670)))
check("screen grab: ...and between the two places", black_at(shot, (450, 450), (1060, 640)))
check("screen grab: nothing of Clicky is left in the picture sent (its colours are absent)",
      all(px != colour(910) and px != colour(911) for px in
          {shot.local_image().getpixel(p) for p in [(250, 250), (700, 750), (1020, 620), (1120, 670), (450, 450)]}))

f = Fake([(DESK, GMAIL, bubble, dot), (DESK, GMAIL, moved_bubble, moved_dot)], owner=77)
shot = run(C.look(f.sources()))
check("own pixels: Clicky's windows are black where they were in the list", shot.path == K.OWN_PIXELS
      and shot.retakes == 0 and black_at(shot, (250, 250), (1020, 620)))
check("own pixels: the browser around them is its own pixels", shot.local_image().getpixel((700, 800)) == colour(10))
check("the mask never sees an own window as clear", all(v.verdict != K.CLEAR for v in shot.look.verdicts
                                                          if v.frame_id in (910, 911)))
check("_own_boxes: one union box per own window, others left out",
      C._own_boxes((DESK, GMAIL, bubble), (GMAIL, moved_bubble)) == [(200, 200, 700, 650)],
      C._own_boxes((DESK, GMAIL, bubble), (GMAIL, moved_bubble)))
check("_own_boxes: no list at all gives no boxes", C._own_boxes(None, None) == [])

# ---------------------------------------------------------------- the early check on a still window
calls = []
def fake_region(pixels, deadline, browser=False):
    calls.append(pixels.size); return O.Region()
real_region, O.check_region = O.check_region, fake_region
# These checks are about one early look: the job's later re-looks (up to 2 min) are off here.
real_total, C.WARM_TOTAL_S = C.WARM_TOTAL_S, 0
C.OCR_CHECK = REAL_OCR_CHECK  # the real OCR step and cache, with only the tesseract read faked
try:
    O.clear_cache()
    f = Fake([(DESK, GMAIL)], owner=77)
    job = C.warm_start(f.sources(), 20.0)
    check("early: the job ends", job.done.wait(20) and job.ok and not job.cancelled.is_set())
    check("early: it read the one window", calls == [(1200, 800)] and job.read == 1, calls)
    f2 = Fake([(DESK, GMAIL)], owner=77)
    shot = run(C.look(f2.sources()))
    check("a still window: Enter finds the early answer (no second read)", calls == [(1200, 800)], calls)
    check("a still window: the look is sendable and not black", shot.sendable and not shot.look.all_black
          and shot.retakes == 0)
    # Clicky's own windows far from the browser (over the other app's area): still no extra read
    O.clear_cache(); calls.clear()
    f = Fake([(DESK, GMAIL)], owner=77)
    job = C.warm_start(f.sources(), 20.0); job.done.wait(20)
    edge = own(920, 1850, 1000, 48, 48)
    f2 = Fake([(DESK, GMAIL, edge), (DESK, GMAIL, own(920, 1860, 1010, 48, 48))], owner=77)
    shot = run(C.look(f2.sources()))
    check("a still window, the dot off to the side and moving: still one read, no retake",
          calls == [(1200, 800)] and shot.retakes == 0, (calls, shot.retakes))
    # the early look leaves Clicky's windows out of its own race check too
    O.clear_cache(); calls.clear()
    f = Fake([(DESK, GMAIL, dot_a), (DESK, GMAIL, dot_b)], owner=77, actives=[GMAIL.client_id, dot_a.client_id])
    job = C.warm_start(f.sources(), 20.0)
    check("early: the dot moving and the keyboard going to Clicky's bar: the job still ends well",
          job.done.wait(20) and job.ok)
finally:
    C.WARM_TOTAL_S = real_total
    C.OCR_CHECK = ocr_ok
    O.check_region = real_region
    O.clear_cache()

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
