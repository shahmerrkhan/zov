"""H1 (plan-hands): the hands' interface, no desktop. clicky/hands/{api,tools}.py.

Every rule has an ALLOWED check and a REFUSED check, so a checker that refuses everything (or allows
everything) fails about half of this suite. Pure Python: no X, no input, no network."""
import ast, asyncio, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from clicky.hands import api as H, tools as T
from clicky.hands.api import Action, ElementRef, Observation, Point, Result, WindowRef

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

W1 = WindowRef(101, 1001, "firefox", "Page", 0)
W2 = WindowRef(102, 1002, "xed", "Notes", 1, opened_by_clicky=True)
E1 = ElementRef(1, 101, "a11y", "push button", "Next", (10, 10, 50, 20))
E2 = ElementRef(2, 101, "a11y", "entry", "Search", (10, 40, 200, 20))
OBS = Observation(0, 4, (W1, W2), 101, E2, (E1, E2))
P = Point(0, 500, 500)

def ok(a, obs=OBS): return H.action_problem(a, obs) is None
def refused(a, obs=OBS): return H.action_problem(a, obs) is not None

# ---------- a well-formed action of every kind is ALLOWED
GOOD = {
    H.LIST_WINDOWS: {},
    H.OBSERVE: {},
    H.SWITCH_WORKSPACE: {"n": 1},
    H.MOVE_WINDOW: {"window": 102, "n": 2},
    H.FOCUS_WINDOW: {"window": 101},
    H.LAUNCH: {"app": "xed"},
    H.OPEN_LINK: {"link": "https://example.org/"},
    H.CLOSE_WINDOW: {"window": 102},
    H.CLICK: {"element": 1},
    H.TYPE: {"element": 2, "text": "hello"},
    H.SCROLL: {"element": 1, "direction": "down"},
    H.READ_PAGE: {"window": 101},
    H.SHORTCUT: {"name": "next_tab"},
    H.RUN_TEMPLATE: {"template": "mkdir", "path": "demo"},
    H.FINISH: {"answer": "Done."},
    H.ASK_USER: {"question": "Which one?", "replies": ["A", "B"]},
}
check("GOOD covers every kind", set(GOOD) == set(H.KINDS), set(H.KINDS) ^ set(GOOD))
for kind, args in GOOD.items():
    why = H.action_problem(Action(kind, args), OBS)
    check(f"ALLOWED: a well-formed {kind}", why is None, why)

# ---------- unknown kind / drag REFUSED
for kind in ("drag", "Drag", "click_point", "rm", "", "press_enter"):
    check(f"REFUSED: kind {kind!r}", refused(Action(kind, {})))
check("REFUSED: drag says it is not allowed", "not allowed" in (H.action_problem(Action("drag", {}), OBS) or ""))
check("REFUSED: not an Action at all", H.action_problem({"kind": "click"}, OBS) is not None)
check("REFUSED: arguments not a mapping", refused(Action(H.OBSERVE, ["x"])))

# ---------- arguments: unknown, missing, one-of
check("REFUSED: unknown argument", refused(Action(H.OBSERVE, {"x": 1})))
check("REFUSED: extra argument on a good click", refused(Action(H.CLICK, {"element": 1, "key": "Return"})))
check("REFUSED: missing argument (type without text)", refused(Action(H.TYPE, {"element": 2})))
check("REFUSED: missing argument (move without n)", refused(Action(H.MOVE_WINDOW, {"window": 102})))
check("REFUSED: click with neither element nor point", refused(Action(H.CLICK, {})))
check("REFUSED: click with both element and point", refused(Action(H.CLICK, {"element": 1, "point": P})))
check("ALLOWED: click with a point only", ok(Action(H.CLICK, {"point": P})))
check("REFUSED: scroll with both", refused(Action(H.SCROLL, {"element": 1, "point": P, "direction": "up"})))
check("ALLOWED: scroll with a point and an amount", ok(Action(H.SCROLL, {"point": P, "direction": "up", "amount": 3})))

# ---------- element numbers: only those drawn in the last observation
check("ALLOWED: element 2 drawn in the observation", ok(Action(H.CLICK, {"element": 2})))
check("REFUSED: element 3 not drawn", refused(Action(H.CLICK, {"element": 3})))
check("REFUSED: element 0 not drawn", refused(Action(H.TYPE, {"element": 0, "text": "x"})))
check("REFUSED: an element with no observation at all", refused(Action(H.CLICK, {"element": 1}), None))
OBS2 = Observation(0, 4, (W1,), 101, None, (ElementRef(7, 101, "a11y", "link", "More", (0, 0, 5, 5)),))
check("REFUSED: a number from an OLDER observation", refused(Action(H.CLICK, {"element": 1}), OBS2))
check("ALLOWED: the number from the newer observation", ok(Action(H.CLICK, {"element": 7}), OBS2))
check("REFUSED: element as text", refused(Action(H.CLICK, {"element": "1"})))
check("REFUSED: element as True", refused(Action(H.CLICK, {"element": True})))
check("REFUSED: element as a float", refused(Action(H.CLICK, {"element": 1.0})))

# ---------- windows: only ids in the last observation
check("ALLOWED: focus a listed window", ok(Action(H.FOCUS_WINDOW, {"window": 102})))
check("REFUSED: focus an unlisted window", refused(Action(H.FOCUS_WINDOW, {"window": 999})))
check("REFUSED: close an unlisted window", refused(Action(H.CLOSE_WINDOW, {"window": 5})))
check("REFUSED: read_page on an unlisted window", refused(Action(H.READ_PAGE, {"window": 5})))
check("ALLOWED: finish naming a listed focus window", ok(Action(H.FINISH, {"answer": "x", "focus_window": 101})))
check("REFUSED: finish naming an unlisted focus window", refused(Action(H.FINISH, {"answer": "x", "focus_window": 7})))

# ---------- workspaces: 0-based, within the count
check("ALLOWED: workspace 0", ok(Action(H.SWITCH_WORKSPACE, {"n": 0})))
check("ALLOWED: workspace 3 (the last of 4)", ok(Action(H.SWITCH_WORKSPACE, {"n": 3})))
check("REFUSED: workspace 4 (1-based slip)", refused(Action(H.SWITCH_WORKSPACE, {"n": 4})))
check("REFUSED: workspace -1", refused(Action(H.MOVE_WINDOW, {"window": 101, "n": -1})))
check("REFUSED: workspace as text", refused(Action(H.SWITCH_WORKSPACE, {"n": "1"})))
check("REFUSED: workspace with no observation", refused(Action(H.SWITCH_WORKSPACE, {"n": 0}), None))

# ---------- points
check("ALLOWED: point at the corners 0 and 1000", ok(Action(H.CLICK, {"point": Point(0, 0, 1000)})))
check("REFUSED: point x 1001", refused(Action(H.CLICK, {"point": Point(0, 1001, 5)})))
check("REFUSED: point y -1", refused(Action(H.CLICK, {"point": Point(0, 5, -1)})))
check("REFUSED: point on screen -1", refused(Action(H.CLICK, {"point": Point(-1, 5, 5)})))
check("REFUSED: point as a plain dict", refused(Action(H.CLICK, {"point": {"screen": 0, "x": 5, "y": 5}})))
check("REFUSED: point with float x", refused(Action(H.CLICK, {"point": Point(0, 5.5, 5)})))

# ---------- texts and ranges
check("ALLOWED: text at the cap", ok(Action(H.TYPE, {"element": 2, "text": "a" * H.MAX_TEXT})))
check("REFUSED: text over the cap", refused(Action(H.TYPE, {"element": 2, "text": "a" * (H.MAX_TEXT + 1)})))
check("REFUSED: empty text", refused(Action(H.TYPE, {"element": 2, "text": ""})))
check("REFUSED: blank text", refused(Action(H.TYPE, {"element": 2, "text": "   "})))
check("REFUSED: text not a string", refused(Action(H.TYPE, {"element": 2, "text": 5})))
check("REFUSED: empty app", refused(Action(H.LAUNCH, {"app": ""})))
check("REFUSED: link not a string", refused(Action(H.OPEN_LINK, {"link": None})))
for d in H.DIRECTIONS:
    check(f"ALLOWED: scroll {d}", ok(Action(H.SCROLL, {"element": 1, "direction": d})))
check("REFUSED: scroll sideways-ish", refused(Action(H.SCROLL, {"element": 1, "direction": "back"})))
check("ALLOWED: amount 1", ok(Action(H.SCROLL, {"element": 1, "direction": "up", "amount": 1})))
check("REFUSED: amount 0", refused(Action(H.SCROLL, {"element": 1, "direction": "up", "amount": 0})))
check("REFUSED: amount 4", refused(Action(H.SCROLL, {"element": 1, "direction": "up", "amount": 4})))
check("ALLOWED: max_pages 10", ok(Action(H.READ_PAGE, {"window": 101, "max_pages": 10})))
check("REFUSED: max_pages 11", refused(Action(H.READ_PAGE, {"window": 101, "max_pages": 11})))
check("REFUSED: max_pages 0", refused(Action(H.READ_PAGE, {"window": 101, "max_pages": 0})))
for n in H.SHORTCUT_NAMES:
    check(f"ALLOWED: shortcut {n}", ok(Action(H.SHORTCUT, {"name": n})))
for n in ("ctrl+w", "Return", "close_tab", "ctrl+Tab"):
    check(f"REFUSED: shortcut {n!r}", refused(Action(H.SHORTCUT, {"name": n})))

# ---------- templates
check("ALLOWED: git_clone with a url", ok(Action(H.RUN_TEMPLATE, {"template": "git_clone", "path": "r", "url": "https://x/y.git"})))
check("REFUSED: git_clone without a url", refused(Action(H.RUN_TEMPLATE, {"template": "git_clone", "path": "r"})))
check("REFUSED: mkdir with a url", refused(Action(H.RUN_TEMPLATE, {"template": "mkdir", "path": "r", "url": "https://x"})))
check("REFUSED: an unknown template", refused(Action(H.RUN_TEMPLATE, {"template": "rm", "path": "r"})))
check("REFUSED: template with an empty path", refused(Action(H.RUN_TEMPLATE, {"template": "mkdir", "path": ""})))

# ---------- ask_user replies
check("ALLOWED: ask_user with 4 replies", ok(Action(H.ASK_USER, {"question": "q", "replies": ["a", "b", "c", "d"]})))
check("REFUSED: ask_user with 5 replies", refused(Action(H.ASK_USER, {"question": "q", "replies": list("abcde")})))
check("REFUSED: ask_user with no replies", refused(Action(H.ASK_USER, {"question": "q", "replies": []})))
check("REFUSED: ask_user with an empty reply", refused(Action(H.ASK_USER, {"question": "q", "replies": ["a", ""]})))
check("REFUSED: ask_user replies as one string", refused(Action(H.ASK_USER, {"question": "q", "replies": "ab"})))
check("REFUSED: finish with an empty answer", refused(Action(H.FINISH, {"answer": ""})))

# ---------- the common fields
check("ALLOWED: safe false is fine (never counted)", ok(Action(H.CLICK, {"element": 1}, safe=False)))
check("ALLOWED: safe missing is fine", ok(Action(H.CLICK, {"element": 1}, safe=None)))
check("REFUSED: safe as text", refused(Action(H.CLICK, {"element": 1}, safe="yes")))
check("REFUSED: label not text", refused(Action(H.CLICK, {"element": 1}, label=5)))
check("REFUSED: tag not text", refused(Action(H.CLICK, {"element": 1}, tag=None)))

# ---------- batches
A_OBS = Action(H.OBSERVE, {})
A_CLICK = Action(H.CLICK, {"element": 1})
A_TYPE = Action(H.TYPE, {"element": 2, "text": "hi"})
A_SCROLL = Action(H.SCROLL, {"element": 1, "direction": "down"})
for n in (1, 2, 3):
    check(f"ALLOWED: a batch of {n}", H.batch_problem([A_OBS] * n, OBS) is None)
check("ALLOWED: a batch of 3 as a tuple", H.batch_problem((A_CLICK, A_SCROLL, A_CLICK), OBS) is None)
check("REFUSED: a batch of 4", H.batch_problem([A_OBS] * 4, OBS) is not None)
check("REFUSED: an empty batch", H.batch_problem([], OBS) is not None)
check("REFUSED: a batch that is not a list", H.batch_problem(A_OBS, OBS) is not None)
check("REFUSED: one bad action spoils the batch", H.batch_problem([A_OBS, Action("drag", {})], OBS) is not None)
check("REFUSED: a batch with an undrawn number", H.batch_problem([A_OBS, Action(H.CLICK, {"element": 9})], OBS) is not None)
check("REFUSED: a batch mixing click and type", H.batch_problem([A_CLICK, A_TYPE], OBS) is not None)
check("REFUSED: a batch mixing shortcut and type", H.batch_problem([Action(H.SHORTCUT, {"name": "address_bar"}), A_TYPE], OBS) is not None)
check("REFUSED: a batch mixing focus and type", H.batch_problem([Action(H.FOCUS_WINDOW, {"window": 101}), A_TYPE], OBS) is not None)
check("ALLOWED: typing with scrolling and looking", H.batch_problem([A_SCROLL, A_TYPE, A_OBS], OBS) is None)
check("ALLOWED: two types in one batch", H.batch_problem([A_TYPE, A_TYPE], OBS) is None)
check("ALLOWED: finish alone", H.batch_problem([Action(H.FINISH, {"answer": "x"})], OBS) is None)
check("REFUSED: click then finish in one batch", H.batch_problem([A_CLICK, Action(H.FINISH, {"answer": "x"})], OBS) is not None)
check("REFUSED: ask_user after a look", H.batch_problem([A_OBS, Action(H.ASK_USER, {"question": "q", "replies": ["a"]})], OBS) is not None)

# ---------- Result codes
for code in sorted(H.CODES):
    try:
        Result(code == H.OK, code)
        good = True
    except ValueError:
        good = False
    check(f"ALLOWED: result code {code}", good)
check("S3 lists 15 codes", len(H.CODES) == 15, len(H.CODES))
for bad in (("done", True), ("ok", False), ("refused", True)):
    try:
        Result(bad[1], bad[0]); raised = False
    except ValueError:
        raised = True
    check(f"REFUSED: Result(ok={bad[1]}, code={bad[0]!r})", raised)

# ---------- Hands surface
class FakeHands(H.Hands):
    async def observe(self): return OBS
    async def run(self, actions): return [Result(True, H.OK) for _ in actions]
check("a Hands subclass observes", asyncio.run(FakeHands().observe()) is OBS)
check("a Hands subclass runs a batch", [r.code for r in asyncio.run(FakeHands().run([A_OBS, A_OBS]))] == ["ok", "ok"])
try:
    asyncio.run(H.Hands().run([A_OBS])); base_raises = False
except NotImplementedError:
    base_raises = True
check("the bare Hands base does nothing", base_raises)
check("Observation looks up windows and elements", OBS.window(102) is W2 and OBS.element(2) is E2 and OBS.element(3) is None)

# ---------- tools.py: schemas match the kinds and the checks
check("one tool per kind, same names", T.TOOL_NAMES == H.KINDS, T.TOOL_NAMES)
check("no drag tool", "drag" not in T.TOOL_NAMES)
for t in T.TOOLS:
    p = t["parameters"]
    req, opt, one = H.SPECS[t["name"]]
    props = set(p["properties"]) - {"label", "does", "safe", "why"}
    check(f"schema {t['name']}: properties = the arguments", props == req | opt | one, props ^ (req | opt | one))
    check(f"schema {t['name']}: required = the required arguments", set(p["required"]) == req, p["required"])
    check(f"schema {t['name']}: closed to extra arguments", p["additionalProperties"] is False)
sw = next(t for t in T.TOOLS if t["name"] == H.SWITCH_WORKSPACE)
check("workspace numbering written into the schema as 0-based", "0-based" in sw["parameters"]["properties"]["n"]["description"])
sc = next(t for t in T.TOOLS if t["name"] == H.SHORTCUT)
check("shortcut schema lists exactly the three names", sc["parameters"]["properties"]["name"]["enum"] == list(H.SHORTCUT_NAMES))
import json
check("schemas are plain JSON", json.loads(json.dumps(T.TOOLS)) == T.TOOLS)

# from_tool_call -> Action -> checks
a = T.from_tool_call("click", {"point": {"screen": 0, "x": 10, "y": 20}, "label": "Next", "does": "next page", "safe": True, "why": "w"}, tag="t1")
check("from_tool_call: point dict -> Point, common fields split off",
      a.args == {"point": Point(0, 10, 20)} and a.label == "Next" and a.safe is True and a.tag == "t1", a)
check("ALLOWED: that click passes the shape check", ok(a))
for kind, args in GOOD.items():
    check(f"ALLOWED via from_tool_call: {kind}", ok(T.from_tool_call(kind, dict(args))))
check("REFUSED via from_tool_call: drag", refused(T.from_tool_call("drag", {"element": 1})))
check("REFUSED via from_tool_call: a point with an extra key stays bad",
      refused(T.from_tool_call("click", {"point": {"screen": 0, "x": 1, "y": 1, "z": 1}})))
check("REFUSED via from_tool_call: arguments not a mapping", refused(T.from_tool_call("observe", "x")))
check("REFUSED via from_tool_call: a name that isn't text", refused(T.from_tool_call(5, {})))
f = T.from_tool_call("finish", {"answer": "x", "label": "y"})
check("REFUSED via from_tool_call: finish takes no label", refused(f))

# ---------- the hands package imports no desktop code, except desktop.py, its one door (plan S2, H2 on)
pkg = Path(sys.argv[1]) / "clicky" / "hands"
DOOR = "desktop.py"
def imports(f):
    names = set()
    for node in ast.walk(ast.parse(f.read_text())):
        if isinstance(node, ast.Import):
            names |= {n.name for n in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(("." * node.level) + (node.module or ""))
    return names
def desktop_code(names):
    return {n for n in names if any(x in n for x in ("Xlib", "subprocess", "atspi", "acting", "writing", "screen", "PySide", "PyQt"))}
bad = {f.name: desktop_code(imports(f)) for f in pkg.glob("*.py") if f.name != DOOR and desktop_code(imports(f))}
check("hands imports no desktop, X11 or UI code (desktop.py aside)", not bad, bad)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
