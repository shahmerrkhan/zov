"""One-picture step 2: `clicky.privacy.hints`. The window list gives extra boxes to black and areas to read
harder, and nothing else. Made-up windows and a made-up helper answer: no X, no screen, no network.
Covers: an unreadable list, a password box, a private title, a private address, a private field, a matching
control, menus / pop-ups / dialogs / see-through / untitled / unreadable windows, Zov's own windows, covered
windows, a control with no position, two lists taken one after the other, a flood of changes, and the source
itself (no import of the screen-look module, none of the words it must not hold)."""
import dataclasses, logging, os, random, re, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from clicky.acting import windows as win
from clicky.privacy import hints as H

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

ME = 4242
OTHER = 1111
NORMAL = ("_NET_WM_WINDOW_TYPE_NORMAL",)
MON = [(0, 0, 1000, 800)]


def window(fid, x, y, w, h, title="Notes", pid=OTHER, **kw):
    base = dict(frame_id=fid, client_id=fid + 1, viewable=True, x=x, y=y, width=w, height=h, depth=24,
                pid=pid, app_class="app", title=title, workspace=0, types=NORMAL, extents=(0, 0, 0, 0))
    base.update(kw)
    return win.XWindow(**base)


def helper_for(w, elements, address=""):
    return {"ok": True, "complete": True, "pid": w.pid, "window": w.title, "frame": [w.x, w.y, w.width, w.height],
            "elements": elements, "address": address}


def el(ident, role, name, kind, x=0, y=0, w=100, h=20):
    return {"id": ident, "role": role, "name": name, "kind": kind, "focused": False, "x": x, "y": y, "w": w, "h": h}


def area(boxes):
    return sum(b[2] * b[3] for b in boxes)


def hints(trees, active=None, helper=None, monitors=MON):
    return H.build(trees, active, helper, monitors, own_pid=ME)


def covers(boxes, point):
    return any(b[0] <= point[0] < b[0] + b[2] and b[1] <= point[1] < b[1] + b[3] for b in boxes)


# ---------- the result type
check("Hints holds exactly two fields: boxes and private_areas",
      [f.name for f in dataclasses.fields(H.Hints)] == ["boxes", "private_areas"])

# ---------- a list that can't be read
check("no list at all gives nothing", hints([]) == H.Hints() and hints(None) == H.Hints())
check("a list that is None gives nothing, even with a helper answer",
      hints([None, None], 2, helper_for(window(1, 0, 0, 10, 10), [el("0:1", "password text", "p", "box")])) == H.Hints())

# ---------- a password box: only its own box
w = window(10, 100, 100, 500, 400)
box = el("0:1", "password text", "Password", "box", 150, 200, 200, 30)
r = hints([[w]], w.client_id, helper_for(w, [box]))
check("a password box: its own box is black (plus the 2 px margin)", r.boxes == ((148, 198, 204, 34),), r.boxes)
check("a password box: the window is marked private, its visible part", r.private_areas == ((100, 100, 500, 400),))
check("a password box: the window itself is not black", not any(b[2] >= 500 and b[3] >= 400 for b in r.boxes))

# ---------- a private title: marked, never black
w = window(11, 50, 50, 300, 300, title="Online banking")
r = hints([[w]])
check("a private title marks the window and blacks nothing", r.boxes == () and r.private_areas == ((50, 50, 300, 300),), r)
check("a clean title gives nothing", hints([[window(12, 50, 50, 300, 300)]]) == H.Hints())

# ---------- a private address: the browser strip
w = window(13, 20, 30, 800, 600, title="Home")
r = hints([[w]], w.client_id, helper_for(w, [], address="https://www.irs.gov/refund"))
check("a private address blacks the browser strip (110 px from the window's top)", r.boxes == ((20, 30, 800, 110),), r.boxes)
check("a private address marks the window private", r.private_areas == ((20, 30, 800, 600),))
r = hints([[w]], w.client_id, helper_for(w, [], address="https://example.org/a"))
check("an ordinary address gives nothing", r == H.Hints())
other = window(14, 20, 30, 800, 600, title="Home")
r = hints([[other]], 999, helper_for(w, [], address="https://www.irs.gov/refund"))
check("an address counts only for the active window", r == H.Hints())

# ---------- a private field and a matching control
w = window(15, 0, 0, 600, 500)
field = el("0:2", "entry", "Credit card number", "box", 100, 150, 250, 28)
r = hints([[w]], w.client_id, helper_for(w, [field]))
check("a private field: its own box is black and the window is marked", r.boxes == ((98, 148, 254, 32),)
      and r.private_areas == ((0, 0, 600, 500),), r)
ctl = el("0:3", "push button", "Pay invoice", "control", 300, 400, 90, 30)
r = hints([[w]], w.client_id, helper_for(w, [ctl]))
check("a matching control: only its box is black, the window is not marked", r.boxes == ((298, 398, 94, 34),)
      and r.private_areas == (), r)
r = hints([[w]], w.client_id, helper_for(w, [el("0:4", "push button", "Save", "control"), el("0:5", "entry", "Search", "box")]))
check("controls and fields with clean names give nothing", r == H.Hints())

# ---------- the helper must have read this window
stale = helper_for(w, [box])
stale["window"] = "Some other window"
r = hints([[w]], w.client_id, stale)
check("a helper answer for another window gives no control boxes", r == H.Hints(), r)
incomplete = helper_for(w, [box])
incomplete["complete"] = False
check("an unfinished helper walk gives no control boxes", hints([[w]], w.client_id, incomplete) == H.Hints())
check("a helper that is not a dict gives nothing", hints([[w]], w.client_id, "garbage") == H.Hints())
check("elements that are not a list give nothing", hints([[w]], w.client_id, dict(helper_for(w, []), elements="x")) == H.Hints())

# ---------- windows the list doesn't black
priv = "Online banking"
menu = window(20, 0, 0, 200, 200, title=priv, override=True, types=("_NET_WM_WINDOW_TYPE_POPUP_MENU",), client_id=None)
popup = window(21, 0, 0, 200, 200, title=priv, override=True, client_id=None)
dialog = window(22, 0, 0, 200, 200, title=priv, types=("_NET_WM_WINDOW_TYPE_DIALOG",))
clear = window(23, 0, 0, 200, 200, title=priv, depth=32)
faded = window(24, 0, 0, 200, 200, title=priv, opacity=0x7FFFFFFF)
untitled = window(25, 0, 0, 200, 200, title="")
no_title = window(26, 0, 0, 200, 200, title=None)
unread = window(27, 0, 0, 200, 200, title=priv, readable=False)
no_space = window(28, 0, 0, 200, 200, title=priv, workspace=None)
panel = window(29, 0, 0, 200, 200, title=priv, states=("_NET_WM_STATE_SKIP_TASKBAR",))
for name, one in [("a menu", menu), ("a pop-up", popup), ("a dialog", dialog), ("a see-through window", clear),
                  ("a window with reduced opacity", faded), ("an untitled window", untitled),
                  ("a window with an unreadable title", no_title), ("an unreadable window", unread),
                  ("a window with no workspace", no_space), ("a panel", panel)]:
    check(f"{name}: no box and no mark", hints([[one]]) == H.Hints())

# ---------- Zov's own windows: black in full
bar = window(30, 300, 700, 400, 60, title="Clicky", pid=ME)
bubble = window(31, 10, 10, 250, 120, title="", pid=ME, override=True, client_id=None, depth=32)
r = hints([[window(32, 0, 0, 1000, 800), bar, bubble]])
check("Zov's own windows are black in full (also pop-ups and see-through ones)",
      set(r.boxes) == {(300, 700, 400, 60), (10, 10, 250, 120)}, r.boxes)
bar2 = window(30, 340, 700, 400, 60, title="Clicky", pid=ME)
r = hints([[bar], [bar2]])
check("an own window that moved between two lists is covered at both places", r.boxes == ((300, 700, 440, 60),), r.boxes)

# ---------- covered windows: only the visible part counts
under = window(40, 0, 0, 400, 400, title="Online banking")
over = window(41, 200, 0, 200, 400, title="Notes")
r = hints([[under, over]])
check("a covered private window marks only its visible part", area(r.private_areas) == 200 * 400
      and not covers(r.private_areas, (250, 100)) and covers(r.private_areas, (100, 100)), r.private_areas)
w = window(42, 0, 0, 400, 400)
pw = el("0:1", "password text", "Password", "box", 250, 100, 100, 20)
r = hints([[w, over]], w.client_id, helper_for(w, [pw]))
check("a password box hidden under a window above gives no box", r.boxes == () and area(r.private_areas) == 200 * 400, r)
pw = el("0:1", "password text", "Password", "box", 150, 100, 100, 20)
r = hints([[w, over]], w.client_id, helper_for(w, [pw]))
check("a password box half covered is cut to what shows", area(r.boxes) == (200 - 148) * 24 and r.boxes
      and all(b[0] + b[2] <= 200 for b in r.boxes), r.boxes)
r = hints([[window(43, 0, 0, 400, 400, title="Online banking"), window(44, 100, 100, 100, 100, depth=32)]])
check("a see-through window above hides nothing under it", area(r.private_areas) == 400 * 400, r.private_areas)
r = hints([[window(45, 900, 0, 300, 300, title="Online banking")]])
check("only the part on a monitor counts", r.private_areas == ((900, 0, 100, 300),), r.private_areas)

# ---------- a control with no position
w = window(50, 10, 20, 500, 400, extents=(2, 2, 30, 2))
loose = dict(el("0:1.2.3", "password text", "Password", "box"), w=0, h=0)
cases = {}
for label, extra in [("parent", [el("0:1.2", "list item", "row", "control", 40, 80, 300, 60)]),
                     ("neighbour", [el("0:1.2.4", "label", "Name", "box", 60, 90, 120, 20)]),
                     ("client", [])]:
    records = []
    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())
    handler = Catch()
    logging.getLogger("clicky.privacy.hints").addHandler(handler)
    logging.getLogger("clicky.privacy.hints").setLevel(logging.INFO)
    cases[label] = (hints([[w]], w.client_id, helper_for(w, [loose] + extra)), records[:])
    logging.getLogger("clicky.privacy.hints").removeHandler(handler)
check("no position, a parent with a box: the parent's box is black", cases["parent"][0].boxes == ((40, 80, 300, 60),),
      cases["parent"][0].boxes)
check("no position, no parent, a neighbour with a box: the neighbour's box is black",
      cases["neighbour"][0].boxes == ((60, 90, 120, 20),), cases["neighbour"][0].boxes)
check("no position and nothing near: only the visible client area of that window is black",
      cases["client"][0].boxes == ((12, 50, 496, 368),) and cases["client"][0].private_areas == ((10, 20, 500, 400),),
      cases["client"][0].boxes)
logged = " | ".join(" | ".join(v[1]) for v in cases.values())
check("each case is logged in words and pixel size, with no element name or title",
      all(len(v[1]) == 1 for v in cases.values()) and "parent" in cases["parent"][1][0] and "neighbour" in cases["neighbour"][1][0]
      and "client area" in cases["client"][1][0] and "496 x 368 px" in cases["client"][1][0]
      and "Password" not in logged and "Notes" not in logged, logged)
w2 = window(51, 0, 0, 600, 400)
loose_ctl = dict(el("0:9", "push button", "Pay invoice", "control"), w=0, h=0)
r = hints([[w2]], w2.client_id, helper_for(w2, [loose_ctl]))
check("a matching control with no position also gets the smallest area, and does not mark the window",
      r.boxes == ((0, 0, 600, 400),) and r.private_areas == (), r)

# ---------- two lists: a change can only add
a = [window(60, 0, 0, 300, 300, title="Notes")]
b = [window(60, 0, 0, 300, 300, title="Online banking")]
check("a title that turns private between two lists adds an area", hints([a, b]).private_areas == ((0, 0, 300, 300),))
check("a title that stops being private between two lists keeps the area", hints([b, a]).private_areas == ((0, 0, 300, 300),))
moved = [window(60, 400, 100, 300, 300, title="Online banking")]
two = hints([b, moved])
check("a window that moved is marked at both places", set(two.private_areas) == {(0, 0, 300, 300), (400, 100, 300, 300)})
one = hints([b])
check("two lists give at least what one gives", set(one.private_areas) <= set(two.private_areas) and set(one.boxes) <= set(two.boxes))
check("a list that can't be read next to a good one changes nothing", hints([b, None]) == one and hints([None, b]) == one)

# ---------- a flood of changes: still only boxes
rng = random.Random(7)
titles = ["Notes", "Online banking", "", None, "Pay invoice", "Medical records", "Terminal"]
ok = True
for _ in range(300):
    trees = []
    for _ in range(rng.randint(1, 4)):
        tree = []
        for i in range(rng.randint(0, 6)):
            tree.append(window(rng.randint(1, 5) * 100 + i, rng.randint(-200, 900), rng.randint(-200, 700), rng.randint(0, 600),
                               rng.randint(0, 500), title=rng.choice(titles), pid=rng.choice([ME, OTHER]),
                               depth=rng.choice([24, 32]), override=rng.random() < .2,
                               viewable=rng.choice([True, True, False, None])))
        trees.append(tree if rng.random() > .1 else None)
    got = hints(trees, rng.choice([None, 101, 201]), None)
    ok = ok and isinstance(got, H.Hints) and all(
        isinstance(b, tuple) and len(b) == 4 and all(isinstance(v, int) for v in b) and b[2] > 0 and b[3] > 0
        for b in got.boxes + got.private_areas)
check("a flood of random window lists only ever gives a Hints of boxes", ok)

# ---------- it never raises
junk = [["not a window", None, 5], [object()], [window(70, 0, 0, 100, 100), "x"], 42, "text"]
for name, trees in [("junk entries", junk[:3]), ("a tree that is not a list", [junk[3]]), ("a tree that is a string", [junk[4]])]:
    try:
        got = hints(trees)
        check(f"{name}: no exception", isinstance(got, H.Hints))
    except Exception as exc:  # noqa: BLE001
        check(f"{name}: no exception", False, type(exc).__name__)
check("a window with no position gives nothing",
      hints([[window(71, None, None, None, None, title="Online banking")]]) == H.Hints())
bad = helper_for(w, [None, 5, {"role": 3, "name": []}, el("0:1", "password text", "p", "box", 30, 40, 50, 20)])
check("a bad element is skipped and a later good one still counts", hints([[w]], w.client_id, bad).boxes == ((28, 38, 54, 24),))

# ---------- the source itself
source = Path(sys.argv[1], "clicky", "privacy", "hints.py").read_text(encoding="utf-8")
lowered = source.lower()
check("hints.py has no import of the screen-look module", not re.search(r"^\s*(from|import)\s+.*\bcapture\b", source, re.M)
      and "capture" not in lowered)
check("hints.py holds neither 'all_black' nor 'retake', comments included",
      "all_black" not in lowered and "retake" not in lowered and "all black" not in lowered)
check("hints.py never builds a Look or a Verdict", "Look(" not in source and "Verdict(" not in source)

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
