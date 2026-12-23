"""Privacy B3: the look and the mask (plan-privacy §4 steps 1–4): fake X11 trees, fake screen grabs and
fake compositor pixmaps only. No real screen is read, no network, nothing typed."""
import asyncio, io, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.acting import windows as WN
from clicky.privacy import capture as C, check as K, gate as G, mask as M
from clicky.screen.monitors import MonitorInfo

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
def run(c): return asyncio.run(c)

W_, H_ = 1920, 1080
MON = [MonitorInfo(1, 0, 0, W_, H_)]
NORMAL = (K.NORMAL_TYPE,)
def xw(fid, x, y, w, h, title="notes - Mousepad", pid=None, override=False, viewable=True, depth=24, workspace=0,
       types=NORMAL, opacity=None, client=True):
    return WN.XWindow(fid, fid + 1 if client and not override else (None if not client else fid), viewable=viewable,
                      x=x, y=y, width=w, height=h, depth=depth, override=override, opacity=opacity,
                      extents=(0, 0, 0, 0), pid=pid or (5000 + fid), app_class="App", title=title,
                      workspace=workspace, types=types if not override else ())
COLOURS = {}
def colour(fid):
    return COLOURS.setdefault(fid, ((fid * 47) % 200 + 40, (fid * 91) % 200 + 40, (fid * 13) % 200 + 40))
def screen_of(tree, size=(W_, H_)):
    """What X shows: each viewable window painted in stacking order (bottom first)."""
    img = Image.new("RGB", size, (1, 2, 3))
    d = ImageDraw.Draw(img)
    for w in tree or ():
        if w.viewable and not w.input_only:
            d.rectangle((w.x, w.y, w.x + w.width - 1, w.y + w.height - 1), fill=colour(w.frame_id))
    return img

class Fake:
    """A fake X11 + screen. `trees`: the tree for each read in order (the last one repeats)."""
    def __init__(self, trees, owner=None, pixel_fail=(), active=None, helper=None, grab_delay=0.0):
        self.trees, self.owner_id, self.pixel_fail = list(trees), owner, set(pixel_fail)
        self.reads, self.pixel_reads, self.grabs, self.active_id, self.helper_answer = 0, [], 0, active, helper
        self.grab_delay = grab_delay
        self.now = self.trees[0]
    def sources(self):
        f = self
        def tree(d):
            t = f.trees[min(f.reads, len(f.trees) - 1)]; f.reads += 1; f.now = t; return t
        def pixels(d, fid, w, h, name_only=False):
            if fid in f.pixel_fail: raise RuntimeError("not redirected")
            if name_only: return None
            f.pixel_reads.append(fid)
            return Image.new("RGB", (w, h), colour(fid))
        async def helper(pid): return f.helper_answer
        def grab(x, y, w, h):
            import time; time.sleep(f.grab_delay); f.grabs += 1
            return screen_of(f.now, (w, h))
        return C.Sources(monitors=lambda: MON, open_display=lambda: None, tree=tree, owner=lambda d: f.owner_id,
                         active=lambda: f.active_id, helper=helper, grab=grab, pixels=pixels)

seen_ocr = []
def ocr_ok(image, look):
    seen_ocr.append(image.size); return C.OcrResult(True)
def px(shot, x, y): return shot.local_image().getpixel((x, y))
def all_black(shot, box, grow=0):
    img = shot.local_image(); x, y, w, h = box
    pts = [(x - grow, y - grow), (x + w - 1 + grow, y + h - 1 + grow), (x + w // 2, y + h // 2), (x - grow, y + h // 2)]
    return all(img.getpixel(p) == (0, 0, 0) for p in pts if 0 <= p[0] < img.size[0] and 0 <= p[1] < img.size[1])

# ---------------------------------------------------------------- fallback path (no compositor)
C.OCR_CHECK = ocr_ok
def ocr_fail(image, look):
    return C.OcrResult(False, "test: the OCR check failed")
DESK = xw(1, 0, 0, W_, H_, title="Desktop", types=("_NET_WM_WINDOW_TYPE_DESKTOP",))
CLEAR_A = xw(10, 100, 100, 600, 400)
PRIV_ABOVE = xw(20, 500, 300, 300, 200, title="Sign in - My Bank")  # above CLEAR_A, overlapping
CLEAR_B = xw(30, 1000, 100, 600, 500)
PRIV_BELOW = xw(25, 1200, 300, 200, 150, title="Online banking - account")  # below CLEAR_B, fully covered
POPUP = xw(40, 150, 150, 120, 80, override=True)  # an override-redirect pop-up over CLEAR_A
OTHER_WS = xw(50, 50, 700, 400, 300, viewable=False, workspace=2)  # another workspace (xfwm4 unmaps)
tree = (DESK, CLEAR_A, PRIV_ABOVE, PRIV_BELOW, CLEAR_B, POPUP, OTHER_WS)
f = Fake([tree])
shot = run(C.look(f.sources()))
check("fallback: no compositor → the screen-grab path", shot.path == K.FALLBACK and f.grabs == 1)
check("fallback: a private window ABOVE a clear one is black (frame + 8 px)", all_black(shot, (PRIV_ABOVE.x, PRIV_ABOVE.y, PRIV_ABOVE.width, PRIV_ABOVE.height), 8))
check("fallback: a private window BELOW a clear one is black too (frame + 8 px, over-blacking)",
      all_black(shot, (PRIV_BELOW.x, PRIV_BELOW.y, PRIV_BELOW.width, PRIV_BELOW.height), 8))
check("fallback: the margin ends at 8 px", px(shot, PRIV_ABOVE.x - 9, PRIV_ABOVE.y + 10) == colour(CLEAR_A.frame_id))
check("fallback: an override-redirect pop-up over a clear window is black", all_black(shot, (POPUP.x, POPUP.y, POPUP.width, POPUP.height)))
img, grab = shot.local_image(), screen_of(tree)
exact = all(img.getpixel(p) == grab.getpixel(p) for p in [(110, 110), (690, 120), (300, 480), (1010, 110), (1590, 590), (1100, 550)])
check("fallback: clear windows match the grab pixel for pixel elsewhere", exact)
check("fallback: the desktop is black where no window covers it", px(shot, 1800, 1000) == (0, 0, 0) and px(shot, 5, 5) == (0, 0, 0))
check("fallback: a window on another workspace doesn't paint", px(shot, 100, 800) == (0, 0, 0))
check("fallback: the bubble note says part of the screen was hidden", C.NOTE_HIDDEN in shot.note())
check("full size: the OCR check got the full-size masked image", seen_ocr[-1] == (W_, H_))
scr = shot.screens(1, 75, 1600)
check("full size: the shrink to 1600 px happens only after masking (encoded screen is 1600 wide)",
      len(scr) == 1 and type(scr[0].image_data) is G.ClearedImage and scr[0].width_pixels == 1600 and seen_ocr[-1][0] == 1920)
dec = Image.open(io.BytesIO(scr[0].image_data)).convert("RGB")
s = 1600 / 1920
inner = [(int((PRIV_ABOVE.x + 30) * s), int((PRIV_ABOVE.y + 30) * s)), (int((PRIV_ABOVE.x + 150) * s), int((PRIV_ABOVE.y + 100) * s)),
         (int((POPUP.x + 60) * s), int((POPUP.y + 40) * s)), (int(1800 * s), int(1000 * s))]
check("JPEG: inside black areas every channel stays ≤ 8 after encoding", all(max(dec.getpixel(p)) <= 8 for p in inner),
      [dec.getpixel(p) for p in inner])
check("a region of the same look is an encoded cleared image", type(shot.region(100, 100, 300, 200).image_data) is G.ClearedImage)
reg = shot.region(PRIV_ABOVE.x, PRIV_ABOVE.y, 100, 100)
check("a region over a private window is black", max(Image.open(io.BytesIO(reg.image_data)).convert("RGB").getpixel((50, 50))) <= 8)

# unchecked kinds, see-through, fail closed
DIALOG = xw(60, 300, 600, 200, 100, types=("_NET_WM_WINDOW_TYPE_DIALOG",))
SEE = xw(70, 800, 650, 200, 200, depth=32)
FADE = xw(80, 1100, 650, 200, 200, opacity=0x80000000)
NOTITLE = xw(90, 1400, 650, 200, 200, title="")
# a compositor runs but one pixmap can't be named: the fallback path, see-through windows not proven opaque
look2 = run(C.look(Fake([(DESK, CLEAR_A, DIALOG, SEE, FADE, NOTITLE)], owner=999, pixel_fail={CLEAR_A.frame_id}).sources()))
check("a compositor in doubt → fallback", look2.path == K.FALLBACK)
for name, w in [("a dialog", DIALOG), ("a 32-bit window (compositor running, not proven)", SEE),
                ("a reduced-opacity window (compositor running, not proven)", FADE),
                ("a window with an empty title (fail closed)", NOTITLE)]:
    check(f"fallback: {name} is black", all_black(look2, (w.x, w.y, w.width, w.height)))
f_comp = Fake([(DESK, CLEAR_A, SEE)], owner=999, pixel_fail={SEE.frame_id})
look3 = run(C.look(f_comp.sources()))
check("fallback after doubt (a pixmap can't be named): a 32-bit window is black (not proven opaque)",
      look3.path == K.FALLBACK and all_black(look3, (SEE.x, SEE.y, SEE.width, SEE.height)))
check("fallback with no compositor: a 32-bit window counts as opaque and shows",
      px(run(C.look(Fake([(DESK, CLEAR_A, SEE)]).sources())), SEE.x + 50, SEE.y + 50) == colour(SEE.frame_id))
look4 = run(C.look(Fake([None]).sources()))
check("the X11 tree unreadable → the whole image black, with a note",
      look4.look.all_black and look4.local_image().getbbox() is None and C.NOTE_NO_TREE in look4.note())

# ---------------------------------------------------------------- own-pixels path (compositor proven)
f = Fake([tree], owner=999)
shot = run(C.look(f.sources()))
check("own pixels: a proven compositor → the own-pixels path, no screen grab", shot.path == K.OWN_PIXELS and f.grabs == 0)
check("own pixels: private windows above and below a clear window are never read",
      PRIV_ABOVE.frame_id not in f.pixel_reads and PRIV_BELOW.frame_id not in f.pixel_reads)
check("own pixels: unchecked windows (pop-up) and the desktop are never read",
      POPUP.frame_id not in f.pixel_reads and DESK.frame_id not in f.pixel_reads)
check("own pixels: a private window above a clear one is black", all_black(shot, (PRIV_ABOVE.x, PRIV_ABOVE.y, PRIV_ABOVE.width, PRIV_ABOVE.height)))
check("own pixels: a hidden private window behind the front window leaves the front window fully painted",
      all(px(shot, x, y) == colour(CLEAR_B.frame_id) for x, y in [(1200, 300), (1300, 400), (1399, 449), (1195, 295)]))
check("own pixels: the pop-up over a clear window is black", all_black(shot, (POPUP.x, POPUP.y, POPUP.width, POPUP.height)))
SEE_CLEAR = xw(75, 1300, 700, 200, 200, depth=32)
class Alpha(Fake):
    def sources(self):
        s = super().sources(); base = s.pixels
        def pixels(d, fid, w, h, name_only=False):
            out = base(d, fid, w, h, name_only)
            if fid == SEE_CLEAR.frame_id and out is not None:  # what the X server hands back: RGB, alpha dropped
                out = Image.new("RGBA", (w, h), (200, 10, 10, 40)).convert("RGB")
            return out
        s.pixels = pixels; return s
f = Alpha([(DESK, CLEAR_B, SEE_CLEAR)], owner=999)
shot = run(C.look(f.sources()))
inside_both = (SEE_CLEAR.x + 20, SEE_CLEAR.y + 20)  # where SEE_CLEAR overlaps CLEAR_B
check("own pixels: a 32-bit clear window is drawn opaque from its own pixels (alpha dropped), never what's under it",
      shot.path == K.OWN_PIXELS and px(shot, *inside_both) == (200, 10, 10) and px(shot, 1450, 850) == (200, 10, 10))
f = Fake([tree], owner=999, pixel_fail={CLEAR_A.frame_id})
shot = run(C.look(f.sources()))
check("own pixels in doubt (one pixmap can't be named) → the look is redone on the fallback path, never a mix",
      shot.path == K.FALLBACK and f.grabs == 1)
class OwnerFlips(Fake):
    def sources(self):
        s = super().sources(); n = [0]
        def owner(d):
            n[0] += 1; return 999 if n[0] <= 2 else 1000
        s.owner = owner; return s
f = OwnerFlips([tree], owner=999)
shot = run(C.look(f.sources()))
check("own pixels: the compositor owner changing during the look → fallback", shot.path == K.FALLBACK and f.grabs == 1)

# ---------------------------------------------------------------- race
MOVED = tuple(xw(w.frame_id, w.x + 5, w.y, w.width, w.height, w.title) if w.frame_id == CLEAR_A.frame_id else w for w in tree)
f = Fake([tree, MOVED, MOVED, MOVED])
shot = run(C.look(f.sources()))
check("race: a tree that changes once → one retake, then a normal look", shot.retakes == 1 and not shot.look.all_black and f.grabs == 2)
f = Fake([tree, MOVED, tree, MOVED])
shot = run(C.look(f.sources()))
check("race: a tree that changes twice → the whole image black and a note",
      shot.look.all_black and shot.local_image().getbbox() is None and C.NOTE_RACE in shot.note())
RETITLED = tuple(xw(w.frame_id, w.x, w.y, w.width, w.height, "Sign in") if w.frame_id == CLEAR_B.frame_id else w for w in tree)
f = Fake([tree, RETITLED, RETITLED])
shot = run(C.look(f.sources()))
check("race: a title that changes during the look → retaken with the new verdict (now black)",
      shot.retakes == 1 and all_black(shot, (CLEAR_B.x, CLEAR_B.y, CLEAR_B.width, CLEAR_B.height)))

# ---------------------------------------------------------------- N2 and the time limit
C.OCR_CHECK = ocr_fail
shot = run(C.look(Fake([tree]).sources()))
check("N2: with the OCR check failing, the look isn't sendable and no screen is encoded",
      not shot.sendable and shot.screens(1) == [] and shot.region(0, 0, 100, 100) is None)
check("N2: the note says no screenshot was sent", C.NOTE_NOT_CHECKED in shot.note())
check("N2: the masked image still exists locally (for the by-hand check)", shot.local_image().size == (W_, H_))
def boom(image, look): raise RuntimeError("tesseract crashed")
C.OCR_CHECK = boom
check("N2: an OCR check that raises → not sendable", not run(C.look(Fake([tree]).sources())).sendable)
C.OCR_CHECK = ocr_ok
slow = run(C.look(Fake([tree], grab_delay=0.6).sources(), limit_s=0.3))
check("look time limit: a look past the limit sends nothing (black, not sendable, note)",
      not slow.sendable and slow.local_image().getbbox() is None and C.NOTE_TOO_SLOW in slow.note())
check("the look time limit is 15 s (the OCR backstop)", C.LOOK_LIMIT_S == 15.0)
C.OCR_CHECK = ocr_fail
check("production OCR step is the real check", C.ocr_check.__name__ == "ocr_check")

# ---------------------------------------------------------------- the mask functions alone
look = K.Look((K.Verdict(1, 2, K.PRIVATE, "banking", None),))
check("mask: a private window whose position can't be read blacks the whole image",
      M.fallback(Image.new("RGB", (50, 50), (9, 9, 9)), (0, 0), K.Look((K.Verdict(5, 6, K.CLEAR, box=(0, 0, 50, 50)),) + look.verdicts)).getbbox() is None)
check("mask: own pixels missing for a painted window → None (fallback)",
      M.own_pixels((50, 50), (0, 0), K.Look((K.Verdict(5, 6, K.CLEAR, box=(0, 0, 50, 50)),)), {}) is None)
check("mask: own pixels of the wrong size → None (fallback)",
      M.own_pixels((50, 50), (0, 0), K.Look((K.Verdict(5, 6, K.CLEAR, box=(0, 0, 50, 50)),)), {5: Image.new("RGB", (40, 50))}) is None)

# ---------------------------------------------------------------- 3.5 fresh looks for every crop (S50)
C.OCR_CHECK = ocr_ok
looks = []
state = {"tree": tree}
real_look = C.look
def counting_look(sources=None, limit_s=C.LOOK_LIMIT_S):
    looks.append(state["tree"])
    return real_look(Fake([state["tree"]]).sources(), limit_s)
C.look = counting_look
r1 = C.cleared_region(CLEAR_B.x, CLEAR_B.y, CLEAR_B.width, CLEAR_B.height)
r2 = C.cleared_region(CLEAR_B.x, CLEAR_B.y, CLEAR_B.width, CLEAR_B.height)
check("crops: each region request takes its own fresh look", len(looks) == 2 and r1 and r2)
c1 = C.cleared_closeup((PRIV_ABOVE.x + 10, PRIV_ABOVE.y + 10, 240, 160), (PRIV_ABOVE.x + 130, PRIV_ABOVE.y + 90))
check("crops: a close-up takes its own fresh look too", len(looks) == 3 and type(c1) is G.ClearedImage)
dec = Image.open(io.BytesIO(c1)).convert("RGB")
check("crops: a private window inside the close-up area is black in the crop (away from the ring)", max(dec.getpixel((20, 20))) <= 8)
check("crops: the close-up carries Clicky's ring (drawn by the gate)", dec.getpixel((120 + 9, 80))[0] > 150)
state["tree"] = RETITLED  # CLEAR_B turned private after the previous look
r3 = C.cleared_region(CLEAR_B.x, CLEAR_B.y, CLEAR_B.width, CLEAR_B.height)
d3 = Image.open(io.BytesIO(r3.image_data)).convert("RGB")
check("crops: a window that turned private after the previous look is black in the new crop",
      len(looks) == 4 and max(d3.getpixel((d3.size[0] // 2, d3.size[1] // 2))) <= 8)
sc = C.cleared_screens(1)
check("screens: a fresh look, encoded cleared images, with the look's note", len(looks) == 5 and sc and type(sc[0].image_data) is G.ClearedImage
      and C.NOTE_HIDDEN in sc.note)
C.OCR_CHECK = ocr_fail
w = C.cleared_region(0, 0, 100, 100)
check("N2: a region request with the OCR check failing gives nothing (falsy, with the note)", not w and C.NOTE_NOT_CHECKED in w.note)
check("N2: a close-up with the OCR check failing gives nothing (no click)", C.cleared_closeup((0, 0, 240, 160), (120, 80)) is None)
check("N2: whole screens with the OCR check failing: none, with the note", list(C.cleared_screens(1)) == [] and C.NOTE_NOT_CHECKED in C.cleared_screens(1).note)
C.look = real_look

# ---------------------------------------------------------------- static scan: nothing outside privacy grabs the screen
import ast, pathlib
root = pathlib.Path(sys.argv[1], "clicky")
bad_imports, bad_calls, monitors_grab = [], [], []
for f in sorted(root.rglob("*.py")):
    rel = f.relative_to(root).as_posix()
    tree_ = ast.parse(f.read_text())
    for node in ast.walk(tree_):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "mss" for a in node.names) \
                or isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "mss":
            if not rel.startswith("privacy/") and rel not in ("screen/monitors.py", "screen/capture.py"):
                bad_imports.append(rel)
        name = None
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
        if isinstance(node, (ast.ImportFrom,)):
            for a in node.names:
                if a.name in ("raw_grab", "capture_all_screens", "capture_region") and not rel.startswith("privacy/"):
                    bad_calls.append(f"{rel} imports {a.name}")
        if name in ("raw_grab", "capture_all_screens", "capture_region") and not rel.startswith("privacy/") and rel != "screen/capture.py":
            bad_calls.append(f"{rel} calls {name}")
        if rel == "screen/monitors.py" and name in ("grab", "rgb", "frombytes", "shot"):
            monitors_grab.append(name)
check("static scan: no module outside clicky/privacy/ imports mss (monitors.py the one named exception; screen/capture.py holds the raw grab)",
      not bad_imports, bad_imports)
check("static scan: nothing outside clicky/privacy/ calls or imports the raw grab (hands/desktop.py included)", not bad_calls, bad_calls)
cap_src = (root / "screen/capture.py").read_text()
check("static scan: the old unmasked capture_all_screens / capture_region are gone",
      "def capture_all_screens" not in cap_src and "def capture_region" not in cap_src)
check("static scan: screen/monitors.py never grabs or reads pixels", not monitors_grab, monitors_grab)
check("static scan: hands/desktop.py has no grab of its own", "mss" not in (root / "hands/desktop.py").read_text()
      and "def grab" not in (root / "hands/desktop.py").read_text())

print(f"{sum(PASS)}/{len(PASS)} passed")
