"""The reminder before a new request: an unfinished background task is pointed out first, with
Finish it / Wait / Drop it. Fakes only (harness_bg.py)."""
import time
from harness_bg import *
FG_REQ = f"note that lunch moved {MARK}"
FG_TYPED, BG_TYPED = f"FG typed {MARK}", f"BG typed {MARK}"
def pending(idle=0.0, **k):
    """A background task whose draft is ready and waits for the user's pause."""
    setup(idle=idle, **k); ask(BG_REQ); until(lambda: logged("draft ready")); spin(0.05)
    return sm._tasks._tasks[0]

# ---- the reminder itself
task = pending()
ask(FG_REQ)
check("a new request while a task is unfinished: Clicky says so first", sm._reminder is not None and ov._bubble.text() == "You still have an unfinished task: the draft for mousepad.", ov._bubble.text())
check("with three buttons: Finish it, Wait, Drop it", ov.bubble_replies() == ["Finish it", "Wait", "Drop it"] and st.REMINDER_BUTTONS == ("Finish it", "Wait", "Drop it"))
check("the new request is held, not run: Gemini wasn't asked for it and nothing was typed", len(sm._router.calls) == 1 and sm._typer.calls == [] and sm._reminder.held[0] == FG_REQ)
check("the log has a code and lengths only", logged("bubble: showed reminder") and logged("reminder: shown for task") and MARK not in "".join(LOG))
IDLE[0] = 10.0; spin(0.5)
check("while the reminder is open no background try starts, even when I pause", sm._typer.calls == [] and not logged("delivery try"))
check("the reminder is not treated as a free bubble (nothing overwrites it)", not sm._foreground_free())

# ---- Wait
ask("Wait")
check("Wait: the reminder closes and its buttons go", sm._reminder is None and ov.bubble_replies() == [])
ok = until(lambda: FG_TYPED in sm._typer.calls)
check("Wait: my new request runs now", ok and len(sm._router.calls) == 2)
ok = until(lambda: BG_TYPED in sm._typer.calls)
check("Wait: the task stays pending and lands later, once", ok and sm._typer.calls == [FG_TYPED, BG_TYPED], sm._typer.calls)

# ---- shown once per task
task = pending(); ask(FG_REQ); ask("Wait"); until(lambda: FG_TYPED in sm._typer.calls); spin(0.1)
ask(f"note another thing {MARK}")
check("the reminder is shown once per task: a later new request just runs", sm._reminder is None and not ov.bubble_replies() and len(logged("reminder: shown")) == 1)
until(lambda: sm._typer.calls.count(FG_TYPED) == 2); sm.cancel_background(); spin(0.1)

# ---- Drop it
task = pending(); ask(FG_REQ); ov._bubble.reply_clicked.emit("Drop it"); app.processEvents()
ok = until(lambda: FG_TYPED in sm._typer.calls)
IDLE[0] = 10.0; spin(0.4)
check("Drop it (the button): the task is cancelled and never typed", task.state == T.CANCELLED and BG_TYPED not in sm._typer.calls and sm.background_count() == 0)
check("Drop it: my new request runs", ok and sm._typer.calls == [FG_TYPED])

# ---- Finish it
task = pending(); ask(FG_REQ); ask("Finish it")
check("Finish it: the bubble asks me to leave the keyboard alone; my request is still held", "Finishing it first" in sm._explanation and len(sm._router.calls) == 1 and sm._reminder is not None)
spin(0.3)
check("Finish it still needs my idle gap: nothing is typed while I am busy", sm._typer.calls == [])
IDLE[0] = 10.0
ok = until(lambda: sm._typer.calls[:1] == [BG_TYPED])
check("Finish it: once I pause, the task is delivered first", ok, sm._typer.calls)
ok = until(lambda: sm._typer.calls == [BG_TYPED, FG_TYPED])
check("then my new request runs: it was never lost", ok and len(sm._router.calls) == 2 and sm._reminder is None, sm._typer.calls)

task = pending(script=[STOP_REPLY, None]); sm._tasks._gaps_s = (5.0,); IDLE[0] = 10.0
until(lambda: logged("delivery try 1: retry")); t0 = time.monotonic()
ask(FG_REQ); ask("Finish it")
ok = until(lambda: BG_TYPED in sm._typer.calls)
check("Finish it tries right away: the task doesn't sit out its gap between tries", ok and time.monotonic() - t0 < 3.0, time.monotonic() - t0)
until(lambda: FG_TYPED in sm._typer.calls)

st.FINISH_WAIT_S = 0.4
task = pending(); ask(FG_REQ); ask("Finish it")
ok = until(lambda: FG_TYPED in sm._typer.calls, 4.0)
check("Finish it, but I never pause: after a while my new request runs anyway and the task stays pending",
      ok and BG_TYPED not in sm._typer.calls and sm.background_count() == 1, sm._typer.calls)
sm.cancel_background(); spin(0.1); st.FINISH_WAIT_S = 30.0

task = pending(); ask(FG_REQ); ask("Finish it"); ask(f"note a newer thing {MARK}"); IDLE[0] = 10.0
ok = until(lambda: len(sm._typer.calls) == 2)
check("another request sent while it finishes replaces the held one (the newest request runs)",
      ok and sm._router.calls[-1] == f"note a newer thing {MARK}" and len(sm._router.calls) == 2, sm._router.calls)

# ---- other answers
task = pending(); ask(FG_REQ); ask("hmm what")
check("an answer that is none of the three keeps the reminder open and says to pick one", sm._reminder is not None and "Pick one first" in sm._explanation and len(sm._router.calls) == 1)
ov.overlay_dismissed.emit(); app.processEvents()
ok = until(lambda: FG_TYPED in sm._typer.calls)
check("closing the reminder (Esc or ×) counts as Wait: my request still runs, the task stays pending", ok and sm._reminder is None and sm.background_count() == 1,
      (ok, sm._reminder, sm.background_count(), sm._typer.calls, logged("background:")[-3:]))
sm.cancel_background(); spin(0.1)

# ---- the clocks stand still
class Wall:
    t = 5000.0
    def __call__(self): return self.t
setup(idle=0.0); wall = Wall(); real_wall = sm._tasks._wall; sm._tasks._wall = wall; sm._tasks._cap_s = 600.0
ask(BG_REQ); until(lambda: logged("draft ready")); task = sm._tasks._tasks[0]
wall.t += 500; ask(FG_REQ); left_at_open = sm._tasks._cap_left(task)
wall.t += 900; spin(0.1)
check("the 10-minute cap stands still while the reminder is open (15 minutes pass, the task is still alive)",
      task.state in T.ACTIVE_STATES and round(sm._tasks._cap_left(task)) == round(left_at_open) == 100 and clip == [], (task.state, sm._tasks._cap_left(task)))
ask("Wait"); spin(0.05)
check("afterwards the time the reminder was open isn't counted", round(sm._tasks._cap_left(task)) == 100, sm._tasks._cap_left(task))
wall.t += 101; ok = until(lambda: clip != [])
check("the cap runs again after the reminder", ok and logged("background_failed_cap_reached"))
sm._tasks._wall = real_wall

# ---- two tasks, and the label
setup(idle=0.0, delay=0.05); ask(BG_REQ); until(lambda: logged("draft ready"))
other = sm._tasks.start(__import__("gate_fakes").words(f"second very long {MARK}"), st.WritingTarget(88, 5151, "Thunderbird", "x", 0, 0, 10, 10), payload=st.ParsedPrompt(__import__("gate_fakes").words(f"second very long {MARK}")))
sm._tasks._tasks[0].label = "email to Taaha"
ask(FG_REQ)
check("the reminder names the task with Gemini's own label when there is one", ov._bubble.text() == "You still have an unfinished task: email to Taaha.", ov._bubble.text())
ask("Wait"); sm._router.fg_delay = 0.0; until(lambda: FG_TYPED in sm._typer.calls); spin(0.1)
ask(f"note a third thing {MARK}")
check("with two tasks pending, the next new request reminds of the other one (without a label: the app's name)",
      sm._reminder is not None and sm._reminder.task is other and ov._bubble.text() == "You still have an unfinished task: the draft for thunderbird.", ov._bubble.text())
ask("Drop it"); until(lambda: sm._typer.calls.count(FG_TYPED) == 2); sm.cancel_background(); spin(0.1)

# ---- the label field
import json
from clicky.writing import fields as FL
box = FL.Field("0:1", "entry", "editor", "", True, True, 10, 10, 500, 100, True, "", 0)
def reply(**extra):
    return json.dumps(dict(status="go", why="", name_on_screen=None, steps=[{"box": 1, "do": "type", "what": "message", "main": True, "text": "hello there"}], **extra))
r = FL.read_reply(reply(label="email to Taaha"), [box], [])
check("the check's reply may carry the label as its own field", r.label == "email to Taaha")
check("the label is never part of what is typed", [s.text for s in r.steps] == ["hello there"] and "Taaha" not in st.shown_text(r.steps))
for bad in ("one", "far too many words in this label", "x" * 50 + " y", "two\nlines here", 7, ["a", "b"], None, "tab\there now"):
    r = FL.read_reply(reply(label=bad), [box], [])
    check(f"a label that isn't 2 to 4 words on one line is dropped, the plan stands: {str(bad)[:24]!r}", r is not None and r.label == "" and r.status == FL.GO)
check("the prompt asks for the label as its own field and says it is never typed", '"label"' in FL.PLAN_SYSTEM_PROMPT and "never typed anywhere" in FL.PLAN_SYSTEM_PROMPT)
labelled = json.dumps(dict(status="go", why="", name_on_screen=None, label="note about lunch", steps=[{"box": 2, "do": "type", "what": "message", "main": True, "text": BG_TYPED}]))
setup(idle=0.0, script=[STOP_REPLY.replace('"steps"', '"label": "note about lunch", "steps"'), labelled]); sm._tasks._gaps_s = (5.0,)
ask(BG_REQ); until(lambda: logged("draft ready")); IDLE[0] = 10.0; until(lambda: logged("delivery try 1: retry")); IDLE[0] = 0.0
ask(FG_REQ)
check("through Clicky: the label from a background try's check names the task in the reminder", ov._bubble.text() == "You still have an unfinished task: note about lunch.", ov._bubble.text())
check("the label is never logged", "note about lunch" not in "".join(LOG))
ask("Finish it"); IDLE[0] = 10.0; until(lambda: BG_TYPED in sm._typer.calls); until(lambda: FG_TYPED in sm._typer.calls)
check("and it was never typed", not any("note about lunch" in c for c in sm._typer.calls), sm._typer.calls)

# ---- when no reminder is due
setup(); ask(FG_REQ); until(lambda: sm._typer.calls != [])
check("no task pending: a new request just runs, no reminder", sm._reminder is None and not logged("reminder:") and sm._typer.calls == [FG_TYPED])
from PyQt6.QtWidgets import QPushButton
ov.set_bubble_replies(["Done", "Not now"])
buttons = ov._bubble._replies.findChildren(QPushButton)
from PyQt6.QtCore import Qt
shown = [b.text() for b in buttons if b.text() in ("Done", "Not now")]
check("the bubble's reply buttons never take focus", sorted(shown) == ["Done", "Not now"] and all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in buttons), shown)
ov.set_bubble_replies([])
finish()
