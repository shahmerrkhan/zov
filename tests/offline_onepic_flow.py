"""One-picture step 3: the new look (`capture._look_one`) behind the setting `one_picture`. Made-up desktop, made-up
window lists and a fake `read` for the OCR cells (no X, no screen, no tesseract, no network). Text is drawn as thin
grey rectangles; each grey value stands for one line of fake text, so the cut into cells is the real one.
Covers: the setting off (old path), exactly one grab, the same picture read and sent, a window list that changes
or fails (no retake, no black picture), hint boxes, a deadline in the middle (only the stuck cells black), nothing
usable / failed OCR / a strong finding with no box (nothing sent), `check_target` with strong boxes, strong boxes
never in a payload, a note, a reason or a log, and the source of the new code (no retake words)."""
import asyncio, inspect, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.acting import windows as win
from clicky.config import settings
from clicky.privacy import capture as C, check, ocr as O
from clicky.screen.monitors import MonitorInfo

PASS = []
def check_(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

W, H = 400, 600
MON = [MonitorInfo(1, 0, 0, W, H)]
ME = os.getpid()
NORMAL = ("_NET_WM_WINDOW_TYPE_NORMAL",)

TEXT = {40: ("Enter value", 1, 1), 41: ("••••••••", 13, 1), 42: ("Weather today", 2, 1),
        43: ("Plain notes here", 3, 1), 44: ("Some other window", 4, 1)}
BEHAVE = {"error": None, "late_on": None, "late": False}

def fake_read(sheet, lang, psm, deadline):
    grey = sheet.convert("L")
    codes = [c for c in TEXT if grey.point(lambda v, c=c: 255 if v == c else 0).getbbox()]
    if BEHAVE["error"] is not None:
        raise BEHAVE["error"]
    if BEHAVE["late"]:
        raise O.OutOfTime("the deadline already passed")
    for code in codes:
        if code == BEHAVE["late_on"]:
            BEHAVE["late"] = True
            raise O.OutOfTime("the look's time is over")
    words = []
    for code in codes:
        x0, y0, x1, y1 = grey.point(lambda v, c=code: 255 if v == c else 0).getbbox()
        text, block, line = TEXT[code]
        words.append(O.Word(text, (x0, y0, x1 - x0, y1 - y0), 95.0, (block, 1, line)))
    return words
O.read = fake_read

def put(img, code, x, y, w=120, h=14):
    d = ImageDraw.Draw(img)
    for r in ((x, y, x + w - 1, y), (x, y + h - 1, x + w - 1, y + h - 1), (x, y, x, y + h - 1), (x + w - 1, y, x + w - 1, y + h - 1)):
        d.rectangle(r, fill=(code, code, code))
    return (x, y, w, h)

def black(img, box):
    x, y, w, h = box
    return all(img.getpixel(p) == (0, 0, 0) for p in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)))

def intact(out, src, box):
    b = (box[0], box[1], box[0] + box[2], box[1] + box[3])
    return out.crop(b).tobytes() == src.crop(b).tobytes()

def all_black(img):
    return img.getextrema() == ((0, 0), (0, 0), (0, 0))

def reset():
    O.clear_cache()
    BEHAVE.update(error=None, late_on=None, late=False)
    O.CHUNK_PX = 1200
    C.PICTURE_CHECK = O.check_picture
    C.PIXELS_TAKEN.set(None)

class Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []
    def emit(self, record):
        self.lines.append(record.getMessage())
CATCH = Catch()
logging.getLogger("clicky").addHandler(CATCH)
logging.getLogger("clicky").setLevel(logging.DEBUG)

def xw(fid, x, y, w, h, title="Notes", pid=1111, **kw):
    base = dict(frame_id=fid, client_id=fid + 1, viewable=True, x=x, y=y, width=w, height=h, depth=24, pid=pid,
                app_class="app", title=title, workspace=0, types=NORMAL, extents=(0, 0, 0, 0))
    base.update(kw)
    return win.XWindow(**base)

class Fake:
    """trees: what each window-list read returns (the last one repeats); a tree that is an Exception is raised."""
    def __init__(self, picture, trees=((),), active=None, events=None):
        self.picture, self.trees, self.active_id = picture, list(trees), active
        self.grabs, self.reads, self.events = 0, 0, events if events is not None else []
    def sources(self):
        f = self
        def tree(d):
            t = f.trees[min(f.reads, len(f.trees) - 1)]
            f.reads += 1
            f.events.append("list")
            if isinstance(t, Exception):
                raise t
            return t
        def grab(x, y, w, h):
            f.grabs += 1
            f.events.append("grab")
            return f.picture.copy()
        async def helper(pid):
            return None
        return C.Sources(monitors=lambda: MON, open_display=lambda: None, tree=tree, owner=lambda d: None,
                         active=lambda: f.active_id, helper=helper, grab=grab, pixels=lambda *a, **k: None)

def run(coro):
    return asyncio.run(coro)

def scene():
    img = Image.new("RGB", (W, H), "white")
    boxes = {"a": put(img, 43, 20, 100), "b": put(img, 42, 20, 250), "c": put(img, 44, 20, 400)}
    return img, boxes

settings.one_picture = False

# ---- 1. the setting off: the old path; on: the new one
reset()
async def old_look(*a, **k):
    return "OLD"
async def new_look(*a, **k):
    return "NEW"
real_old, real_new = C._look, C._look_one
C._look, C._look_one = old_look, new_look
check_("setting off: look() takes the old path", run(C.look(Fake(Image.new("RGB", (W, H))).sources())) == "OLD")
settings.one_picture = True
check_("setting on: look() takes the new path", run(C.look(Fake(Image.new("RGB", (W, H))).sources())) == "NEW")
C._look, C._look_one = real_old, real_new
from clicky.config import Settings
check_("the setting is off by default", Settings(_env_file=None).one_picture is False)

# ---- 2. one grab, the same picture read and sent
reset()
img, b = scene()
seen = []
def spy_check(image, extra=(), deadline=None, strips=(), private_areas=()):
    seen.append((image.tobytes(), tuple(extra), tuple(private_areas), deadline))
    return O.Picture(image.copy(), True, (), 0)
C.PICTURE_CHECK = spy_check
events = []
C.PIXELS_TAKEN.set(lambda: events.append("taken"))
f = Fake(img, events=events)
shot = run(C.look(f.sources()))
check_("one grab per look", f.grabs == 1, f.grabs)
check_("the pixels-taken hook fires once, right after the grab", events.count("taken") == 1
      and events.index("taken") == events.index("grab") + 1, events)
check_("the window list is read before and after the grab", events[:3] == ["list", "grab", "taken"] and "list" in events[3:])
check_("the picture OCR read is the grab, byte for byte", len(seen) == 1 and seen[0][0] == img.tobytes())
check_("the picture sent is the one OCR read, byte for byte", shot.local_image().tobytes() == seen[0][0])
check_("the Shot is sendable, no retake, the fallback path", shot.sendable and shot.retakes == 0 and shot.path == check.FALLBACK)
check_("the OCR deadline is inside the look limit", seen[0][3] is not None and seen[0][3] <= time.monotonic() + C.LOOK_LIMIT_S)

# ---- 3. a window list that changes, fails or is missing never retakes or blacks the picture
reset()
img, b = scene()
calm = (xw(10, 0, 0, 300, 300),)
moved = (xw(10, 50, 50, 300, 300, title="Sign in - My Bank"),)
f = Fake(img, trees=[calm, moved, calm, moved])
shot = run(C.look(f.sources()))
check_("a list that changes mid-look: still one grab, no retake", f.grabs == 1 and shot.retakes == 0)
check_("a list that changes mid-look: the picture is not black and is sendable",
      shot.sendable and not all_black(shot.local_image()) and intact(shot.local_image(), img, b["c"]))
for name, trees in (("raises", [RuntimeError("boom"), RuntimeError("boom")]), ("is None", [None, None]),
                    ("raises after the grab", [calm, RuntimeError("boom")])):
    reset()
    f = Fake(img, trees=trees)
    shot = run(C.look(f.sources()))
    check_(f"a list that {name}: one grab, a sendable picture, not black",
          f.grabs == 1 and shot.sendable and not all_black(shot.local_image()) and shot.retakes == 0)
reset()
flood = [tuple(xw(10 + i, i, i, 50, 50, title=f"w{i}") for i in range(1 + n % 3)) for n in range(40)]
f = Fake(img, trees=flood)
shot = run(C.look(f.sources()))
check_("a flood of changes: one grab, sendable", f.grabs == 1 and shot.sendable)

# ---- 4. hint boxes are black, the rest is intact
reset()
img, b = scene()
own = xw(50, 200, 300, 150, 100, title="Clicky", pid=ME)
f = Fake(img, trees=[(own,), (own,)])
shot = run(C.look(f.sources()))
out = shot.local_image()
check_("Zov's own window (a hint box) is black", black(out, (200, 300, 150, 100)))
check_("what the hints don't cover stays", intact(out, img, b["a"]) and intact(out, img, b["c"]))
check_("the Shot counts the hints (numbers only)", shot.box_counts[1] >= 1)

# ---- 5. the deadline: only the stuck cells are black, the rest is sent
reset()
O.CHUNK_PX = 1
img, b = scene()
BEHAVE["late_on"] = 42
f = Fake(img)
shot = run(C.look(f.sources()))
out = shot.local_image()
check_("deadline: still sendable, one grab", shot.sendable and f.grabs == 1)
check_("deadline: the stuck cell and the one after it are black", black(out, b["b"]) and black(out, b["c"]))
check_("deadline: the cell already read stays", intact(out, img, b["a"]))
check_("deadline: the picture is not all black", not all_black(out))

# ---- 6. nothing usable, failed OCR and a strong finding with no box send nothing
reset()
img, b = scene()
BEHAVE["late_on"] = 43   # the very first cell is stuck, so is everything after it: nothing was read
shot = run(C.look(Fake(img).sources()))
check_("nothing read in time: not sendable, all black", not shot.sendable and all_black(shot.local_image()))
check_("nothing read in time: the bubble says it was not checked", C.NOTE_NOT_CHECKED in shot.note())
reset()
BEHAVE["error"] = O.OcrError("tesseract can't run")
shot = run(C.look(Fake(img).sources()))
check_("failed OCR: not sendable, all black", not shot.sendable and all_black(shot.local_image()))
reset()
saved_region = O.check_region
O.check_region = lambda *a, **k: O.Region((), "password dots", (), 1, 0, 0, 1, (), 1)
shot = run(C.look(Fake(img).sources()))
O.check_region = saved_region
check_("a strong finding with no box: not sendable, all black", not shot.sendable and all_black(shot.local_image()))
reset()
def boom(*a, **k):
    raise KeyError("a bug with secret words")
C.PICTURE_CHECK = boom
CATCH.lines.clear()
shot = run(C.look(Fake(img).sources()))
check_("a crash in the check: not sendable, the log has the type only",
      not shot.sendable and any("KeyError" in m for m in CATCH.lines) and not any("secret" in m for m in CATCH.lines))
reset()
def grab_fails(x, y, w, h):
    raise RuntimeError("no screen")
src = Fake(img).sources()
src.grab = grab_fails
try:
    run(C.look(src))
    raised = False
except Exception:
    raised = True
check_("a grab that fails raises (no picture, so nothing is sent)", raised)

# ---- 7. check_target with strong boxes (option A)
reset()
img = Image.new("RGB", (W, H), "white")
put(img, 40, 20, 100)
dots = put(img, 41, 20, 116)       # a strong finding: password dots under a label
target_in = xw(10, 0, 80, 300, 100, title="Notes")        # holds the dots
target_out = xw(30, 0, 400, 300, 100, title="Notes")      # does not
async def target(window, extra=()):
    f = Fake(img, trees=[(window, *extra)] * 4, active=window.client_id)
    return await C.check_target(window.client_id, window.pid, f.sources())
t_in = run(target(target_in))
check_("check_target: a strong finding inside the target window makes it private",
      t_in.private and t_in.category == C.PRIVATE_CONTENT and not t_in.may_type, (t_in.verdict, t_in.category))
t_out = run(target(target_out))
check_("check_target: a strong finding elsewhere leaves the target alone", not t_out.private and t_out.shot is not None
      and t_out.shot.sendable, (t_out.verdict, t_out.category))
shot = t_out.shot
check_("check_target: the try's Shot holds the strong box (local only)", len(shot.strong_boxes) >= 1)

# ---- 8. strong boxes never leave: payload, notes, reasons, repr, logs
reset()
CATCH.lines.clear()
f = Fake(img, trees=[(target_in,)] * 3)
shot = run(C.look(f.sources()))
box = shot.strong_boxes[0]
numbers = ", ".join(str(n) for n in box)
spots = [str(tuple(b)) for b in shot.strong_boxes]
screens = shot.screens(1, 75, 1600)
payload_text = " ".join([shot.note(), shot.ocr_why, repr(shot), repr(screens), repr(shot.pixels)] +
                        [repr(vars(s)) if hasattr(s, "__dict__") else repr(s) for s in screens])
log_text = "\n".join(CATCH.lines)
check_("strong boxes: the Shot has them locally", len(shot.strong_boxes) >= 1 and all(len(x) == 4 for x in shot.strong_boxes))
check_("strong boxes: not in the note, the reasons, the repr or the encoded screens",
      numbers not in payload_text and not any(s in payload_text for s in spots) and "strong_boxes" not in payload_text)
check_("strong boxes: the sent image is only an encoded image object (bytes), no box data beside it",
      all(type(s.image_data) is bytes or type(s.image_data).__name__ == "ClearedImage" for s in screens))
check_("strong boxes: not in the log (no coordinates, not the name)",
      numbers not in log_text and not any(s in log_text for s in spots) and "strong_boxes" not in log_text)
check_("strong boxes: the log has a count only", any("one picture:" in m and " strong," in m for m in CATCH.lines))

# ---- 9. source scan: the new code has no retake, fingerprint or _same_screen; the old one is untouched
new_code = "\n".join(inspect.getsource(f_) for f_ in (C._look_one, C._picture_step, C._grab_one, C._read_list, C._shifted,
                                                    C._strong_inside))
for word in ("retake", "fingerprint", "_same_screen", "all_black"):
    check_(f"source scan: the new code has no '{word}'", word not in new_code)
check_("the old look still has its retake and its race check", "_same_screen" in inspect.getsource(C._look)
      and "retake" in inspect.getsource(C._look))
check_("the dispatch is one line in look()", inspect.getsource(C.look).count("_look_one") == 1)

settings.one_picture = False
print(f"{sum(PASS)}/{len(PASS)} passed")
