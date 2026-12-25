"""Reading windows and drawing marks: acting/windows.py (workspace and hidden fields), the helper's
`elements` command, clicky/hands/marks.py.

Fakes only: a fake Xlib display, a fake AT-SPI tree for the helper, generated images. No X, no D-Bus,
no input, no network."""
import importlib.util, io, os, sys
from pathlib import Path
from types import SimpleNamespace as NS
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["GEMINI_API_KEY"] = "fake"
import Xlib.display
from PIL import Image
from clicky.acting import windows as W
from clicky.hands import marks as M
from clicky.privacy import gate as G

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ====================================================================== a fake X server
ALL = 0xFFFFFFFF
class Prop:
    def __init__(self, value): self.value = value

class FakeXWin:
    def __init__(self, x, wid): self.x, self.wid = x, wid
    def _w(self): return self.x.wins.get(self.wid)
    def get_full_property(self, atom, kind):
        if self.wid == "root":
            v = self.x.root.get(atom)
        else:
            w = self._w()
            if w is None: raise RuntimeError("BadWindow")
            v = w.get(atom)
        return None if v is None else Prop(v)
    def get_wm_class(self): return ("inst", self._w()["class"])
    def get_geometry(self): w = self._w(); return NS(width=w["w"], height=w["h"])
    def translate_coords(self, root, x, y): w = self._w(); return NS(x=-w["x"], y=-w["y"])

class FakeX:
    """Just enough of Xlib.display.Display for windows.py. Records any send_event (none allowed)."""
    def __init__(self, root=None, wins=None):
        self.root, self.wins, self.sent, self.closed = root or {}, wins or {}, [], 0
    def intern_atom(self, name): return name
    def create_resource_object(self, kind, wid): return FakeXWin(self, wid)
    def screen(self):
        root = FakeXWin(self, "root")
        root.send_event = lambda *a, **k: self.sent.append(a)
        return NS(root=root)
    def sync(self): pass
    def close(self): self.closed += 1

def xwin(wid, pid, cls, title, desk=None, hidden=False, kind="_NET_WM_WINDOW_TYPE_NORMAL", skip=False,
         x=0, y=0, w=800, h=600):
    states = (["_NET_WM_STATE_HIDDEN"] if hidden else []) + (["_NET_WM_STATE_SKIP_TASKBAR"] if skip else [])
    d = {"_NET_WM_PID": [pid] if pid else None, "_NET_WM_NAME": title.encode(), "class": cls,
         "_NET_WM_WINDOW_TYPE": [kind], "_NET_WM_STATE": states, "x": x, "y": y, "w": w, "h": h,
         "_NET_WM_DESKTOP": None if desk is None else [desk]}
    return wid, d

def use_x(fx):
    Xlib.display.Display = lambda *a, **k: fx

REAL_DISPLAY = Xlib.display.Display

# ====================================================================== windows.py: workspace + hidden
fx = FakeX({}, dict([xwin(11, 501, "xed", "Notes", 2), xwin(12, 502, "firefox", "Page", ALL),
                     xwin(13, 503, "xfce4-terminal", "Term", 0, hidden=True), xwin(14, 504, "zenity", "Form", None)]))
info = {i: W._read(fx, i) for i in (11, 12, 13, 14)}
check("a window on workspace 3 reads workspace 2 (0-based)", info[11].workspace == 2, info[11])
check("a sticky window (0xFFFFFFFF) reads STICKY = -1", info[12].workspace == W.STICKY == -1, info[12])
check("a minimized window reads hidden", info[13].hidden and info[13].workspace == 0)
check("not minimized reads not hidden", not info[11].hidden and not info[12].hidden)
check("no _NET_WM_DESKTOP reads None (unreadable), never a guess", info[14].workspace is None)
check("old fields still read the same", (info[11].window_id, info[11].pid, info[11].app_class, info[11].title)
      == (11, 501, "xed", "Notes"))
old = W.WindowInfo(5, 6, "c", "t", 1, 2, 3, 4)
check("old positional WindowInfo still builds, new fields default", old.workspace is None and old.hidden is False)
check("as_target unchanged by the new fields", info[11].as_target() == W.WindowInfo(
    11, 501, "xed", "Notes", 0, 0, 800, 600).as_target())
# ====================================================================== the helper: `elements` on a fake AT-SPI tree
spec = importlib.util.spec_from_file_location("atspi_helper_h2", os.path.join(sys.argv[1], "clicky/writing/atspi_helper.py"))
HP = importlib.util.module_from_spec(spec); spec.loader.exec_module(HP)

ST = NS(EDITABLE="editable", SHOWING="showing", VISIBLE="visible", SENSITIVE="sensitive", FOCUSED="focused",
        ACTIVE="active", MULTI_LINE="multi_line")
TOUCHED = []
class Node:
    def __init__(self, role, name="", box=(0, 0, 10, 10), states=("showing", "visible", "sensitive"), kids=(),
                 explode=False):
        self.role, self.name, self.box, self.states, self.kids, self.explode = role, name, box, set(states), list(kids), explode
        self.parent = None
        for k in self.kids: k.parent = self
    def get_role_name(self): return self.role
    def get_name(self): return self.name
    def get_state_set(self):
        if self.explode: raise RuntimeError("gone")
        return NS(contains=lambda s: s in self.states)
    def get_child_count(self): return len(self.kids)
    def get_child_at_index(self, i): return self.kids[i] if 0 <= i < len(self.kids) else None
    def get_parent(self): return self.parent
    def get_index_in_parent(self): return self.parent.kids.index(self) if self.parent else -1
def _extents(node, ct):
    if node.box is None: raise RuntimeError("no extents")
    x, y, w, h = node.box; return NS(x=x, y=y, width=w, height=h)
def _touch(name): return lambda *a, **k: TOUCHED.append(name)
FA = NS(StateType=ST, CoordType=NS(SCREEN="screen"), Component=NS(get_extents=_extents, grab_focus=_touch("grab_focus")),
        Action=NS(do_action=_touch("do_action")), Text=NS(get_text=_touch("get_text")))
S = ("showing", "visible", "sensitive")
def win_node(kids, box=(100, 100, 800, 600), name="Scratch form"): return Node("frame", name, box, S, kids)

kept_roles = ["push button", "toggle button", "split button", "button", "link", "page tab", "menu item",
              "check menu item", "radio menu item", "menu", "list item", "tree item", "table row"]
dropped_roles = ["label", "check box", "radio button", "combo box", "slider", "scroll bar", "image", "panel",
                 "heading", "paragraph", "icon", "spin button"]
row = [Node(r, f"N-{r}", (110 + 20 * i, 120, 15, 15)) for i, r in enumerate(kept_roles + dropped_roles)]
entry = Node("entry", "Name", (110, 200, 200, 20), S + ("editable", "focused"))
pw = Node("password text", "Password", (110, 230, 200, 20), S + ("editable",))
term = Node("terminal", "Shell", (110, 260, 400, 100), S)
para = Node("paragraph", "p", (120, 400, 100, 20), S + ("editable",))
rich = Node("document text", "Body", (110, 390, 400, 100), S + ("editable",), [para])
hidden_sub = Node("panel", "", (110, 500, 100, 50), ("visible",), [Node("push button", "Under hidden", (115, 505, 20, 20))])
invisible = Node("push button", "Invisible", (300, 500, 20, 20), ("showing", "sensitive"))
disabled = Node("push button", "Disabled", (330, 500, 20, 20), ("showing", "visible"))
disabled_box = Node("entry", "Disabled box", (360, 500, 60, 20), ("showing", "visible", "editable"))
zero = Node("push button", "Zero", (400, 500, 0, 20))
nobox = Node("push button", "No box", None)
outside = Node("link", "Scrolled out", (110, 2000, 40, 20))
gone = Node("push button", "Gone", (420, 500, 20, 20), explode=True)
deep_btn = Node("push button", "Deep OK", (500, 650, 40, 20))
deep = Node("panel", "", (100, 600, 800, 100), S, [Node("filler", "", (100, 600, 800, 100), S, [deep_btn])])
tree = win_node([Node("panel", "", (100, 100, 800, 600), S, row), entry, pw, term, rich, hidden_sub, invisible,
                 disabled, disabled_box, zero, nobox, outside, gone, deep])
TOUCHED.clear()
out = HP.collect_elements(tree, 2, FA)
names = [e["name"] for e in out["elements"]]
check("elements: ok, window title and frame", out["ok"] and out["window"] == "Scratch form"
      and out["frame"] == [100, 100, 800, 600], out.get("frame"))
for r in kept_roles:
    check(f"elements: role {r!r} listed as a control", any(e["role"] == r and e["kind"] == "control"
                                                           for e in out["elements"]))
for r in dropped_roles:
    check(f"elements: role {r!r} not listed", f"N-{r}" not in names)
by_name = {e["name"]: e for e in out["elements"]}
check("elements: an entry is a box", by_name.get("Name", {}).get("kind") == "box")
check("elements: a password box is a box (role kept, so the guard can refuse it)",
      by_name.get("Password", {}).get("role") == "password text" and by_name["Password"]["kind"] == "box")
check("elements: a terminal is a box", by_name.get("Shell", {}).get("kind") == "box")
check("elements: a rich-text box is one box, its paragraphs left out", "Body" in by_name and "p" not in names)
check("elements: focus flag read", by_name["Name"]["focused"] is True and by_name["Password"]["focused"] is False)
check("elements: nothing under a non-showing object", "Under hidden" not in names)
check("elements: not visible left out", "Invisible" not in names)
check("elements: disabled button left out", "Disabled" not in names)
check("elements: disabled box left out", "Disabled box" not in names)
check("elements: zero size left out", "Zero" not in names)
check("elements: no position left out", "No box" not in names)
check("elements: scrolled out of the window left out", "Scrolled out" not in names)
check("elements: an object that went away is skipped, no crash", "Gone" not in names)
check("elements: found deep in the tree", "Deep OK" in names)
check("elements: reading order (top to bottom, then left to right)",
      [(e["y"], e["x"]) for e in out["elements"]] == sorted((e["y"], e["x"]) for e in out["elements"]))
check("elements: ids name the window index and the child path", by_name["Deep OK"]["id"] == "2:13.0.0"
      and by_name["Name"]["id"] == "2:1", (by_name["Deep OK"]["id"], by_name["Name"]["id"]))
node = tree
for part in by_name["Deep OK"]["id"].split(":")[1].split("."): node = node.get_child_at_index(int(part))
check("elements: an id leads back to the same object", node is deep_btn)
check("elements: each entry has exactly the documented keys", all(set(e) == {"id", "role", "name", "kind", "focused",
      "x", "y", "w", "h"} for e in out["elements"]))
check("elements: read only (no press, focus or text call)", TOUCHED == [], TOUCHED)

many = win_node([Node("push button", f"B{i}", (100 + (i % 30) * 25, 100 + (i // 30) * 25, 20, 20)) for i in range(120)])
out = HP.collect_elements(many, 0, FA)
check(f"elements: capped at {HP.ELEMENT_LIMIT}", len(out["elements"]) == HP.ELEMENT_LIMIT == 80)
check("elements: the cap keeps the first in reading order", out["elements"][0]["name"] == "B0"
      and out["elements"][-1]["name"] == "B79")
long = win_node([Node("link", "x" * 500, (110, 110, 20, 20))])
check("elements: names capped at 200 characters", len(HP.collect_elements(long, 0, FA)["elements"][0]["name"]) == 200)
noframe = win_node([Node("link", "Far", (5000, 5000, 20, 20))], box=None)
out = HP.collect_elements(noframe, 0, FA)
check("elements: no window frame -> positions not filtered, frame null", out["frame"] is None
      and [e["name"] for e in out["elements"]] == ["Far"])
t = iter(range(0, 100000))
out = HP.collect_elements(many, 0, FA, clock=lambda: next(t))
check("elements: the walk stops at its time limit", len(out["elements"]) < 5 and out["ok"], len(out["elements"]))
wide = win_node([Node("panel", "", (100, 100, 800, 600), S, [Node("label", "", (100, 100, 5, 5)) for _ in range(200)])
                 for _ in range(6)] + [Node("push button", "After many", (110, 110, 20, 20))])
check("elements: the walk stops at its scan limit", "After many" not in
      [e["name"] for e in HP.collect_elements(wide, 0, FA)["elements"]])

# helper main: the `elements` command dispatches to list_elements, prints one JSON line
import contextlib, json as _json
HP._atspi = lambda: FA
HP._active_window = lambda pid: ((3, tree), "") if pid == 42 else (None, "the app isn't visible to accessibility")
for argv, want in ((["h", "elements", "42"], True), (["h", "elements", "43"], False)):
    buf = io.StringIO(); sys.argv[1:] = argv[1:] if False else sys.argv[1:]
    saved = sys.argv; sys.argv = argv
    with contextlib.redirect_stdout(buf): HP.main()
    sys.argv = saved
    got = _json.loads(buf.getvalue().strip())
    check(f"helper main `elements` pid {argv[2]}: ok={want}", got.get("ok") is want
          and (not want or got["elements"][0]["id"].startswith("3:")), str(got)[:80])

# ====================================================================== marks.py by pixel
def near(px, want, tol=60): return sum(abs(a - b) for a, b in zip(px[:3], want)) <= tol
base = Image.new("RGB", (400, 300), (10, 10, 10))
mk = [(1, (50, 50, 60, 30)), (12, (200, 100, 80, 40)), (7, (390, 290, 30, 30))]
outi = M.draw_marks(base, mk)
check("marks: the input image is not changed", base.getpixel((80, 65)) == (10, 10, 10))
for n, box in mk[:2]:
    x0, y0, x1, y1 = M.badge_box(n, box, (0, 0), outi.size)
    cx, cy = M.centre(box)
    check(f"marks: badge {n} centred on its element", abs((x0 + x1) / 2 - cx) <= 1 and abs((y0 + y1) / 2 - cy) <= 1)
    check(f"marks: badge {n} filled (pixel)", outi.getpixel((x0 + 1, y0 + 1)) == M.BADGE and outi.getpixel((x1 - 2, y1 - 2)) == M.BADGE)
    inside = [outi.getpixel((x, y)) for x in range(x0, x1) for y in range(y0, y1)]
    check(f"marks: badge {n} carries its digits (white pixels)", any(p[0] > 200 and p[1] > 200 and p[2] > 200 for p in inside))
    check(f"marks: element {n} outlined", outi.getpixel((box[0], box[1] + box[3] // 2)) == M.BADGE)
x0, y0, x1, y1 = M.badge_box(7, mk[2][1], (0, 0), outi.size)
check("marks: a badge at the edge is pushed inside the image", x1 <= 400 and y1 <= 300 and outi.getpixel((x0 + 1, y0 + 1)) == M.BADGE)
wide1 = M.badge_box(1, (0, 0, 40, 40), (0, 0), (500, 500)); wide2 = M.badge_box(80, (0, 0, 40, 40), (0, 0), (500, 500))
check("marks: two-digit badges are wider", wide2[2] - wide2[0] > wide1[2] - wide1[0])
offset = M.draw_marks(Image.new("RGB", (300, 300)), [(3, (1100, 600, 40, 40))], origin=(1000, 500))
bx = M.badge_box(3, (1100, 600, 40, 40), (1000, 500), (300, 300))
check("marks: screen origin subtracted (second monitor)", abs((bx[0] + bx[2]) / 2 - 120) <= 1 and offset.getpixel((bx[0] + 1, bx[1] + 1)) == M.BADGE)
grid = [(i + 1, (10 + (i % 10) * 40, 10 + (i // 10) * 30, 30, 20)) for i in range(90)]
gi = M.draw_marks(Image.new("RGB", (420, 300)), grid)
b80 = M.badge_box(80, grid[79][1], (0, 0), gi.size)
b81 = grid[80][1]
check("marks: capped at 80 (number 80 drawn, 81 not)", gi.getpixel((b80[0] + 1, b80[1] + 1)) == M.BADGE
      and gi.getpixel((b81[0] + 1, b81[1] + 1)) == (0, 0, 0))
big = Image.new("RGB", (2560, 1440), (0, 0, 0))
# B3: the marks are drawn and the image encoded by the gate (Act's own encode is gone)
enc = Image.open(io.BytesIO(G.encode(G.mark(G.from_mask(big, (0, 0), True), G.BADGES, marks=[(5, (1200, 700, 160, 40))]),
                                     80, 1600)))
check("encode: long side 1600, JPEG", enc.size == (1600, 900) and enc.format == "JPEG")
sx, sy = 1280 * 1600 / 2560, 720 * 900 / 1440
bb = M.badge_box(5, (1200, 700, 160, 40), (0, 0), big.size)
s_box = [round(v * 1600 / 2560) for v in bb]
hits = [(x, y) for x in range(s_box[0], s_box[2]) for y in range(s_box[1], s_box[3])
        if near(enc.getpixel((x, y)), M.BADGE, 90)]
check("encode: the badge stays at the scaled centre", hits and abs(sum(x for x, _ in hits) / len(hits) - sx) <= 2
      and abs(sum(y for _, y in hits) / len(hits) - sy) <= 2, (len(hits), s_box))
far = [(x, y) for x in range(0, 1600, 16) for y in range(0, 900, 16) if abs(x - sx) > 60 or abs(y - sy) > 40]
check("encode: no badge colour away from the mark", not any(near(enc.getpixel(p), M.BADGE, 90) for p in far))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
