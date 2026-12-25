"""Acting: the one re-ask with the buttons listed, after an answer that names a button that wasn't listed.
(the inbox case), plus its limits: once per check, a step for the limits, the same press rules.

Offscreen Qt and fakes only: a fake check, fake window list, fake link opener, fake button press,
fake Esc grab, fake typer, fake clipboard. Nothing is opened, clicked, typed or captured for real.
No network."""
import asyncio, logging, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
TMPROOT = tempfile.mkdtemp(prefix="clicky-actloop-")
os.environ["XDG_STATE_HOME"] = TMPROOT
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
os.environ["MY_NAME"] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

from PyQt6.QtWidgets import QApplication
app = QApplication([])
from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
st.HIDE_FOR_LOOK_S = 0  # R5: these checks step the Write loop on fixed waits; the hide still happens, without the compositor wait
st.CompanionStateMachine._warm_up = lambda self: None
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.ui.overlay import Overlay
from clicky.writing import fields as F
from clicky.writing import typer as TY
from clicky.acting import actor as A
from clicky.acting import links as L
from clicky.acting import options as O
from clicky.acting import windows as WN

# ---------- logging: everything Clicky logs, to check no draft text is ever in it
records = []
class Keep(logging.Handler):
    def emit(self, record): records.append(record.getMessage())
logging.getLogger().addHandler(Keep()); logging.getLogger().setLevel(logging.INFO)

# ---------- fakes
STRONG = ModelChoice("strong", "gemini-3.8-flash", "medium", 20)
class Router:
    def __init__(self, replies): self.replies = list(replies)
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        text = self.replies.pop(0) if self.replies else "an answer"
        on_text(text)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), STRONG, 1, None)
class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def generate_text(self, *a, **k): return '{"piece": 1}'
    async def aclose(self): pass

grabs = []
class FakeEsc:
    fail = False
    def __init__(self, on_escape, deadline_s, what="typing"):
        self.on_escape, self.what, self.released, self.expired, self.extended = on_escape, what, False, False, 0.0
        grabs.append(self)
    def acquire(self): return not FakeEsc.fail
    def extend(self, s): self.extended += s
    def release(self): self.released = True
st.EscGrab = FakeEsc
clipboard = []
async def fake_clip(text): clipboard.append(text); return True
st.set_clipboard_text = fake_clip
st.refresh_target = lambda t: t
st.cleared_screens = lambda i: []

INSTA = WN.WindowInfo(22, 998, "Opera", "Instagram", 0, 0, 1920, 1080)
NOTES = WN.WindowInfo(33, 997, "Mousepad", "notes.txt", 0, 0, 800, 600)
INBOX = WN.WindowInfo(44, 998, "Opera", "Inbox (3) - me@gmail.com - Gmail", 0, 0, 1920, 1080)
COMPOSE = WN.WindowInfo(55, 998, "Opera", "Compose Mail - me@gmail.com - Gmail", 0, 0, 1920, 1080)
SIGNIN = WN.WindowInfo(55, 998, "Opera", "Sign in - Google Accounts", 0, 0, 1920, 1080)
WINS, ACTIVE = {}, [22]
def set_windows(*ws, active=None):
    WINS.clear(); WINS.update({w.window_id: w for w in ws}); ACTIVE[0] = active if active is not None else ws[0].window_id
WN.list_windows = lambda limit=20: list(WINS.values())
WN.window_info = lambda wid: WINS.get(wid)
WN.active_window_id = lambda: ACTIVE[0]
activated = []
async def fake_activate(wid, wait_s=2.0):
    activated.append(wid)
    if wid in WINS: ACTIVE[0] = wid; return True
    return False
WN.activate = fake_activate
opened = []
OPENS = {"next": [COMPOSE]}  # the window that appears when a link opens
def fake_open(link, command):
    opened.append((link.key, command))
    nxt = OPENS["next"].pop(0) if OPENS["next"] else None
    if nxt is not None:
        WINS[nxt.window_id] = nxt; ACTIVE[0] = nxt.window_id
A.open_link = fake_open
async def fake_fields(pid): return [F.Field("0:1", "entry", "To", "", False, True, 0, 0, 10, 10, True, "", 0)]
A.list_fields = fake_fields
pressed = []
async def fake_press(pid, button): pressed.append(button.name); return True, ""
A.press_button = fake_press
A.POLL_S, A.PRESS_MIN_S, A.PRESS_WAIT_S, A.SETTLE_S = 0.01, 0.0, 0.05, 0.3
moves = []
async def fake_move(target, place): moves.append((target.window_id, place.field.name)); return True, "", place.field
st.move_to = fake_move
ops = []
class Typer:
    async def activate(self, target): return True
    async def type_draft(self, target, draft, cancel, where="caret"):
        ops.append((target.window_id, draft)); return TY.TypeResult(True, TY.Method.INSERT, draft, len(draft))
    async def rewrite_part(self, *a): return TY.TypeResult(False, why_not="x")
    async def aclose(self): pass
keys_sent = []
async def record_run(*cmd, stdin=None, timeout=5.0):
    keys_sent.append(cmd); return 0, ""
TY._run = record_run

def field(id, name, multi=False, y=100, text=""):
    return F.Field(id, "text" if multi else "entry", name, "", multi, False, 10, y, 500, 30, True, text, len(text))
TO, SUBJ, BODY = field("0:1", "To", y=100), field("0:2", "Subject", y=140), field("0:3", "Message Body", True, y=180)
def step(f, text, what, main=False):
    return F.Step(__import__("gate_fakes").model(text), what, "type", F.Place(field=f), main)  # B3: a gated reply
DRAFT = "Running late, there by 5."
REQ = "write an email to sam@x.com that I'm running late"
GO = F.CheckResult(F.GO, steps=[step(TO, "sam@x.com", "recipient address"), step(SUBJ, "Running late", "subject"),
                                step(BODY, "Hey Sam,\n\nRunning late, there by 5.\n\nBest regards,\nSam", "message", True)],
                   decided_by="fast", fields=[TO, SUBJ, BODY])
REPLY_BTN = O.Button("0:1.4", "push button", "Reply", "", "", 10, 900, 60, 20)
SEND_BTN = O.Button("0:1.5", "push button", "Send", "", "", 80, 900, 60, 20)

# The fake check: one scripted answer per call. An entry may be a function of the call's kwargs.
SCRIPT = {"answers": [], "delay": 0.0, "stubborn": False}
calls = []
async def fake_check(draft, request, target, client, fast, strong, limits, capture, *a, **k):
    calls.append(dict(target=target, acting=k.get("acting"), tag=k.get("tag"), with_buttons=k.get("with_buttons", False)))
    if SCRIPT["delay"]:
        try:
            await asyncio.sleep(SCRIPT["delay"])
        except asyncio.CancelledError:
            if not SCRIPT["stubborn"]:
                raise
            await asyncio.sleep(0)  # a late answer that comes back anyway
    nxt = SCRIPT["answers"].pop(0) if SCRIPT["answers"] else GO
    r = nxt(k) if callable(nxt) else nxt
    return F.CheckResult(r.status, steps=list(r.steps), why=r.why, decided_by="fast", fields=list(r.fields),
                         open_option=r.open_option, press=r.press, safe=r.safe, does=r.does,
                         blocked_kind=r.blocked_kind, missing=list(r.missing), tag=r.tag if r.tag is not None else k.get("tag"))
st.check_plan = fake_check
st.app_options = lambda: []  # no real .desktop files here (offline_acting_apps covers them)

def open_answer(option_id):
    return lambda k: F.CheckResult(F.OPEN, open_option=k["acting"].option(option_id), why="wrong page")
def press_answer(button, safe=True, does="opens the reply box"):
    return F.CheckResult(F.FOCUS, press=button, safe=safe, does=does, buttons=[button])

loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
ov = Overlay(); sm = st.CompanionStateMachine(ov); b = ov._bubble
sm.act_on = True  # off for good in Zov; this suite tests the code until it is deleted
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm._typer = Typer(); sm._gemini = Gem()
explains = []
_real_explain = sm._explain
sm._explain = lambda text: (explains.append(text), _real_explain(text))
LINK_GMAIL = next(f"L{i}" for i, l in enumerate(L.LINKS, 1) if l.key == "gmail_compose")
LINK_DOC = next(f"L{i}" for i, l in enumerate(L.LINKS, 1) if l.key == "google_doc")

def reset(*answers, wins=(INSTA,), active=None, delay=0.0, stubborn=False, opens=(COMPOSE,)):
    SCRIPT.update(answers=list(answers), delay=delay, stubborn=stubborn)
    OPENS["next"] = list(opens)
    set_windows(*wins, active=active)
    for lst in (calls, opened, pressed, moves, ops, clipboard, grabs, explains, activated, keys_sent): lst.clear()
    FakeEsc.fail = False
    sm._writing_target = WINS[(active or wins[0].window_id)].as_target()
    sm._last_fill = None; sm._last_draft = None
def send(wait=True):
    sm._persisted.agent_mode = "writing"; sm._router = Router([DRAFT]); sm._web_search = None
    ov.prompt_submitted.emit(REQ, None, AskOptions()); app.processEvents()
    task = sm._current_task
    if wait and task is not None:
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True)); app.processEvents()
    return task
def run_for(s): loop.run_until_complete(asyncio.sleep(s)); app.processEvents()
def finish(task): loop.run_until_complete(asyncio.gather(task, return_exceptions=True)); app.processEvents()
def typed_in(): return sorted({w for w, _ in ops})

COMPOSE_BTN = O.Button("0:1.9", "push button", "Compose", "", "", 20, 160, 140, 55)
def need_buttons(k):
    # What fields.read_reply makes of {"status": "focus", "press": 1} when no buttons were listed.
    return F.CheckResult(F.NEED_BUTTONS, why="needs the compose window", buttons=[])
def compose_when_listed(k):
    return press_answer(COMPOSE_BTN, does="opens the compose window") if k.get("with_buttons") else need_buttons(k)

# ============ 1. the inbox case: a button that wasn't listed → asked again with the list → pressed → typed
reset(need_buttons, compose_when_listed, GO, wins=(INBOX,))
send()
check("1. first check: normal (no forced button list)", calls[0]["with_buttons"] is False, calls)
check("1. second check: asked again with the buttons listed, as the next step",
      calls[1]["with_buttons"] is True and calls[1]["tag"] == (calls[0]["tag"][0], 1), calls[:2])
check("1. the button from the list is pressed once", pressed == ["Compose"], pressed)
check("1. the check after the press is a normal one again", len(calls) == 3 and calls[2]["with_buttons"] is False
      and calls[2]["tag"][1] == 2, calls)
check("1. the draft is typed into that window", typed_in() == [44] and len(ops) == 3, ops)
check("1. the bubble says it looks at the buttons", "looking at the buttons in the window…" in explains, explains)
check("1. the log says so (no draft text)", any("asking again with the buttons listed" in r for r in records)
      and not any(DRAFT in r for r in records))

# ============ 2. the re-asked answer is still unusable → the click wait (no third ask)
reset(need_buttons, need_buttons, GO, wins=(INBOX,))
task = send(wait=False)
run_for(0.3)
check("2. second unusable answer → the click wait", sm._waiting is not None and sm._waiting.kind == "box"
      and "Click the box" in b._explain.text(), b._explain.text())
check("2. exactly two checks, nothing pressed or typed", len(calls) == 2 and pressed == [] and ops == [], (len(calls), pressed))
check("2. the click wait isn't the 'too slow' wording", F.TOO_SLOW_TEXT not in b._explain.text())
sm.escape_pressed(); finish(task)

# ============ 3. never twice in one check, but again after an action (a new check)
reset(need_buttons, compose_when_listed, need_buttons, compose_when_listed, GO, wins=(INBOX,))
send()
check("3. one re-ask per check; a new check after the press may re-ask once",
      [c["with_buttons"] for c in calls] == [False, True, False, True, False] and pressed == ["Compose", "Compose"], ([c["with_buttons"] for c in calls], pressed))

# ============ 4. the re-ask counts as a step for the limits
seen = []
real_task = st.ActTask
def small_task():
    t = real_task(max_steps=1); seen.append(t); return t
st.ActTask = small_task
reset(need_buttons, compose_when_listed, GO, wins=(INBOX,))
send()
st.ActTask = real_task
check("4. max 1 step: the re-ask uses it, so the press is refused by the step limit",
      pressed == [] and ops == [] and "1 steps" in b._explain.text() and seen[0].steps_used == 1, (pressed, b._explain.text()))
reset(*[need_buttons, compose_when_listed] * 6, wins=(INBOX,))
send()
check("4. re-asks and presses together stop at 8 steps", len(pressed) == 4 and ops == [] and "8 steps" in b._explain.text(),
      (len(pressed), b._explain.text()))

# ============ 5. the press rules still apply to the re-asked answer
SEND = O.Button("0:1.5", "push button", "Send", "", "", 80, 900, 60, 20)
reset(need_buttons, lambda k: press_answer(SEND, safe=True, does="opens a box"), GO, wins=(INBOX,))
send()
check("5. re-asked answer naming 'Send' → refused by the forbidden-word list", pressed == [] and ops == []
      and "forbidden" in b._explain.text(), b._explain.text())
reset(need_buttons, lambda k: press_answer(COMPOSE_BTN, safe=None), GO, wins=(INBOX,))
send()
check("5. re-asked answer with no safe verdict → not pressed", pressed == [] and ops == [], pressed)
reset(need_buttons, lambda k: press_answer(COMPOSE_BTN, safe=False), GO, wins=(INBOX,))
send()
check("5. re-asked answer 'unsafe' → not pressed", pressed == [] and ops == [], pressed)
reset(need_buttons, lambda k: press_answer(COMPOSE_BTN, does="sends the email"), GO, wins=(INBOX,))
send()
check("5. Gemini's own note says it sends → refused", pressed == [] and ops == [], pressed)

# ============ 6. the re-ask may answer "open" (a link) instead
reset(need_buttons, open_answer(LINK_GMAIL), GO, wins=(INBOX,))
send()
check("6. re-asked answer 'open Gmail compose' → the link, then typed there",
      opened and opened[0][0] == "gmail_compose" and typed_in() == [55], (opened, ops))

# ============ 7. Esc during the re-ask: nothing acts
reset(need_buttons, compose_when_listed, GO, wins=(INBOX,), delay=0.2, stubborn=True)
task = send(wait=False)
run_for(0.3)  # the first answer arrives; the re-ask is now waiting
sm.escape_pressed(); finish(task)
check("7. Esc while the re-ask waits → the late answer never presses or types", pressed == [] and ops == [], (pressed, ops))

# ============ 8. acting switched off: a NEED_BUTTONS answer never re-asks
sm.act_on = False
reset(need_buttons, compose_when_listed, wins=(INBOX,))
send()
check("8. acting off: no re-ask, nothing pressed", len(calls) == 1 and pressed == [] and calls[0]["acting"] is None, calls)
sm.act_on = True

print(f"{sum(PASS)}/{len(PASS)} passed")
