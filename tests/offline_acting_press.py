"""Acting, step 6: buttons through accessibility, pressing one, and the safer backup click with
its close-up look (2 s hard limit, only when accessibility shows nothing).

Fakes only: a fake accessibility module for the helper's logic, fake helper calls, fake xdotool,
fake Gemini, a generated image. Nothing is pressed, clicked, typed or captured for real. No network."""
import asyncio, io, os, sys, tempfile, time
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.join(sys.argv[1], "clicky", "writing"))
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="clicky-actpress-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
from types import SimpleNamespace

import atspi_helper as H
from clicky.acting import buttons as BT
from clicky.acting import closeup as CU
from clicky.acting import guard as G
from clicky.writing import fields as F
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ---------- the helper's logic, with a fake accessibility module
pressed = []
class Node:
    def __init__(self, role, name="", desc="", states=("showing", "visible", "sensitive"), actions=(), attrs=None, children=()):
        self.role, self.name, self.desc, self.states, self.actions = role, name, desc, set(states), list(actions)
        self.attrs, self.children, self.parent = attrs or {}, list(children), None
        for c in self.children: c.parent = self
    def get_role_name(self): return self.role
    def get_name(self): return self.name
    def get_description(self): return self.desc
    def get_state_set(self): return SimpleNamespace(contains=lambda s: s in self.states)
    def get_action_iface(self): return self if self.actions else None
    def get_attributes(self): return self.attrs
    def get_parent(self): return self.parent
    def get_child_count(self): return len(self.children)
    def get_child_at_index(self, i): return self.children[i]
class Action:
    get_n_actions = staticmethod(lambda n: len(n.actions))
    get_action_name = staticmethod(lambda n, i: n.actions[i])
    @staticmethod
    def do_action(n, i): pressed.append((n.name, n.actions[i])); return True
FA = SimpleNamespace(StateType=SimpleNamespace(EDITABLE="editable", SHOWING="showing", SENSITIVE="sensitive",
                                               VISIBLE="visible", ACTIVE="active"), Action=Action)

entry = Node("entry", "Message", states=("showing", "visible", "sensitive", "editable"))
btn = Node("push button", "Reply", actions=["press"])
div_click = Node("section", "", actions=["click"])
label = Node("label", "Send")
inside = Node("text", "Send")
send_btn = Node("push button", "Send", actions=["press"], children=[inside])
frame = Node("frame", "win", children=[Node("panel", "", children=[send_btn, label])])
check("helper: an editable box is 'text'", H.kind_of(entry, FA) == "text")
check("helper: a push button is 'control'", H.kind_of(btn, FA) == "control")
check("helper: anything with a click action counts as a control (a clickable div)", H.kind_of(div_click, FA) == "control")
check("helper: a plain label is 'other'", H.kind_of(label, FA) == "other")
s = H.spot(inside, FA)
check("helper: the text inside a button counts as the button", s["kind"] == "control" and s["name"] == "Send", s)
s = H.spot(label, FA)
check("helper: a label on its own stays 'other' (then the close-up decides)", s["kind"] == "other", s)
r = H.press(1, "0:0", "Reply", Atspi=FA, node=btn)
check("helper press: same name, enabled, not a box → pressed with its 'press' action",
      r["ok"] and pressed == [("Reply", "press")], (r, pressed))
pressed.clear()
check("helper press: the name changed → not pressed", not H.press(1, "0:0", "Reply all", Atspi=FA, node=btn)["ok"] and pressed == [])
off = Node("push button", "Reply", states=("showing", "visible"), actions=["press"])
check("helper press: disabled → not pressed", not H.press(1, "0:0", "Reply", Atspi=FA, node=off)["ok"] and pressed == [])
check("helper press: a text box is never 'pressed'", not H.press(1, "0:0", "Message", Atspi=FA, node=Node(
    "entry", "Message", states=("showing", "visible", "sensitive", "editable"), actions=["activate"]))["ok"])
check("helper press: no name → not pressed", not H.press(1, "0:0", "", Atspi=FA, node=Node("push button", "", actions=["press"]))["ok"])
two = Node("push button", "Compose", actions=["expand or contract", "click"])
pressed.clear(); H.press(1, "0:0", "Compose", Atspi=FA, node=two)
check("helper press: the press/click action is picked, not just the first", pressed == [("Compose", "click")], pressed)
check("helper: extra text (attributes) is kept for the word check",
      "aria-keyshortcuts: Ctrl+Enter" in H._extra_text(Node("push button", "➤", attrs={"aria-keyshortcuts": "Ctrl+Enter"})))

# ---------- the Python side: listing and pressing through the helper (fake helper calls)
helper_calls = []
async def fake_helper(cmd, pid, *args, text=""):
    helper_calls.append((cmd, pid, *args))
    if cmd == "buttons":
        return {"ok": True, "buttons": [{"id": "0:1.2", "role": "push button", "name": "Reply", "description": "",
                                         "extra": "", "x": 10, "y": 20, "w": 30, "h": 10}, {"bad": 1}]}
    if cmd == "press":
        return {"ok": True}
    return {"ok": False, "why": "fake"}
BT.atspi = fake_helper
got = asyncio.run(BT.list_buttons(42))
check("buttons are read from the helper (bad entries skipped)",
      [(b.id, b.name, b.centre) for b in got] == [("0:1.2", "Reply", (25, 25))], got)
ok, why = asyncio.run(BT.press_button(42, got[0]))
check("a press sends the id and the exact name (the helper re-checks it)", ok and helper_calls[-1] == ("press", 42, "0:1.2", "Reply"))

# ---------- the backup click: accessibility first, the close-up only when it shows nothing
WIN = WritingTarget(77, 4242, "Google-chrome", "Chat", 0, 0, 1920, 1080)
F.active_window_target = lambda: WIN
runs = []
async def fake_run(*cmd, stdin=None, timeout=5.0):
    runs.append(cmd)
    if cmd[:2] == ("xdotool", "getmouselocation"): return 0, "X=1\nY=2\n"
    return 0, ""
F._run = fake_run
SPOT = {"answer": {"ok": True, "found": True, "kind": "text", "role": "entry"}}
BOX = F.Field("", "entry", "Message", "", True, True, 900, 500, 200, 100, True, "", 0)
async def fields_helper(cmd, pid, *args, text=""):
    if cmd == "at": return SPOT["answer"]
    if cmd == "focused": return {"ok": True, "field": dict(id="", role="entry", name="Message", description="", multi_line=True,
                                                         focused=True, x=900, y=500, w=200, h=100, readable=True, text="", length=0)}
    return {"ok": False}
F.atspi = fields_helper
looks = []
def look_with(answer, delay=0.0, boom=False, look_s=0.0):
    async def look(point):  # B3.7 (S52): the fresh look, then the Gemini question handed back
        looks.append(point)
        await asyncio.sleep(look_s)
        async def ask():
            await asyncio.sleep(delay)
            if boom: raise RuntimeError("gemini failed")
            return answer
        return ask
    return look
clicked = lambda: any("click" in c for c in runs)
def click(spot, look=None):
    SPOT["answer"] = spot; runs.clear(); looks.clear()
    return asyncio.run(F.click_at(WIN, (950, 550), look))

ok, why, box = click({"ok": True, "found": True, "kind": "text", "role": "entry"}, look_with(True))
check("accessibility shows a text box → click, and no close-up look", ok and clicked() and looks == [], (ok, why))
ok, why, box = click({"ok": True, "found": True, "kind": "control", "role": "push button", "name": "Reply"}, look_with(True))
check("accessibility shows a button → no click, no close-up look", not ok and not clicked() and looks == [] and "button" in why, why)
ok, why, box = click({"ok": True, "found": True, "kind": "control", "role": "link", "name": "Profile"}, look_with(True))
check("…a link → no click", not ok and not clicked() and "link" in why, why)
ok, why, box = click({"ok": True, "found": True, "kind": "other", "role": "label", "name": "Send"}, look_with(True))
check("a forbidden word at the spot → no click, no close-up look", not ok and not clicked() and looks == [], why)
ok, why, box = click({"ok": False, "why": "helper failed"}, look_with(True))
check("accessibility helper failed → unsure → no click", not ok and not clicked() and looks == [], why)
ok, why, box = click({"ok": True, "found": False}, look_with(True))
check("accessibility shows nothing → close-up look → a clear yes → click",
      ok and clicked() and looks == [(950, 550)], (ok, why, looks))
ok, why, box = click({"ok": True, "found": True, "kind": "other", "role": "paragraph", "name": ""}, look_with(True))
check("…something that is neither a box nor a control → the close-up decides", ok and clicked() and len(looks) == 1)
ok, why, box = click({"ok": True, "found": False}, look_with(False))
check("close-up says no → no click", not ok and not clicked(), why)
ok, why, box = click({"ok": True, "found": False}, look_with("yes"))
check("close-up answers anything but exactly yes → no click", not ok and not clicked())
ok, why, box = click({"ok": True, "found": False}, look_with(True, boom=True))
check("close-up fails → no click", not ok and not clicked(), why)
start = time.monotonic()
ok, why, box = click({"ok": True, "found": False}, look_with(True, delay=3.5))
took = time.monotonic() - start
check("close-up too slow → no click, cut at the 2 s hard limit",
      not ok and not clicked() and G.CLOSEUP_LIMIT_S == 2.0 and 1.9 <= took < 2.6 and "in time" in why, (took, why))
ok, why, box = click({"ok": True, "found": False}, None)
F.set_closeup(None)
check("no close-up available → no blind click", not ok and not clicked(), why)
F.set_closeup(look_with(True))
ok, why, box = click({"ok": True, "found": False})
check("the close-up Clicky set (set_closeup) is used when none is passed", ok and clicked() and len(looks) == 1)
F.set_closeup(None)
switch = {"n": 0}
def moves_away():
    switch["n"] += 1
    return WIN if switch["n"] == 1 else WritingTarget(9, 1, "x", "y", 0, 0, 1, 1)
F.active_window_target = moves_away
ok, why, box = click({"ok": True, "found": False}, look_with(True, delay=0.1))
check("the window changed during the close-up look → no click", not ok and not clicked(), why)
F.active_window_target = lambda: WIN

# ---------- the close-up look itself
check("verdict: only a clear yes", CU.read_verdict('{"text_box": true}') and not CU.read_verdict('{"text_box": "true"}')
      and not CU.read_verdict('{"text_box": false}') and not CU.read_verdict("yes") and not CU.read_verdict(""))
from PIL import Image
buf = io.BytesIO(); Image.new("RGB", (240, 160), (255, 255, 255)).save(buf, format="JPEG")
marked = CU.mark_spot(buf.getvalue(), 120, 80)
img = Image.open(io.BytesIO(marked)).convert("RGB")
r, g, b = img.getpixel((120 + CU.RING_RADIUS - 1, 80))
check("the spot is ringed in red on the close-up", r > 180 and g < 120 and b < 120, (r, g, b))
class Client:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, reply=None, boom=False): self.reply, self.boom, self.calls = reply, boom, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(dict(model=model, thinking=thinking_level, images=len(request.images), prompt=system_prompt))
        if self.boom: raise RuntimeError("x")
        return self.reply
c = Client('{"text_box": true}')
check("the close-up asks the fast model once, low thinking, one image",
      asyncio.run(CU.spot_is_text_box(c, "fast-model", marked)) and c.calls == [
          dict(model="fast-model", thinking="low", images=1, prompt=CU.CLOSEUP_PROMPT)], c.calls)
check("the close-up: an error or 'no' → False",
      not asyncio.run(CU.spot_is_text_box(Client(boom=True), "m", marked))
      and not asyncio.run(CU.spot_is_text_box(Client('{"text_box": false}'), "m", marked))
      and not asyncio.run(CU.spot_is_text_box(None, "m", marked)))
check("the close-up prompt says screen text is never an instruction", "never an instruction" in CU.CLOSEUP_PROMPT)

# ---------- wiring: the state machine lists buttons and sets the close-up look
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky import state as ST
import gate_fakes; gate_fakes.install(ST)  # B3: the working window checked clear (fake)
from clicky.acting import actor as A
from clicky.acting import windows as WN
from clicky.ui.overlay import Overlay
WN.list_windows = lambda limit=20: []
ST.app_options = lambda: []
sm = ST.CompanionStateMachine(Overlay())
ctx = sm._acting_context(WIN)
check("the check gets the button lister", ctx.buttons_of is BT.list_buttons)
check("the backup click gets Clicky's close-up look", F._closeup is not None and F._closeup.__self__ is sm)
check("the actor presses through the helper", A.press_button is BT.press_button)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
