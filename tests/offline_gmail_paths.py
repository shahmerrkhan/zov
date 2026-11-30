"""The Gmail-path fixes: a "type" into a box with a signature becomes "add at the start", the page
and press waits follow the box list instead of a fixed pause, a link's tab is found in a browser
window that isn't active, and every outcome leaves a log line with a code (never text).
Fakes only: fake windows, fake box lists, a fake typer. Nothing on the desktop is touched."""
import asyncio, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from clicky.acting import actor as A, windows as WN
from clicky.acting.guard import ActTask, ExpectedWindow
from clicky.acting.links import LINKS
from clicky.acting.options import LINK, Button, OpenOption, needs_buttons
from clicky.writing import fields as F, fill as FL, typer as TY
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
RECORDS = []
class Keep(logging.Handler):
    def emit(self, record): RECORDS.append(record.getMessage())
logging.getLogger().addHandler(Keep(level=logging.DEBUG)); logging.getLogger().setLevel(logging.DEBUG)
M = "zqxmarker"

def box(id, name, text="", multi=False, focused=False, role=None):
    return F.Field(id, role or ("text" if multi else "entry"), name, "", multi, focused, 10, 10, 300, 40,
                   text is not None, text, len(text or ""))
def step(b, text=f"Hey Sam,\n\nbody {M}", do=F.TYPE, main=True, quote=""):
    return F.Step(text, "message", do, F.Place(field=b), main, quote)
SIG = f"\n\n--\nMy Signature {M}"
REQ = f"write to sam about {M}"

# ---------- 1. type → add at the start
body_sig, body_empty = box("0:5", "Message Body", SIG, multi=True), box("0:5", "Message Body", "\n", multi=True)
subj_full, unread = box("0:4", "Subject", "Re: hello"), box("0:6", "Body", None, multi=True)
s = FL.softened(step(body_sig), body_sig)
check("a 'type' into a message box with a signature becomes 'add at the start'", s.do == F.ADD_START and s.text == step(body_sig).text)
check("the plan then passes the rules", FL.vet(FL.soften([step(body_sig)]), REQ, "d", [body_sig]) is None)
check("without it the same plan is refused (the rule still stands)", FL.vet([step(body_sig)], REQ, "d", [body_sig]) is not None)
check("an empty box (one invisible character) stays a plain 'type'", FL.softened(step(body_empty), body_empty).do == F.TYPE)
check("a one-line box with text is left alone (still refused)",
      FL.softened(step(subj_full), subj_full).do == F.TYPE and FL.vet(FL.soften([step(subj_full)]), REQ, "d", [subj_full]) is not None)
check("a box that can't be read is never softened", FL.softened(step(unread), unread).do == F.TYPE)
objs = F.Field("0:7", "text", "Body", "", True, False, 0, 0, 1, 1, True, " ", 1, placeholders=1, blocks_empty=False)
check("a box holding only an image or attachment is never softened", FL.softened(step(objs), objs).do == F.TYPE)
mine = [F.Earlier("old text", "message", "Message Body", body_sig)]
check("a box Clicky typed into last time is never softened (that is a rewrite)", FL.softened(step(body_sig), body_sig, mine).do == F.TYPE)
check("replace and rewrite steps are untouched",
      FL.softened(step(body_sig, do=F.REPLACE), body_sig).do == F.REPLACE and FL.softened(step(body_sig, do=F.REWRITE), body_sig).do == F.REWRITE)
check("the added text is kept apart from the signature, and nothing of it is removed",
      FL.with_gap(s, body_sig) == s.text and SIG.startswith("\n\n"))
RECORDS.clear(); FL.soften([step(body_sig)])
check("the change is logged as a count, no text", any("1 step(s) changed from type to add at the start" in r for r in RECORDS) and not any(M in r for r in RECORDS))

# ---------- 2. rule names for the log
def rule(steps, fields, request=REQ, earlier=()): 
    found = FL.vet_rule(steps, request, "draft", fields, list(earlier)); return found[0] if found else None
check("rule: box_not_empty", rule([step(subj_full)], [subj_full]) == "box_not_empty")
check("rule: box_unreadable", rule([step(unread)], [unread]) == "box_unreadable")
check("rule: box_has_objects", rule([step(objs)], [objs]) == "box_has_objects")
check("rule: replace_not_asked", rule([step(subj_full, do=F.REPLACE, quote="change it all")], [subj_full]) == "replace_not_asked")
check("rule: own_text_not_found", rule([step(body_sig, do=F.REWRITE)], [body_sig]) == "own_text_not_found")
check("rule: made_up_contact", rule([step(body_empty, text="mail bob@nowhere.example")], [body_empty]) == "made_up_contact")
check("rule: none for a good plan", rule([step(body_empty)], [body_empty]) is None)
check("vet and vet_rule agree", FL.vet([step(subj_full)], REQ, "d", [subj_full]) == FL.vet_rule([step(subj_full)], REQ, "d", [subj_full])[1])

# ---------- 3. typing: the box as it is now
TARGET = WritingTarget(55, 998, "Opera GX", "Compose Mail - Gmail", 0, 0, 1000, 800)
class Typer:
    def __init__(self): self.calls = []
    async def type_draft(self, target, text, cancel, where="caret"):
        self.calls.append((where, text)); return TY.TypeResult(True, TY.Method.PASTE, text, len(text))
async def yes(t): return True
def fill(steps, now, move_ok=True, cancel=False, earlier=()):
    ty = Typer(); ev = asyncio.Event()
    if cancel: ev.set()
    async def move(target, place): return (move_ok, "" if move_ok else "focus didn't stay in that box", now if move_ok else None)
    out = asyncio.run(FL.run_steps(TARGET, steps, ty.type_draft, ev, yes, move, list(earlier)))
    return out, ty
out, ty = fill([step(body_empty)], body_sig)  # the signature turned up after the check
check("a signature that turned up after the check: the text is added before it, not refused",
      out.complete and ty.calls == [("start", step(body_empty).text)], (out.why, ty.calls))
out, ty = fill([step(body_empty)], body_empty)
check("an empty box: typed at the caret as before", out.complete and ty.calls[0][0] == "caret" and out.code == "")
out, ty = fill([step(subj_full)], subj_full)
check("a one-line box that has text now: nothing typed, code box_not_empty", not out.typed and ty.calls == [] and out.code == "box_not_empty")
out, ty = fill([step(body_empty)], None, move_ok=False)
check("focus didn't land: nothing typed, code focus_failed", ty.calls == [] and out.code == "focus_failed" and out.rest)
out, ty = fill([step(body_empty)], box("0:9", "Password", "", role="password text"))
check("a password box: nothing typed, code password_box", ty.calls == [] and out.code == "password_box")
out, ty = fill([step(body_empty)], body_empty, cancel=True)
check("Esc: nothing typed, code esc", ty.calls == [] and out.stopped and out.code == "esc")
out, ty = fill([F.Step("x", "message")], body_empty)
check("no box chosen: code no_box", out.code == "no_box" and ty.calls == [])

# ---------- 4. buttons with the first request on an inbox
addr, search = box("0:1", "Address field", "mail.google.com"), box("0:2", "Search mail", "")
check("inbox (address bar + empty search, no focus): the buttons are listed at once", needs_buttons([addr, search]))
check("compose open (a multi-line empty box): no buttons", not needs_buttons([addr, search, body_empty]))
check("a focused box: no buttons", not needs_buttons([addr, box("0:2", "Search mail", "", focused=True)]))
check("a timeout is logged in round numbers", F.describe_error(TimeoutError(), 1.98748) == "timed out after 2 s"
      and F.describe_error(TimeoutError(), 3.0) == "timed out after 3 s")

# ---------- 5. the actor's waits
A.POLL_S = 0.01
WINS, ACTIVE, LISTS, OPENED = {}, [1], [], []
WN.list_windows = lambda: list(WINS.values())
WN.window_info = lambda wid: WINS.get(wid)
WN.active_window_id = lambda: ACTIVE[0]
async def activate(wid): ACTIVE[0] = wid; return True
WN.activate = activate
def script_fields(*lists):
    seq = list(lists); calls = []
    async def f(pid):
        calls.append(time.monotonic()); return list(seq.pop(0) if len(seq) > 1 else seq[0])
    f.calls = calls; return f
def actor(limit_s=60.0):
    task = ActTask(limit_s=limit_s); shown = []
    return A.Actor(task, lambda: True, "", shown.append), task
GX = WN.WindowInfo(55, 998, "Opera GX", "Compose Mail - Gmail", 0, 0, 1000, 800)
compose = [addr, search, box("0:3", "To recipients", "", focused=True), box("0:4", "Subject", ""), body_empty]

async def settle(window, fields_fn, settle_s=0.5):
    A.list_fields, A.SETTLE_S = fields_fn, settle_s
    a, task = actor(); t0 = time.monotonic(); await a._settle(window); return time.monotonic() - t0
f = script_fields([addr], [addr], [addr], compose)
dt = asyncio.run(settle(GX, f))
check("a browser page with only its address bar listed is still loading: the wait goes on until the boxes are there",
      len(f.calls) >= 5, len(f.calls))
f = script_fields([addr])
dt = asyncio.run(settle(GX, f, settle_s=0.15))
check("a page that never lists more: the wait ends at its limit", 0.12 < dt < 0.5, f"{dt:.2f}")
f = script_fields([addr, search], compose, compose)
asyncio.run(settle(GX, f))
check("a box list that is still changing isn't ready yet (two looks the same are needed)", len(f.calls) == 3, len(f.calls))
NOTES = WN.WindowInfo(60, 700, "Mousepad", "notes", 0, 0, 1, 1)
f = script_fields([box("0:1", "editor", "", multi=True)])
dt = asyncio.run(settle(NOTES, f))
check("a desktop app with one box is ready after two looks", len(f.calls) == 2 and dt < 0.2, (len(f.calls), dt))
SIGN = WN.WindowInfo(56, 998, "Opera GX", "Sign in - Google Accounts", 0, 0, 1, 1)
f = script_fields([box("0:1", "Email or phone", "")])
dt = asyncio.run(settle(SIGN, f))
check("a sign-in page isn't waited on for more boxes", len(f.calls) == 2 and dt < 0.2, (len(f.calls), dt))
check("the wait's limits are constants", (A.OPEN_WAIT_S, A.BROWSER_MIN_BOXES, A.PRESS_WAIT_S) == (15.0, 2, 3.0))

async def press(fields_fn, press_wait=0.4):
    A.list_fields, A.PRESS_MIN_S, A.PRESS_WAIT_S = fields_fn, 0.0, press_wait
    pressed = []
    async def fake_press(pid, button): pressed.append(button.name); return True, ""
    A.press_button = fake_press
    a, task = actor(); task.expected = ExpectedWindow(55, 998, "Opera GX", ()); WINS.clear(); WINS[55] = GX
    t0 = time.monotonic()
    why = await a.press(GX.as_target(), Button("0:9", "push button", "Compose"), True, "opens the compose box")
    return why, pressed, time.monotonic() - t0, a
inbox = [addr, search]
f = script_fields(inbox, inbox, inbox, compose)
why, pressed, dt, a = asyncio.run(press(f))
check("after a press Clicky waits until the box list changes, then carries on", why is None and pressed == ["Compose"] and dt < 0.3, f"{dt:.2f}")
f = script_fields(inbox)
RECORDS.clear()
why, pressed, dt, a = asyncio.run(press(f, press_wait=0.15))
check("a press that changes nothing: the wait ends at its limit, and the log says so",
      why is None and 0.12 < dt < 0.5 and any("was the same" in r for r in RECORDS), f"{dt:.2f}")
why, pressed, dt, a = asyncio.run(press(script_fields(inbox)) if False else press(script_fields(inbox), 0.05))
async def refused():
    A.list_fields = script_fields(inbox); pressed = []
    async def fake_press(pid, button): pressed.append(button.name); return True, ""
    A.press_button = fake_press
    a, task = actor(); task.expected = ExpectedWindow(55, 998, "Opera GX", ())
    out = []
    for name, safe in (("Send", True), ("Compose", False), ("Compose", "true"), ("", True), ("Delete forever", True)):
        out.append(await a.press(GX.as_target(), Button("0:9", "push button", name), safe, "opens a box"))
    return out, pressed, a.last_code
out, pressed, code = asyncio.run(refused())
check("Send, an unsafe verdict, a non-boolean verdict, a nameless button and Delete are all refused, nothing pressed",
      all(o is not None for o in out) and pressed == [] and code == "button_refused", (out, pressed))

# ---------- 6. the link's tab in a browser window that isn't active
GMAIL = next(l for l in LINKS if l.key == "gmail_compose")
async def open_link(after, active=1, wait_s=0.3, settle=compose):
    A.OPEN_WAIT_S, A.SETTLE_S = wait_s, 0.2
    A.list_fields = script_fields(settle)
    WINS.clear()
    WINS[1] = WN.WindowInfo(1, 500, "Xfce4-terminal", "Terminal", 0, 0, 1, 1)
    WINS[55] = WN.WindowInfo(55, 998, "Opera GX", "Instagram", 0, 0, 1, 1)
    ACTIVE[0] = active
    def fake_open(link, command): OPENED.append(link.key); after()
    A.open_link = fake_open
    a, task = actor()
    task.expected = ExpectedWindow(1, 500, "Xfce4-terminal", ())
    target, why = await a.open(OpenOption("L1", LINK, GMAIL.label, "email", "gmail", GMAIL))
    return target, why, a, task
def retitle(title, cls="Opera GX"):
    def go(): WINS[55] = WN.WindowInfo(55, 998, cls, title, 0, 0, 1, 1)
    return go
target, why, a, task = asyncio.run(open_link(retitle("Compose Mail - someone - Gmail")))
check("the new tab is found in an Opera GX window that wasn't the active one, and Clicky switches to it",
      target is not None and target.window_id == 55 and ACTIVE[0] == 55 and a.last_code == "", why)
check("the window Clicky works in next is that page (its title must keep the word)", task.expected.window_id == 55 and "gmail" in task.expected.markers)
RECORDS.clear()
target, why, a, task = asyncio.run(open_link(lambda: None))
check("no page window: 'didn't open in time', code no_window_in_time", target is None and "didn't open in time" in why and a.last_code == "no_window_in_time")
check("the log says what was seen instead, as counts", any("no page window within" in r and "0 window(s) new or retitled" in r for r in RECORDS), RECORDS[-2:])
target, why, a, task = asyncio.run(open_link(retitle(f"Some other page {M}")))
check("a retitled window without the page's words isn't taken", target is None)
check("no window title ever reaches the log", not any(M in r for r in RECORDS))
target, why, a, task = asyncio.run(open_link(retitle("Compose Mail - Gmail", cls="Thunar")))
check("a window that isn't a browser isn't taken, whatever its title", target is None)
target, why, a, task = asyncio.run(open_link(retitle("Sign in - Google Accounts")))
check("a sign-in page in the browser is taken (the user is then asked to sign in)", target is not None and target.window_id == 55)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
