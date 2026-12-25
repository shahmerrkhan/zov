"""Step C: a Write draft going through the where-to-type check inside Clicky (offscreen Qt + fakes).

The check itself, the safety rules and the waits have their own suites (offline_fields, offline_fill);
here: the wiring in the state machine. Fake check results, fake typer, fake focus moves and polling,
fake Gemini, fake Esc grab, fake clipboard. Nothing is typed, clicked or captured for real. No network."""
import asyncio, os, sys, tempfile, shutil
sys.path.insert(0, sys.argv[1])
TMPROOT = tempfile.mkdtemp(prefix="clicky-place-")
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
st.CompanionStateMachine._warm_up = lambda self: None  # no network here; the warm-up is tested in offline_speed
from clicky.config import settings
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.ui.overlay import Overlay
from clicky.writing import fields as F
from clicky.writing import fill as FL
from clicky.writing import my_name as N
from clicky.writing import target as T
from clicky.writing import typer as TY
from clicky.state_store import load_state

STRONG = ModelChoice("strong", "gemini-3.8-flash", "medium", 20)
class Router:
    """Drafts: each call returns the next reply; a non-draft (vision) question just answers."""
    def __init__(self, replies): self.replies, self.calls = list(replies), []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        self.calls.append(request.user_prompt)
        text = self.replies.pop(0) if self.replies else "an answer"
        on_text(text)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), STRONG, 1, None)
class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Fake Gemini for the quick calls: the name reply and the click-wait match."""
    def __init__(self): self.calls, self.name_reply, self.match_reply = [], '{"kind": "name", "name": "Shahmeer Khan"}', '{"piece": 1}'
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((system_prompt[:30], request.user_prompt))
        return self.name_reply if "clicky asked the user what name" in system_prompt else self.match_reply
    async def aclose(self): pass

grabs = []
class FakeEsc:
    def __init__(self, on_escape, deadline_s, what="typing"): self.released, self.expired = False, False; grabs.append(self)
    def acquire(self): return True
    def extend(self, s): pass
    def release(self): self.released = True
st.EscGrab = FakeEsc
clipboard = []
async def fake_clip(text): clipboard.append(text); return True
st.set_clipboard_text = fake_clip
st.refresh_target = lambda t: t
st.cleared_screens = lambda i: []

WEB = T.WritingTarget(22, 998, "Google-chrome", "Gmail", 0, 0, 1920, 1080)
OTHER = T.WritingTarget(33, 997, "Firefox", "notes", 0, 0, 800, 600)
def field(id, name, multi=False, y=100, text=""):
    return F.Field(id, "text" if multi else "entry", name, "", multi, False, 10, y, 500, 30 if not multi else 300, True, text, len(text))
TO, SUBJ, BODY = field("0:1", "To recipients", y=100), field("0:2", "Subject", y=140), field("0:3", "Message Body", True, y=180)
def step(f, text, what, main=False, do="type", quote=""):
    return F.Step(__import__("gate_fakes").model(text), what, do, F.Place(field=f) if f else None, main, quote)  # B3: a gated reply
REQ = "email sam@x.com that I'll be there by 5"
DRAFT = "I'll be there by 5."
EMAIL = [step(TO, "sam@x.com", "recipient address"), step(SUBJ, "Running late", "subject"),
         step(BODY, "Hey Sam,\n\nI'll be there by 5.\n\nThanks,\n{MY_NAME}", "message", main=True)]

CHECK = {"result": None, "delay": 0.0, "screen": None}  # "screen": the boxes showing in the window (None: the plan's own boxes)
checks = []; earliers = []
async def fake_check(draft, request, target, client, fast, strong, limits, capture, *a, **k):
    checks.append((draft, request, target)); earliers.append(list(k.get("earlier", [])))
    await asyncio.sleep(CHECK["delay"])
    r = CHECK["result"]
    out = F.CheckResult(r.status, steps=list(r.steps), why=r.why, name_on_screen=r.name_on_screen,
                        decided_by="fast", fields=[TO, SUBJ, BODY], focused=TO)
    if k.get("decide_follow_up"):
        # Like the real check since Phase A commit c: a follow-up only when what Clicky typed last
        # time is still in a box showing in the window.
        screen = CHECK["screen"] or [s.place.field for s in r.steps if s.place and s.place.field]
        earlier = list(k.get("earlier", []))
        out.earlier = earlier if F.still_typed(screen, earlier) else []
    return out
st.check_plan = fake_check
moves = []
async def fake_move(target, place):
    moves.append(place.field.name if place.field else place.point)
    return True, "", place.field
st.move_to = fake_move
ops = []
class Typer:
    async def activate(self, target): return True
    async def type_draft(self, target, draft, cancel, where="caret"):
        ops.append(("type", target.app_class, draft, where)); return TY.TypeResult(True, TY.Method.INSERT, draft, len(draft))
    rewrite_result = None
    async def rewrite_part(self, target, old, new, cancel):
        ops.append(("rewrite", old, new)); return Typer.rewrite_result or TY.TypeResult(True, TY.Method.REWRITE, new, len(new))
    async def aclose(self): pass

loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
ov = Overlay(); sm = st.CompanionStateMachine(ov); b = ov._bubble
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm._typer = Typer(); gem = Gem(); sm._gemini = gem
def reset(result, my_name=None, setting=""):
    CHECK["result"], CHECK["delay"], CHECK["screen"] = result, 0.0, None
    ops.clear(); moves.clear(); clipboard.clear(); checks.clear(); gem.calls.clear()
    sm._persisted.my_name = my_name; settings.my_name = setting
    sm._writing_target = WEB; sm._last_fill = None
def send(text, replies=(DRAFT,), wait=True):
    sm._persisted.agent_mode = "writing"; sm._router = Router(replies); sm._web_search = None
    ov.prompt_submitted.emit(text, None, AskOptions()); app.processEvents()
    task = sm._current_task
    if wait and task is not None:
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
    return task
def run_for(seconds): loop.run_until_complete(asyncio.sleep(seconds)); app.processEvents()
def finish(task):
    loop.run_until_complete(asyncio.gather(task, return_exceptions=True)); app.processEvents()
    run_for(0.05)

# ============ 1. go: several boxes, in order, the name from MY_NAME
reset(F.CheckResult(F.GO, steps=EMAIL), setting="Shahmeer Khan")
send(REQ)
check("the check gets the draft, the request and the remembered window", checks == [(DRAFT, REQ, WEB)])
check("each piece typed after its own focus move, in order",
      moves == ["To recipients", "Subject", "Message Body"] and [o[2] for o in ops] == ["sam@x.com", "Running late", "Hey Sam,\n\nI'll be there by 5.\n\nThanks,\nShahmeer Khan"], (moves, ops))
check("MY_NAME filled in, no question asked", not any("name" in c[0] for c in gem.calls))
check("bubble shows what was typed", b._label.text() == "Recipient address: sam@x.com\nSubject: Running late\n\nHey Sam,\n\nI'll be there by 5.\n\nThanks,\nShahmeer Khan", b._label.text())
check("bubble line says where it went", b._explain.text() == "Typed into To recipients, Subject and Message Body. Nothing was sent: check it and press Send yourself.", b._explain.text())
check("nothing copied", clipboard == [])
SIGNED = "Hey Sam,\n\nI'll be there by 5.\n\nThanks,\nShahmeer Khan"
check("every piece is remembered for follow-ups, with its box (and nothing for plain replacing)",
      sm._last_fill[0] == WEB.window_id
      and [(e.label, e.text) for e in sm._last_fill[1]] == [("To recipients", "sam@x.com"), ("Subject", "Running late"), ("Message Body", SIGNED)], sm._last_fill)
check("...and the chat memory holds every piece and what it is", sm._memory.recent[-1].assistant_text == b._label.text())
check("the Esc grab was held and released", grabs and grabs[-1].released)

# follow-up "make it shorter": through the check again, which gets what was typed where; only Clicky's text is rewritten
BODY_NOW = field("0:3", "Message Body", True, y=180, text=SIGNED + "\n\n-- \nSam's signature\n> quoted reply")
SHORT = "Hey Sam,\n\nThere by 5.\n\nThanks,\nShahmeer Khan"
moves.clear(); ops.clear(); checks.clear()
CHECK["result"] = F.CheckResult(F.GO, steps=[step(BODY_NOW, SHORT, "message", main=True, do="rewrite")])
send("make it shorter", ["[REVISION] Hey Sam, there by 5."])
check("follow-up after a checked draft: goes through the check (marker stripped), nothing replaced blindly",
      checks == [("Hey Sam, there by 5.", "make it shorter", WEB)], checks)
check("...the check gets what Clicky typed last time and into which boxes",
      [(e.label, e.text) for e in earliers[-1]] == [("To recipients", "sam@x.com"), ("Subject", "Running late"), ("Message Body", SIGNED)])
check("...only Clicky's own text is swapped (no quote needed), after a focus move to that box",
      moves == ["Message Body"] and ops == [("rewrite", SIGNED, SHORT)], (moves, ops))
check("...the bubble says only Clicky's earlier text was replaced",
      b._explain.text() == "Typed into Message Body. In Message Body, only Zov's earlier text was replaced; the rest was left alone. Nothing was sent: check it and press Send yourself.", b._explain.text())
check("...the new version is what's remembered there; the other boxes stay remembered",
      [(e.label, e.text) for e in sm._last_fill[1]] == [("To recipients", "sam@x.com"), ("Subject", "Running late"), ("Message Body", SHORT)], sm._last_fill)

# "also write the subject": the empty subject box gets filled; the rest is left alone
reset(F.CheckResult(F.GO, steps=[EMAIL[0], EMAIL[2]]), setting="Shahmeer Khan")
send(REQ)
SUBJ_EMPTY = field("0:2", "Subject", y=140)
CHECK["result"] = F.CheckResult(F.GO, steps=[step(SUBJ_EMPTY, "Running late", "subject")])
# the window still shows the message Clicky typed, next to the empty subject box
CHECK["screen"] = [SUBJ_EMPTY, field("0:3", "Message Body", True, y=180, text=next(e.text for e in sm._last_fill[1] if e.label == "Message Body"))]
ops.clear(); moves.clear()
send("also write the subject", ["Subject: Running late"])
CHECK["screen"] = None
check("'also write the subject': checked with the earlier pieces, typed into the empty Subject only",
      [e.label for e in earliers[-1]] == ["To recipients", "Message Body"] and moves == ["Subject"]
      and ops == [("type", "Google-chrome", "Running late", "caret")], (moves, ops))
check("...nothing went into the message box", not any("Subject:" in o[2] for o in ops if len(o) > 2))
check("...the subject joins what's remembered", [e.label for e in sm._last_fill[1]] == ["To recipients", "Message Body", "Subject"])

# Clicky's text was edited since: it can't tell which part is its own → nothing typed, the new version shown and copied
EDITED = field("0:3", "Message Body", True, y=180, text="Hey Sam,\n\nI'll be there by 6 actually.\n\nThanks,\nShahmeer Khan")
CHECK["result"] = F.CheckResult(F.GO, steps=[step(EDITED, SHORT, "message", main=True, do="rewrite")])
ops.clear(); clipboard.clear()
send("make it shorter", ["[REVISION] Hey Sam, there by 5."])
check("edited since: nothing typed, the new version in the bubble and copied, the bubble says why",
      ops == [] and clipboard == [SHORT] and b._label.text().endswith(SHORT)
      and "can't tell which part of Message Body is the text it typed last time" in b._explain.text(), (ops, b._explain.text()))
check("...what Clicky typed before is still remembered", any(e.label == "Message Body" for e in sm._last_fill[1]))
# a rewrite of a box Clicky never typed into: still needs the user's own words (it's a stop)
CHECK["result"] = F.CheckResult(F.GO, steps=[step(field("0:9", "Notes", True, y=500, text="old notes"), "new", "notes", do="rewrite")])
ops.clear()
send("make it shorter", ["[REVISION] new"])
check("rewrite of a box Clicky didn't type into → nothing typed", ops == [] and "can't tell which part of Notes" in b._explain.text(), b._explain.text())
# the rewrite itself fails in the box → stopped, the rest shown and copied
BODY_NOW2 = field("0:3", "Message Body", True, y=180, text=SIGNED)
reset(F.CheckResult(F.GO, steps=[EMAIL[2]]), setting="Shahmeer Khan"); send(REQ)
Typer.rewrite_result = TY.TypeResult(False, why_not="couldn't select the earlier text, so it was left alone")
CHECK["result"] = F.CheckResult(F.GO, steps=[step(BODY_NOW2, SHORT, "message", main=True, do="rewrite")])
ops.clear(); clipboard.clear()
send("make it shorter", ["[REVISION] x"])
check("rewrite refused in the box → nothing more typed, new version copied, the reason shown",
      clipboard == [SHORT] and "couldn't select the earlier text" in b._explain.text(), b._explain.text())
Typer.rewrite_result = None
# a follow-up in another window gets nothing from before
reset(F.CheckResult(F.GO, steps=[step(field("0:5", "Notes", True), DRAFT, "message", main=True)]))
sm._writing_target = OTHER; send("write it in my notes")
check("another window: checked with nothing from before", earliers[-1] == [])

# ============ 2. the name: screen, saved, then ask
reset(F.CheckResult(F.GO, steps=EMAIL, name_on_screen="Screen Name"), my_name="Saved Name")
send(REQ)
check("no MY_NAME: the name read from the screen wins over the saved one", ops[-1][2].endswith("Thanks,\nScreen Name"))
reset(F.CheckResult(F.GO, steps=EMAIL), my_name="Saved Name")
send(REQ)
check("...then the saved name", ops[-1][2].endswith("Thanks,\nSaved Name"))
reset(F.CheckResult(F.GO, steps=EMAIL))
task = send(REQ, wait=False); run_for(0.2)
check("no name anywhere: asks once in the bubble, nothing typed yet", b._explain.text() == N.ASK_TEXT and ops == [], b._explain.text())
check("...the bubble shows the text meanwhile (no placeholder)", "{MY_NAME}" not in b._label.text() and "Thanks," in b._label.text())
sm.trigger_open_input(); app.processEvents()
check("opening the input bar to reply doesn't cancel the waiting draft", not task.done())
ov.prompt_submitted.emit("sign it as Shahmeer Khan", None, AskOptions()); app.processEvents()
finish(task)
check("reply read by meaning, then typed with that name", ops[-1][2].endswith("Thanks,\nShahmeer Khan") and gem.calls and "the user's reply" in gem.calls[0][1], ops[-1:])
check("the name is saved in state.json as my_name", load_state().my_name == "Shahmeer Khan")

reset(F.CheckResult(F.GO, steps=EMAIL))
gem.name_reply = '{"kind": "question"}'
task = send(REQ, wait=False); run_for(0.2)
ov.prompt_submitted.emit("what's the weather in Lahore", None, AskOptions()); app.processEvents()
finish(task); run_for(0.1)
if sm._current_task is not None: finish(sm._current_task)
check("a new question instead of a name: typed without a name...", ops and ops[-1][2].endswith("Thanks,") and len(ops) == 3, ops[-1:])
check("...then the question runs as a normal one", sm._router.calls[-1] == "what's the weather in Lahore", sm._router.calls)
gem.name_reply = '{"kind": "name", "name": "Shahmeer Khan"}'

reset(F.CheckResult(F.GO, steps=EMAIL))
st.WAIT_S = 0.3
task = send(REQ, wait=False); finish(task)
check("no reply within the wait: typed without a name, the bubble says so",
      ops and ops[-1][2].endswith("Thanks,") and "No name came back" in b._explain.text(), b._explain.text())

# a spoken name reply (Fn+F5): the reply goes to the waiting draft
st.WAIT_S = 5
reset(F.CheckResult(F.GO, steps=EMAIL))
task = send(REQ, wait=False); run_for(0.2)
class Heard:
    def __init__(self, text): self.text = text
    async def finish(self): return self.text
    async def cancel(self): pass
loop.run_until_complete(sm._finish_voice(Heard("Shahmeer Khan"), None, None))
finish(task)
check("spoken name reply: taken by the waiting draft, typed with the name", ops and ops[-1][2].endswith("Thanks,\nShahmeer Khan"))

# ============ 3. stop, the safety rules, failure, Esc during the check
reset(F.CheckResult(F.STOP, steps=EMAIL, why="the subject already says something else"), setting="Shahmeer Khan")
send(REQ)
check("stop: nothing typed; the bubble gives the reason and the text; copied",
      ops == [] and b._label.text().startswith("Didn't type anything: the subject already says something else.\n\n")
      and clipboard == [b._label.text().split("\n\n", 1)[1]] and "Thanks,\nShahmeer Khan" in clipboard[0], (b._label.text(), clipboard))
reset(F.CheckResult(F.GO, steps=[step(TO, "sammy@x.com", "recipient address"), step(BODY, "Hi", "message", True)]))
send(REQ)
check("rule: a made-up address → nothing typed, the bubble says why", ops == [] and "sammy@x.com" in b._label.text() and "isn't in your words" in b._explain.text())
reset(F.CheckResult(F.GO, steps=[step(field("0:2", "Subject", text="Re: lunch"), "Lunch moved", "subject", do="replace", quote="move the lunch")]))
send("tell them lunch moved")
check("rule: replacing text without being asked → nothing typed", ops == [] and "doesn't clearly ask" in b._explain.text(), b._explain.text())
reset(F.CheckResult(F.GO, steps=[step(field("0:2", "Subject", text="Re: lunch"), "Lunch moved", "subject", main=True, do="replace", quote="change the subject")]))
send("change the subject to lunch moved")
check("...asked for in the request's own words → replaced", ops == [("type", "Google-chrome", "Lunch moved", "replace")], ops)
reset(F.CheckResult(F.FAILED, why="couldn't take a screenshot"))
send(REQ)
check("check fails: nothing typed, the approved wording above the draft, draft copied",
      ops == [] and b._label.text() == F.FAILED_TEXT + "\n\n" + DRAFT and clipboard == [DRAFT] and "couldn't take a screenshot" in b._explain.text())
reset(F.CheckResult(F.GO, steps=EMAIL), setting="X"); CHECK["delay"] = 2.0
task = send(REQ, wait=False); run_for(0.2)
check("while checking, the bubble says so", b._explain.text() == "checking where to type…")
sm.escape_pressed(); finish(task)
check("Esc during the check: stops it, nothing typed, the draft stays and is copied",
      ops == [] and b.isVisible() and b._label.text() == DRAFT and clipboard == [DRAFT] and b._explain.text().startswith("Stopped before typing."), b._explain.text())
reset(F.CheckResult(F.GO, steps=EMAIL), setting="X"); CHECK["delay"] = 2.0
task = send(REQ, wait=False); run_for(0.2)
b.stop_requested.emit(); app.processEvents(); finish(task)
check("closing the bubble during the check: cancelled, nothing typed", task.cancelled() and ops == [])
reset(F.CheckResult(F.GO, steps=EMAIL), setting="X")
sm._writing_target = T.WritingTarget(11, 999, "Xfce4-terminal", "bash", 0, 0, 800, 600)
send("say hi")
check("a terminal: no check, nothing typed, the draft shown and copied",
      checks == [] and ops == [] and clipboard == [DRAFT] and b._label.text() == DRAFT and "only in a web browser" in b._explain.text(), (ops, b._explain.text()))

# ============ 4. unsure: the click wait
FOCUS = {"target": None, "box": None}
st.active_window_target = lambda: FOCUS["target"]
async def fake_focused(pid): return FOCUS["box"]
st.focused_field = fake_focused
FL.focused_field = fake_focused
def click(target, box): FOCUS["target"], FOCUS["box"] = target, box; run_for(0.6)
ONE = [step(None, DRAFT, "message", main=True)]
reset(F.CheckResult(F.UNSURE, steps=ONE)); st.WAIT_S = 5
task = send(REQ, wait=False); run_for(0.2)
check("unsure: nothing typed, the bubble asks to click the box and reply 'done'",
      ops == [] and 'Click the box, then reply "done" in the input box.' in b._explain.text() and b._label.text() == DRAFT, b._explain.text())
NOTES = field("", "Notes", True, y=50)
click(OTHER, NOTES)
check("...clicking a box types nothing yet", ops == [])
FOCUS.update(target=T.WritingTarget(34, 996, "Slack", "chat", 0, 0, 800, 600), box=field("", "Message", True, y=50))
check("...a box in an app that isn't a browser is never taken (or read)", loop.run_until_complete(sm._poll_focus()) == FL.ELSEWHERE)
FOCUS.update(target=OTHER, box=NOTES)
FOCUS["target"] = None  # the user is in Clicky's input bar now
sm.trigger_open_input(); app.processEvents()
ov.prompt_submitted.emit("done", None, AskOptions()); app.processEvents(); finish(task)
check("'done': typed into the box clicked (another window counts), at the caret",
      ops == [("type", "Firefox", DRAFT, "caret")] and b._explain.text() == "Typed into Notes.", (ops, b._explain.text()))
check("...remembered for follow-ups (that window and box)", sm._last_fill[0] == OTHER.window_id
      and [(e.label, e.text) for e in sm._last_fill[1]] == [("Notes", DRAFT)], sm._last_fill)

reset(F.CheckResult(F.UNSURE, steps=ONE)); FOCUS.update(target=None, box=None)
task = send(REQ, wait=False); run_for(0.2); click(OTHER, NOTES)
r2 = Router(["an answer"]); sm._router = r2
ov.prompt_submitted.emit("what time is it", None, AskOptions()); app.processEvents(); finish(task)
if sm._current_task is not None: finish(sm._current_task)
check("anything else ends the wait: nothing typed, the message runs as a new question", ops == [] and task.cancelled() and "what time is it" in r2.calls)
check("...the draft stays in memory for revisions", any(t.assistant_text == DRAFT for t in sm._memory.recent))

reset(F.CheckResult(F.UNSURE, steps=ONE)); FOCUS.update(target=None, box=None)
task = send(REQ, wait=False); run_for(0.2); click(OTHER, NOTES)
sm.escape_pressed(); app.processEvents(); finish(task); run_for(0.35)  # the bubble rolls up (260 ms)
check("Esc ends the wait: nothing typed, bubble closed", ops == [] and task.cancelled() and not b.isVisible())

reset(F.CheckResult(F.UNSURE, steps=ONE)); FOCUS.update(target=None, box=None)
task = send(REQ, wait=False); run_for(0.2); click(OTHER, NOTES)
b.stop_requested.emit(); app.processEvents(); finish(task)
check("× ends the wait: nothing typed", ops == [] and task.cancelled())

reset(F.CheckResult(F.UNSURE, steps=ONE)); FOCUS.update(target=None, box=None); st.WAIT_S = 0.5
task = send(REQ, wait=False); finish(task)
check("no click within the wait: stops waiting, nothing typed, text copied, bubble says so",
      ops == [] and clipboard == [DRAFT] and "Stopped waiting after 0 seconds" in b._explain.text(), b._explain.text())
st.WAIT_S = 5

reset(F.CheckResult(F.UNSURE, steps=ONE)); FOCUS.update(target=None, box=None)
task = send(REQ, wait=False); run_for(0.2); click(OTHER, NOTES)
FOCUS["target"] = None
loop.run_until_complete(sm._finish_voice(Heard("Done."), None, None)); finish(task)
check("'done' by Fn+F5 works too", ops == [("type", "Firefox", DRAFT, "caret")], ops)

# several pieces: each box clicked gets the piece that fits it
reset(F.CheckResult(F.UNSURE, steps=[step(None, "sam@x.com", "recipient address"), step(None, "Hi Sam", "message", main=True)]))
FOCUS.update(target=WEB, box=TO)
task = send(REQ, wait=False); run_for(0.3)
gem.match_reply = '{"piece": 2}'; click(WEB, BODY)
check("several pieces: clicking the body types the message there (no 'done')", ops == [("type", "Google-chrome", "Hi Sam", "caret")], ops)
check("...the match call went to the fast model with the box", any("Message Body" in c[1] for c in gem.calls))
gem.match_reply = '{"piece": 1}'; click(WEB, TO); finish(task)
check("...then To gets the address; the wait ends by itself", [o[2] for o in ops] == ["Hi Sam", "sam@x.com"] and task.done()
      and b._explain.text() == "Typed into Message Body and To recipients.", b._explain.text())
gem.match_reply = '{"piece": 1}'

print(f"\n{sum(PASS)}/{len(PASS)} passed")
shutil.rmtree(TMPROOT, ignore_errors=True)
sys.exit(0 if all(PASS) else 1)
