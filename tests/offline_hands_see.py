"""H2 (plan-hands): seeing, read only. clicky/hands/{desktop,marks}.py, acting/windows.py workspace and
hidden fields, the helper's `elements` command.

Fakes only: a fake Xlib display built from fake_desktop.py, a fake AT-SPI tree for the helper, a fake
helper and a synthetic screenshot for observe. No X, no D-Bus, no input, no network."""
import asyncio, importlib.util, io, logging, os, sys
from pathlib import Path
from types import SimpleNamespace as NS
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["GEMINI_API_KEY"] = "fake"
import Xlib.display
from PIL import Image
from fake_desktop import FakeDesktop
from clicky.acting import windows as W
from clicky.hands import api as A, desktop as D, marks as M
from clicky.hands.api import Action
from dataclasses import replace as dc_replace
from clicky.privacy import capture as PC, gate as G
from clicky.screen.monitors import MonitorInfo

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

def from_fake_desktop(fd):
    """The fake desktop seen through a fake X server, as xfwm4 would publish it."""
    wins = dict(xwin(w.wid, w.pid, w.app, w.title, ALL if w.workspace == -1 else w.workspace, w.minimized,
                     x=w.x, y=w.y, w=w.w, h=w.h) for w in fd.windows)
    root = {"_NET_CLIENT_LIST_STACKING": [w.wid for w in fd.windows], "_NET_NUMBER_OF_DESKTOPS": [fd.workspace_count],
            "_NET_CURRENT_DESKTOP": [fd.current], "_NET_ACTIVE_WINDOW": [fd.active or 0]}
    return FakeX(root, wins)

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
check("Write's window limit unchanged", W.WINDOW_LIMIT == 20)

for root, want, why in (
    ({"_NET_NUMBER_OF_DESKTOPS": [4], "_NET_CURRENT_DESKTOP": [2]}, (2, 4), "normal"),
    ({"_NET_NUMBER_OF_DESKTOPS": [4], "_NET_CURRENT_DESKTOP": [7]}, (None, 4), "current out of range"),
    ({"_NET_NUMBER_OF_DESKTOPS": [4]}, (None, 4), "no current"),
    ({"_NET_CURRENT_DESKTOP": [0]}, (None, 0), "no count"),
    ({}, (None, 0), "nothing"),
):
    fx = FakeX(root); use_x(fx)
    got = W.workspaces()
    check(f"workspaces(): {why}", got == want, got)
    check(f"workspaces(): {why}: read only, display closed", fx.sent == [] and fx.closed == 1)
def broken(*a, **k): raise RuntimeError("no X")
Xlib.display.Display = broken
check("workspaces(): no X reads (None, 0)", W.workspaces() == (None, 0))

# ====================================================================== desktop.list_windows from the fake desktop
fd = FakeDesktop(workspaces=4)
fw = [fd.add_window("xed", "Notes", workspace=0), fd.add_window("firefox", "Page", workspace=1),
      fd.add_window("xfce4-panel-like", "Sticky clock", workspace=-1),
      fd.add_window("xfce4-terminal", "Term", workspace=3, minimized=True)]
fd.focus(fw[0].wid); fd.events.clear()
fx = from_fake_desktop(fd); use_x(fx)
refs = D.list_windows()
by = {r.id: r for r in refs}
check("list_windows lists every fake window", set(by) == {w.wid for w in fw}, len(refs))
for w in fw:
    r = by.get(w.wid)
    check(f"{w.title!r}: right workspace ({w.workspace})", r is not None and r.workspace == w.workspace,
          r and r.workspace)
    check(f"{w.title!r}: minimized flag right", r is not None and r.minimized == w.minimized)
    check(f"{w.title!r}: pid and class carried", r is not None and (r.pid, r.app_class) == (w.pid, w.app))
check("the sticky window is -1 (every workspace)", by[fw[2].wid].workspace == -1)
check("no window is marked opened_by_clicky in H2", not any(r.opened_by_clicky for r in refs))
check("top of the stack first", refs[0].id == fw[-1].wid)
check("matches the fake desktop's own listing", sorted((r.id, r.workspace, r.minimized) for r in refs)
      == sorted((t[0], t[1], t[5]) for t in fd.list_windows()))
check("listing sent nothing to X and the fake desktop saw no event", fx.sent == [] and fd.events == [])
fx2 = FakeX(fx.root | {"_NET_CLIENT_LIST_STACKING": [11, 12]},
            dict([xwin(11, os.getpid(), "clicky", "Clicky bubble", 0), xwin(12, 777, "xed", "N", 0)]))
use_x(fx2)
check("Clicky's own windows are never listed", [r.id for r in D.list_windows()] == [12])
fx3 = FakeX({"_NET_CLIENT_LIST_STACKING": list(range(100, 170))},
            dict(xwin(i, 1000 + i, "xed", f"W{i}", 0) for i in range(100, 170)))
use_x(fx3)
check(f"hands list up to {D.WINDOW_LIMIT} windows (Write keeps 20)", len(D.list_windows()) == D.WINDOW_LIMIT == 50)
fx4 = FakeX({"_NET_CLIENT_LIST_STACKING": [1, 2, 3]},
            dict([xwin(1, 9, "panel", "p", ALL, kind="_NET_WM_WINDOW_TYPE_DOCK"), xwin(2, 10, "x", "s", 0, skip=True),
                  xwin(3, 11, "xed", "ok", 0)]))
use_x(fx4)
check("docks and skip-taskbar windows stay out", [r.id for r in D.list_windows()] == [3])
Xlib.display.Display = REAL_DISPLAY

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

# ====================================================================== drift: the helper's copy vs desktop.py
check("drift: ELEMENT_LIMIT the same", HP.ELEMENT_LIMIT == D.ELEMENT_LIMIT == M.MARK_LIMIT == 80)
check("drift: ELEMENT_NAME_LIMIT the same", HP.ELEMENT_NAME_LIMIT == D.ELEMENT_NAME_LIMIT)
check("drift: CONTROL_ROLES the same", HP.CONTROL_ROLES == D.CONTROL_ROLES, HP.CONTROL_ROLES ^ D.CONTROL_ROLES)
check("drift: BOX_ROLES the same", HP.BOX_ROLES == D.BOX_ROLES)
check("drift: control roles are buttons, links, tabs, menu items, list rows only (D8)",
      all(any(w in r for w in ("button", "link", "tab", "menu", "item", "row")) for r in D.CONTROL_ROLES))
check("drift: Write's buttons cap unchanged", HP.BUTTON_LIMIT == 60)

# ====================================================================== desktop.clean_elements / number
good = {"id": "0:1", "role": "push button", "name": "OK", "kind": "control", "focused": False, "x": 1, "y": 2, "w": 3, "h": 4}
bad = [
    ("not a dict", "x"), ("no id", {**good, "id": ""}), ("id not text", {**good, "id": 5}),
    ("unknown kind", {**good, "kind": "thing"}), ("control off the role list", {**good, "role": "check box"}),
    ("x not a number", {**good, "x": "1"}), ("bool as a number", {**good, "w": True}), ("zero width", {**good, "w": 0}),
    ("name not text", {**good, "name": None}), ("role not text", {**good, "role": 3}),
]
for why, item in bad:
    check(f"clean: dropped: {why}", D.clean_elements([item]) == [])
check("clean: a good control kept", D.clean_elements([good]) == [good])
check("clean: a box keeps any role (entry, document...)", len(D.clean_elements([{**good, "kind": "box", "role": "document web"}])) == 1)
check("clean: focused only when exactly true", D.clean_elements([{**good, "focused": "yes"}])[0]["focused"] is False)
check("clean: extra keys dropped", set(D.clean_elements([{**good, "extra": "x"}])[0]) == set(good))
check("clean: not a list -> nothing", D.clean_elements({"a": 1}) == [] and D.clean_elements(None) == [])
check("clean: capped at 80", len(D.clean_elements([dict(good, id=f"0:{i}") for i in range(200)])) == 80)
check("clean: names capped", len(D.clean_elements([{**good, "name": "y" * 900}])[0]["name"]) == 200)
items = D.clean_elements([dict(good, id=f"0:{i}", name=f"B{i}", y=i) for i in range(5)])
refs, seen = D.number(items, 77, 888)
check("number: 1, 2, 3... in the helper's order", [r.number for r in refs] == [1, 2, 3, 4, 5]
      and [r.name for r in refs] == [f"B{i}" for i in range(5)])
check("number: ElementRef carries window, source a11y, role, box", refs[0] == A.ElementRef(1, 77, "a11y", "push button", "B0", (1, 0, 3, 4)))
check("number: Seen keeps the helper id and pid for later, outside the observation",
      seen[2].helper_id == "0:2" and seen[2].pid == 888 and seen[2].number == 3)

# ====================================================================== Desktop.observe on the fake desktop
CALLS, SENT = [], []
def setup(fd, helper=None, grab_ok=True, title=None):
    fx = from_fake_desktop(fd); use_x(fx)
    D.win.active_window_id = lambda: fd.active
    async def fake_atspi(cmd, pid, *a, text=""):
        CALLS.append((cmd, pid) + a)
        return helper(pid) if helper else {"ok": False, "why": "none"}
    D.atspi = fake_atspi
    # B3: Act no longer grabs the screen itself. Its screenshot is cut from the masked privacy look,
    # whose X11 tree, positions and stacking come from the fake desktop, and whose grab is this fake.
    def fake_monitor(point):
        CALLS.append(("grab", point))
        return MonitorInfo(1, 0, 0, 1280, 800)
    D._monitor_for = fake_monitor
    def fake_grab(x, y, w, h):
        if not grab_ok: raise RuntimeError("no screen")
        return Image.new("RGB", (w, h), (40, 40, 40))
    def tree_of(d):
        return tuple(W.XWindow(w.wid + 100000, w.wid, viewable=not w.minimized and w.workspace in (fd.current, -1),
                               x=w.x, y=w.y, width=w.w, height=w.h, depth=24, extents=(0, 0, 0, 0), pid=w.pid,
                               app_class=w.app, title=w.title, workspace=-1 if w.workspace == -1 else w.workspace,
                               types=("_NET_WM_WINDOW_TYPE_NORMAL",)) for w in fd.windows)
    def fake_look(src):
        return PC.look(dc_replace(src, monitors=lambda: [MonitorInfo(1, 0, 0, 1280, 800)], open_display=lambda: None,
                                  tree=tree_of, owner=lambda d: None, active=lambda: fd.active, grab=fake_grab))
    D.look_screen = fake_look
    PC.OCR_CHECK = lambda image, look: PC.OcrResult(True)  # the OCR step is a stub until B6b: checked clean here
    return fx

ACT_BOX = (100, 100, 800, 600)
fd = FakeDesktop(workspaces=4)
fd.current = 1
wa = fd.add_window("zenity", "Scratch form", workspace=1, x=100, y=100, w=800, h=600)
wb = fd.add_window("xed", "Notes", workspace=0)
wc = fd.add_window("clock", "Clock", workspace=-1)
wd = fd.add_window("xfce4-terminal", "Term", workspace=2, minimized=True)
fd.focus(wa.wid); fd.events.clear()
HELPER_ITEMS = [
    {"id": "0:0", "role": "entry", "name": "Name", "kind": "box", "focused": True, "x": 150, "y": 150, "w": 200, "h": 24},
    {"id": "0:1", "role": "entry", "name": "Email", "kind": "box", "focused": False, "x": 150, "y": 200, "w": 200, "h": 24},
    {"id": "0:2", "role": "push button", "name": "Cancel", "kind": "control", "focused": False, "x": 600, "y": 620, "w": 80, "h": 30},
    {"id": "0:3", "role": "push button", "name": "OK", "kind": "control", "focused": False, "x": 700, "y": 620, "w": 80, "h": 30},
    {"id": "0:4", "role": "check box", "name": "Remember", "kind": "control", "focused": False, "x": 150, "y": 300, "w": 20, "h": 20},
]
def ans(window="Scratch form", pid=None, frame=(100, 100, 800, 600), complete=True):
    """A helper `elements` answer as the B2 helper gives it: complete flag, pid and frame included."""
    return {"ok": True, "window": window, "elements": HELPER_ITEMS, "complete": complete,
            "pid": wa.pid if pid is None else pid, "frame": list(frame)}
fx = setup(fd, lambda pid: ans() if pid == wa.pid else {"ok": False})
records = []
class H(logging.Handler):
    def emit(self, r): records.append(r.getMessage())
logging.getLogger("clicky.hands.desktop").addHandler(H()); logging.getLogger("clicky.hands.desktop").setLevel(logging.INFO)
dk = D.Desktop()
CALLS.clear()
obs = asyncio.run(dk.observe())
check("observe: current workspace and count", (obs.workspace, obs.workspaces) == (1, 4))
check("observe: every window, with workspaces (sticky -1, minimized)", {w.id: (w.workspace, w.minimized) for w in obs.windows}
      == {wa.wid: (1, False), wb.wid: (0, False), wc.wid: (-1, False), wd.wid: (2, True)})
check("observe: active window id", obs.active == wa.wid)
check("observe: elements numbered 1..4 (the check box dropped)", [(e.number, e.name) for e in obs.elements]
      == [(1, "Name"), (2, "Email"), (3, "Cancel"), (4, "OK")])
check("observe: elements belong to the active window", all(e.window_id == wa.wid for e in obs.elements))
check("observe: the focused box is element 1", obs.focused is not None and obs.focused.number == 1)
check("observe: Desktop keeps helper ids for later", [s.helper_id for s in dk.seen] == ["0:0", "0:1", "0:2", "0:3"])
check("observe: no note when all was read", obs.note == "", obs.note)
check("observe: helper asked only `elements`, for the active window's pid",
      [c for c in CALLS if c[0] != "grab"] == [("elements", wa.pid)])
check("observe: screenshot taken around the active window's centre", ("grab", (500, 400)) in CALLS, CALLS)
check("observe: zero input and zero desktop change on the fake desktop", fd.events == [] and fx.sent == [])
check("observe: page_text empty (read_page is H7)", obs.page_text == "")
img = Image.open(io.BytesIO(obs.marked_screenshot))
check("observe: marked screenshot is a JPEG of the screen", img.format == "JPEG" and img.size == (1280, 800))
def near(px, want, tol=60): return sum(abs(a - b) for a, b in zip(px[:3], want)) <= tol
for e in obs.elements:
    x0, y0, x1, y1 = M.badge_box(e.number, e.box, (0, 0), img.size)
    cx, cy = M.centre(e.box)
    check(f"observe: badge {e.number} centred on its element (pixel)", abs((x0 + x1) / 2 - cx) <= 1
          and abs((y0 + y1) / 2 - cy) <= 1 and near(img.getpixel((x0 + 1, cy)), M.BADGE))
check("observe: the brain may click a drawn number", A.action_problem(Action(A.CLICK, {"element": 4}), obs) is None)
check("observe: a number not drawn is refused", A.action_problem(Action(A.CLICK, {"element": 5}), obs) is not None)
check("observe: switch to a real workspace passes the shape check",
      A.action_problem(Action(A.SWITCH_WORKSPACE, {"n": 3}), obs) is None
      and A.action_problem(Action(A.SWITCH_WORKSPACE, {"n": 4}), obs) is not None)
log = " | ".join(records)
check("observe: one log line with counts", records and records[-1].startswith("hands: observe: 4 windows, 4 elements in "), log)
check("observe: the log has no titles or names", not any(s in log for s in ("Scratch", "Notes", "Name", "Email", "Cancel", "Clock")))

# notes, never guesses
fd.active = None; setup(fd, lambda pid: ans(""))
CALLS.clear(); o = asyncio.run(dk.observe())
check("no active window: note, no elements, helper not asked", o.elements == () and D.NO_ACTIVE in o.note
      and not any(c[0] == "elements" for c in CALLS) and dk.seen == ())
check("no active window: screenshot still taken, no marks", o.marked_screenshot is not None and ("grab", None) in CALLS)
fd.active = wa.wid; setup(fd, lambda pid: {"ok": False, "why": "the app isn't visible to accessibility"})
o = asyncio.run(dk.observe())
check("helper can't read: note, no elements, no numbers kept", o.elements == () and D.NO_ELEMENTS in o.note and dk.seen == ())
setup(fd, lambda pid: ans("A different dialog"))
o = asyncio.run(dk.observe())
check("helper read another window of the app: note, no elements", o.elements == () and D.OTHER_WINDOW in o.note)
setup(fd, lambda pid: ans("Scratch form — Zenity"))
o = asyncio.run(dk.observe())
check("titles that contain each other are NOT the same window (B2 exact match): not numbered",
      o.elements == () and D.OTHER_WINDOW in o.note and dk.seen == ())
setup(fd, lambda pid: ans(""))
o = asyncio.run(dk.observe())
check("helper window title unreadable: not numbered (B2, the window is inside_unread)",
      o.elements == () and D.OTHER_WINDOW in o.note and dk.seen == ())
setup(fd, lambda pid: ans("  Scratch form  "))
check("B2: the same title after trimming counts", len(asyncio.run(dk.observe()).elements) == 4)
setup(fd, lambda pid: ans(complete=False))
o = asyncio.run(dk.observe())
check("B2: helper walk cut off (complete false): not numbered, its own note",
      o.elements == () and D.NOT_FULLY_READ in o.note and dk.seen == ())
setup(fd, lambda pid: {k: v for k, v in ans().items() if k != "complete"})
check("B2: helper answer without `complete`: not numbered", asyncio.run(dk.observe()).elements == ())
setup(fd, lambda pid: ans(pid=wa.pid + 1))
check("B2: helper reports a different pid: not numbered", asyncio.run(dk.observe()).elements == ())
setup(fd, lambda pid: {k: v for k, v in ans().items() if k != "pid"})
check("B2: helper answer without `pid`: not numbered", asyncio.run(dk.observe()).elements == ())
setup(fd, lambda pid: ans(frame=(104, 96, 804, 596)))
check("B2: frame within 4 px: numbered", len(asyncio.run(dk.observe()).elements) == 4)
setup(fd, lambda pid: ans(frame=(105, 100, 800, 600)))
check("B2: frame off by 5 px: not numbered", asyncio.run(dk.observe()).elements == ())
fx = setup(fd, lambda pid: ans(frame=(95, 71, 810, 634)))
check("B2: no frame extents published: the whole-frame rectangle is unknown, a frame-sized answer isn't numbered",
      asyncio.run(dk.observe()).elements == ())
fx.wins[wa.wid]["_NET_FRAME_EXTENTS"] = [5, 5, 29, 5]
check("B2: helper reports the whole frame (GTK apps, title bar included): numbered",
      len(asyncio.run(dk.observe()).elements) == 4)
setup(fd, lambda pid: {**ans(), "frame": None})
check("B2: helper frame null: not numbered", asyncio.run(dk.observe()).elements == ())
setup(fd, lambda pid: ans(), grab_ok=False)
o = asyncio.run(dk.observe())
check("no screen: note, no crash, elements still there", o.marked_screenshot is None and D.NO_SCREENSHOT in o.note
      and len(o.elements) == 4)
setup(fd, lambda pid: ans())
CALLS.clear(); o = asyncio.run(dk.observe(screenshot=False))
check("screenshot=False: no grab, no note", o.marked_screenshot is None and o.note == "" and not any(c[0] == "grab" for c in CALLS))
fx = from_fake_desktop(fd); fx.wins[wa.wid]["_NET_WM_PID"] = None; use_x(fx)
o = asyncio.run(dk.observe(screenshot=False))
check("active window without a pid: note, no elements", o.elements == () and D.NO_PID in o.note)
fx = from_fake_desktop(fd); fx.root = {"_NET_CLIENT_LIST_STACKING": fx.root["_NET_CLIENT_LIST_STACKING"]}; use_x(fx)
o = asyncio.run(dk.observe(screenshot=False))
check("workspaces unreadable: note, 0 workspaces, current None", D.NO_WORKSPACES in o.note
      and (o.workspace, o.workspaces) == (None, 0))
check("workspaces unreadable: any switch_workspace is refused by shape",
      A.action_problem(Action(A.SWITCH_WORKSPACE, {"n": 0}), o) is not None)
use_x(FakeX({}, {})); D.win.active_window_id = lambda: None
o = asyncio.run(dk.observe(screenshot=False))
check("no windows readable: note", D.NO_WINDOWS in o.note and o.windows == ())
check("notes are fixed words, never screen text", "Scratch" not in o.note)
Xlib.display.Display = REAL_DISPLAY
fd.events.clear()
check("whole observe section: the fake desktop recorded no input", fd.inputs() == [])

# ====================================================================== marks.py by pixel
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
                                     D.SCREENSHOT_QUALITY, D.SCREENSHOT_LONG_SIDE)))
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
