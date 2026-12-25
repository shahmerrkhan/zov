"""Acting, step 4: the acting loop inside Clicky — open by link, switch windows, press, wait for
the user, hand the new window to the where-to-type typing; Esc, limits, late answers, the switch.

Offscreen Qt and fakes only: a fake check, fake window list, fake link opener, fake button press,
fake Esc grab, fake typer, fake clipboard. Nothing is opened, clicked, typed or captured for real.
No network."""
import asyncio, logging, os, sys, tempfile, threading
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
from clicky.config import settings
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.ui.overlay import Overlay
from clicky.writing import fields as F
from clicky.writing import target as T
from clicky.writing import typer as TY
from clicky.acting import actor as A
from clicky.acting import guard as G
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
    calls.append(dict(target=target, acting=k.get("acting"), tag=k.get("tag")))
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

# ============ 1. Instagram → open Gmail compose by link → type there
reset(open_answer(LINK_GMAIL), GO, wins=(INSTA, NOTES))
send()
check("1. the first check gets the places: links, open windows (not the current one), with a tag",
      calls[0]["acting"] is not None and calls[0]["acting"].option(LINK_GMAIL).ref.key == "gmail_compose"
      and any(o.kind == O.WINDOW and o.ref.window_id == 33 for o in calls[0]["acting"].options)
      and not any(o.kind == O.WINDOW and o.ref.window_id == 22 for o in calls[0]["acting"].options)
      and calls[0]["tag"][1] == 0, calls[0])
check("1. the link is opened once, with LINK_BROWSER_COMMAND, from the table only",
      opened == [("gmail_compose", settings.link_browser_command)], opened)
check("1. the second check runs on the window that opened, for the next step",
      calls[1]["target"].window_id == 55 and calls[1]["tag"] == (calls[0]["tag"][0], 1), [c["target"] for c in calls])
check("1. the draft is typed into the new window only", typed_in() == [55] and len(ops) == 3, ops)
check("1. each step is shown in the bubble", "opening Gmail: write a new email…" in explains, explains)
check("1. Esc is held from the first action through typing (one grab, extended for typing), then released",
      len(grabs) == 1 and grabs[0].what == "acting" and grabs[0].extended > 0 and grabs[0].released, grabs)
check("1. the task is over afterwards", sm._act_task is None)
check("1. no key at all was sent by the acting part (and never Enter / Ctrl+Enter)",
      not any(c[:2] == ("xdotool", "key") for c in keys_sent))

# ============ 2. cheapest first: the check picks the open Gmail window → the link is opened instead
reset(lambda k: F.CheckResult(F.OPEN, open_option=next(o for o in k["acting"].options if o.kind == O.WINDOW and o.ref.window_id == 44)),
      GO, wins=(INSTA, INBOX))
send()
check("2. a window of a service that has a link → the link (no window switch)",
      opened and opened[0][0] == "gmail_compose" and activated == [] and typed_in() == [55], (opened, activated, ops))

# ============ 3. switch to an open app window (no link for it)
reset(lambda k: F.CheckResult(F.OPEN, open_option=next(o for o in k["acting"].options if o.kind == O.WINDOW and o.ref.window_id == 33)),
      GO, wins=(INSTA, NOTES))
send()
check("3. switching to an open window: activated, then typed there", activated == [33] and opened == [] and typed_in() == [33],
      (activated, ops))
check("3. the bubble says so", any(e.startswith("switching to Mousepad") for e in explains), explains)

# ============ 4. Esc while the first check waits, and Gemini answers late anyway
reset(open_answer(LINK_GMAIL), GO, delay=0.3, stubborn=True)
task = send(wait=False)
run_for(0.1)
sm.escape_pressed()
finish(task)
check("4. Esc during a wait: the late answer never acts (nothing opened, pressed or typed)",
      opened == [] and pressed == [] and ops == [], (opened, ops))
check("4. the bubble says it stopped", b._explain.text().startswith("Stopped before typing."), b._explain.text())

# ============ 5. Esc from the grab's thread while the link is opening
reset(open_answer(LINK_GMAIL), GO, opens=())  # the page never shows up
task = send(wait=False)
run_for(0.15)
check("5. (the open is waiting for the page)", opened and sm._act_task is not None and grabs)
threading.Thread(target=grabs[0].on_escape).start()
finish(task)
check("5. Esc from the grab: stopped at once, no second check, nothing typed",
      len(calls) == 1 and ops == [] and b._explain.text().startswith("Stopped."), (len(calls), b._explain.text()))

# ============ 6. a second / stale answer for the same step is dropped
def stale(k):
    r = F.CheckResult(F.OPEN, open_option=k["acting"].option(LINK_DOC)); r.tag = (k["tag"][0], 0); return r
reset(open_answer(LINK_GMAIL), stale)
send()
check("6. an answer tagged for an earlier step is dropped: no second open, nothing typed",
      [o[0] for o in opened] == ["gmail_compose"] and ops == [], (opened, ops))

# ============ 7. forbidden button: refused by the list even when Gemini says safe
reset(press_answer(SEND_BTN, safe=True, does="opens a box"), GO, wins=(NOTES,))
send()
check("7. 'Send' is never pressed, whatever Gemini says", pressed == [] and ops == [], pressed)
check("7. the bubble says why", "won't press" in b._explain.text() and "forbidden" in b._explain.text(), b._explain.text())

# ============ 8. no verdict from Gemini → refused
reset(press_answer(REPLY_BTN, safe=None), GO, wins=(NOTES,))
send()
check("8. no safe verdict (Gemini slow, failed or silent) → not pressed", pressed == [] and ops == [], pressed)
reset(press_answer(REPLY_BTN, safe=True, does="sends the reply"), GO, wins=(NOTES,))
send()
check("8. Gemini's own note says it sends → refused by the list", pressed == [] and ops == [])

# ============ 9. a safe, named button: pressed, then typed
reset(press_answer(REPLY_BTN), GO, wins=(NOTES,))
send()
check("9. 'Reply' pressed once, then the draft typed into the same window",
      pressed == ["Reply"] and typed_in() == [33], (pressed, ops))
check("9. the bubble showed the press", 'pressing "Reply"…' in explains, explains)

# ============ 10. the step limit
reset(*[press_answer(REPLY_BTN)] * 12, wins=(NOTES,))
send()
check("10. at most 8 actions per task, then it stops with the reason",
      len(pressed) == 8 and ops == [] and "8 steps" in b._explain.text(), (len(pressed), b._explain.text()))

# ============ 11. the time limit
real_task = st.ActTask
st.ActTask = lambda: real_task(limit_s=0.25)
reset(*[press_answer(REPLY_BTN)] * 12, wins=(NOTES,), delay=0.1)
send()
st.ActTask = real_task
check("11. past the time limit no more actions; it stops with the reason",
      0 < len(pressed) < 8 and ops == [] and "longer than" in b._explain.text(), (len(pressed), b._explain.text()))

# ============ 12. the window that Clicky works in is gone, or shows another page
def close_it(k):
    WINS.pop(55, None); return GO
reset(open_answer(LINK_GMAIL), close_it)
send()
check("12. the opened window closed → stop, nothing typed", ops == [] and "gone" in b._explain.text(), b._explain.text())
def other_page(k):
    WINS[55] = WN.WindowInfo(55, 998, "Opera", "Instagram", 0, 0, 1920, 1080); return GO
reset(open_answer(LINK_GMAIL), other_page)
send()
check("12. the opened tab now shows another page → stop, nothing typed",
      ops == [] and "different page" in b._explain.text(), b._explain.text())
def other_app(k):
    WINS[55] = WN.WindowInfo(55, 998, "Firefox", "Gmail", 0, 0, 1920, 1080); return GO
reset(open_answer(LINK_GMAIL), other_app)
send()
check("12. the window is another app now → stop", ops == [] and "different app" in b._explain.text(), b._explain.text())

# ============ 13. a sign-in page: Clicky asks, waits for "done", then carries on
reset(open_answer(LINK_GMAIL), GO, GO, opens=(SIGNIN,))
task = send(wait=False)
run_for(0.3)
check("13. a sign-in page (title) → Clicky asks and waits; nothing typed yet",
      ops == [] and sm._waiting is not None and sm._waiting.kind == "page" and '"done"' in b._explain.text(), b._explain.text())
check("13. while it waits, Esc isn't held (it goes back to the user's apps)", grabs and grabs[0].released)
WINS[55] = COMPOSE  # the user signed in
check("13. 'done' is taken by the wait", sm._offer_reply("done", False))
finish(task)
check("13. after 'done': checked again and typed into the page", typed_in() == [55], ops)
reset(lambda k: F.CheckResult(F.BLOCKED, blocked_kind="captcha", why="a captcha is showing"), GO, wins=(NOTES,))
task = send(wait=False)
run_for(0.2)
check("13. Gemini's 'blocked' (captcha) → Clicky asks", sm._waiting is not None and "captcha" in b._explain.text(), b._explain.text())
sm.escape_pressed()
finish(task)
check("13. Esc during that wait → stopped, nothing typed", ops == [] and b._explain.text().startswith("Stopped"), b._explain.text())
reset(open_answer(LINK_GMAIL), GO, opens=(WN.WindowInfo(55, 998, "Opera", "Compose Mail - Gmail", 0, 0, 1, 1),))
async def pw_fields(pid): return [F.Field("0:1", "password text", "Password", "", False, True, 0, 0, 1, 1, False, None, 0)]
def pw_page(k):
    return F.CheckResult(F.GO, steps=list(GO.steps), fields=[F.Field("0:1", "password text", "Password", "", False, True, 0, 0, 1, 1, False, None, 0)])
reset(open_answer(LINK_GMAIL), pw_page)
A.list_fields = pw_fields
task = send(wait=False)
run_for(0.3)
A.list_fields = fake_fields
check("13. a password box in the page Clicky opened → Clicky asks (never types a password)",
      ops == [] and sm._waiting is not None and "password" in b._explain.text(), b._explain.text())
sm.escape_pressed(); finish(task)

# ============ 14. the tray switch off: nothing acts
sm.act_on = False
reset(open_answer(LINK_GMAIL), wins=(INSTA,))
SCRIPT["answers"] = [lambda k: F.CheckResult(F.OPEN, open_option=O.OpenOption("L1", O.LINK, "x", ref=L.LINKS[0]))]
send()
check("14. switch off: the check gets no places and no tag", calls[0]["acting"] is None and calls[0]["tag"] is None, calls[0])
check("14. switch off: even an 'open' answer opens and types nothing", opened == [] and ops == [] and grabs == [], (opened, ops))
check("14. switch off: the draft is shown and copied instead", len(clipboard) == 1 and clipboard[0] in b.text(), (clipboard, b.text()))
sm.act_on = True

# ============ 15. at most 2 new windows or tabs
DOC = WN.WindowInfo(66, 998, "Opera", "Untitled document - Google Docs", 0, 0, 1, 1)
DOC2 = WN.WindowInfo(67, 998, "Opera", "Untitled document - Google Docs", 0, 0, 1, 1)
reset(open_answer(LINK_GMAIL), open_answer(LINK_DOC), open_answer(LINK_DOC), GO, opens=(COMPOSE, DOC, DOC2))
send()
check("15. a third open in one task is refused", len(opened) == 2 and ops == [] and "more than 2" in b._explain.text(),
      (opened, b._explain.text()))

# ============ 16. Esc can't be grabbed → nothing acts
reset(open_answer(LINK_GMAIL), GO)
FakeEsc.fail = True
send()
check("16. Esc can't be held → nothing opened or typed", opened == [] and ops == [] and "Esc" in b._explain.text(), b._explain.text())
FakeEsc.fail = False

# ============ 17. "missing": To left empty and said so
missing_go = F.CheckResult(F.GO, steps=[step(SUBJ, "Running late", "subject"), step(BODY, "Hey Sam,\n\nlate", "message", True)],
                           fields=[TO, SUBJ, BODY], missing=["recipient address"])
reset(missing_go, wins=(NOTES,))
send()
check("17. a missing address: To left empty, and the bubble says so",
      ops and "Left empty: recipient address" in b._explain.text(), b._explain.text())

# ============ 18. only one acting task at a time
reset(open_answer(LINK_GMAIL), GO, delay=0.2)
t1 = send(wait=False); run_for(0.05)
first = sm._act_task
SCRIPT.update(answers=[GO], delay=0.0)
t2 = send(wait=False)
finish(t1); finish(t2)
check("18. a new draft stops the running task (it never acts again)", first is not None and first.stopped and opened == [], opened)

# ============ 19. the log never holds draft text
leaks = [m for m in records if "Running late, there by 5" in m or "Hey Sam" in m or "sam@x.com" in m]
check("19. no draft text, box text or address in the log", not leaks, leaks[:3])
check("19. the log does record the actions (kinds and ids, no text)",
      any("open link gmail_compose" in m for m in records) and any("press a push button" in m for m in records))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
