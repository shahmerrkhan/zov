"""Background tries: what counts as a failed try, what ends a task at once, and when a task is
marked "already delivered". Fakes only (harness_bg.py)."""
from harness_bg import *

# ---- the model's own "stop" is a failed try that is tried again
setup(script=[STOP_REPLY, None]); 
ask(BG_REQ); ok = until(lambda: sm._typer.calls != [])
check('the check says "stop": nothing typed on that try, and the task is tried again and lands',
      ok and sm._typer.calls == [f"BG typed {MARK}"] and logged("delivery try 1: retry (model_stop)") and logged("delivery try 2: typed"),
      logged("delivery try"))
check('the "stop" reason is logged as a length only', any("the model said stop (its reason:" in x and "characters)" in x for x in LOG) and MARK not in "".join(LOG))
check("the bubble wasn't given a 'not typed' message for the failed try", not logged("bubble: showed not_typed"), logged("bubble:"))

# ---- a safety-rule refusal ends the task at once
full_line = [field("0:1", "title", multi=False, focused=True, y=60, text="already here")]
setup(boxes=full_line); ask(BG_REQ); ok = until(lambda: clip != [])
spin(0.4)
check("a safety rule refuses (the box already has text): the task ends at once, not retried",
      ok and sm._typer.calls == [] and len(logged("delivery try")) == 1 and logged("delivery try 1: give up (refused_box_not_empty)"),
      logged("delivery try"))
check("the user is told why, and the draft stays in the bubble and on the clipboard",
      clip == [f"BG draft {MARK}"] and "Not typed" in sm._explanation and sm.background_count() == 0, (clip, sm._explanation))

# ---- "already delivered" is set only right before the first character
setup(script=[STOP_REPLY, STOP_REPLY, None]); sm._tasks._gaps_s = (0.05, 0.8); ask(BG_REQ)
until(lambda: logged("delivery try 2: retry"))
task = sm._tasks._tasks[0]
check("failed tries leave the task unmarked", task.typing_started is False and task.tries == 2, (task.typing_started, task.tries))
ok = until(lambda: sm._typer.calls != [])
check("it is marked right before the first character is typed, and typed once", ok and sm._typer.marked == [True] and task.typing_started is True, sm._typer.marked)
spin(0.3)
check("after that it is never delivered again", sm._typer.calls == [f"BG typed {MARK}"] and len(logged("delivery try")) == 3, logged("delivery try"))

# ---- Esc during the check of a try ends the task
setup(script=[(0.5, None)]); ask(BG_REQ)
until(lambda: sm._check_task is not None and sm._delivering is not None)
sm.escape_pressed(); spin(0.5)
check("Esc during a try: nothing typed, the task ends and is never tried again",
      sm._typer.calls == [] and logged("delivery try 1: final (esc)") and len(logged("delivery try")) == 1 and sm.background_count() == 0)

# ====================== the schedule, with a fake clock (the manager alone)
import asyncio
class Clock:
    """Fake time: sleeping only moves the clock."""
    def __init__(self): self.now, self.sleeps = 1000.0, []
    def __call__(self): return self.now
    async def sleep(self, s): self.sleeps.append(s); self.now += s; await asyncio.sleep(0)
WIN = NS(window_id=7, app_name="notes")
def world(outcomes, idle=10.0, ready=True, write_fails=0):
    c = Clock(); w = NS(clock=c, delivered=[], announced=[], untyped=[], idle=idle, ready=ready, outcomes=list(outcomes), writes=0)
    async def write(task):
        w.writes += 1
        if w.writes <= write_fails: raise RuntimeError("Gemini didn't finish the draft")
        return f"draft {MARK}"
    async def deliver(task):
        out = w.outcomes.pop(0) if len(w.outcomes) > 1 else w.outcomes[0]
        w.delivered.append(out.outcome); return out
    async def show(task, why): w.untyped.append((task.end_code, why, task.draft))
    w.m = T.BackgroundTasks(write, deliver, lambda: w.ready, lambda t: w.announced.append(t.id), show,
                            idle_seconds=lambda: w.idle, clock=c, sleep=c.sleep, wall=c, show_wait_s=1.0)
    return w
async def drive(w):
    t = w.m.start("r", WIN); await asyncio.gather(t.job, return_exceptions=True); return t
def gaps(w): return [s for s in w.clock.sleeps if s != T.BUSY_POLL_S]

w = world([T.Delivery(T.RETRY, "the box for it couldn't be found", "check_unsure")]); t = loop.run_until_complete(drive(w))
check("a place that never appears: exactly 10 tries", w.delivered == [T.RETRY] * 10 and t.tries == 10, (len(w.delivered), t.tries))
check("the gaps between them are 5, 10, 15, 20, 30, 40, 50, 60 and 70 s (5 minutes)",
      gaps(w) == [5, 10, 15, 20, 30, 40, 50, 60, 70] and sum(gaps(w)) == 300, gaps(w))
check("after the 10th failed try the draft is kept with the last reason", t.state == T.FAILED and w.untyped == [(T.TRIES_USED, "the box for it couldn't be found", f"draft {MARK}")], w.untyped)

w = world([T.Delivery(T.NO_ANSWER, "Gemini didn't answer in time", "no_plan")] * 3 + [T.Delivery(T.RETRY, "x", "model_stop"), T.Delivery(T.TYPED)])
t = loop.run_until_complete(drive(w))
check("Gemini giving no plan isn't counted as a try: it is asked again after a short pause",
      t.state == T.DONE and t.tries == 1 and t.attempts == 5 and gaps(w) == [5, 5, 5, 5], (t.tries, t.attempts, gaps(w)))
check("the log says such a try wasn't counted", any("no answer (no_plan), not counted as a try" in x for x in LOG))

w = world([T.Delivery(T.NO_ANSWER, "Gemini didn't answer in time", "no_plan")]); t = loop.run_until_complete(drive(w))
check("Gemini never answers: it ends at the 10-minute cap with the failure message, no try used up",
      t.state == T.FAILED and t.tries == 0 and w.untyped[0][0] == T.CAP_REACHED and 595 <= sum(gaps(w)) <= 600, (t.tries, sum(gaps(w)), w.untyped))
w = world([T.Delivery(T.TYPED)], idle=0.0); t = loop.run_until_complete(drive(w))
check("the user never pauses: waiting isn't a try; at the cap the draft is kept, and nothing was typed",
      w.delivered == [] and t.tries == 0 and w.untyped[0][0] == T.CAP_REACHED and "busy" in w.untyped[0][1]
      and 599 <= w.clock.now - 1000.0 <= 601, (w.clock.now - 1000.0, w.untyped))
w = world([T.Delivery(T.RETRY, "the window is closed", "window_gone")] * 3 + [T.Delivery(T.TYPED)]); w.idle = 10.0
async def slow_user():
    t = w.m.start("r", WIN)
    while len(w.delivered) < 3: await asyncio.sleep(0)
    w.idle = 0.0
    for _ in range(400): await asyncio.sleep(0)   # 400 polls of 0.01 s: the user is busy
    w.idle = 10.0; await asyncio.gather(t.job, return_exceptions=True); return t
t = loop.run_until_complete(slow_user())
check("waiting for the user's pause between tries doesn't use a try up", t.state == T.DONE and t.tries == 3 and w.delivered[-1] == T.TYPED, (t.tries, w.delivered))
w = world([T.Delivery(T.GIVE_UP, "the box already has text", "refused_box_not_empty")]); t = loop.run_until_complete(drive(w))
check("a refused plan ends the task at once: one try, no pause, its own reason", w.delivered == [T.GIVE_UP] and gaps(w) == [] and w.untyped[0][:2] == ("refused_box_not_empty", "the box already has text"))
check("the tray line says which try a task is on", w.m.progress(NS(state=T.WRITING, tries=0)) == "writing the draft"
      and w.m.progress(NS(state=T.WAITING, tries=2)) == "try 3 of 10" and w.m.progress(NS(state=T.DELIVERING, tries=9)) == "try 10 of 10")

# ---- Gemini can't write the draft
w = world([T.Delivery(T.TYPED)], write_fails=99); t = loop.run_until_complete(drive(w))
check("the draft can't be written: written again 5 times, 5, 10, 20, 30 and 60 s apart",
      w.writes == 6 and gaps(w) == [5, 10, 20, 30, 60] and T.DRAFT_GAPS_S == (5.0, 10.0, 20.0, 30.0, 60.0), (w.writes, gaps(w)))
check("when all of them fail the user is told the draft couldn't be written; no typing try was used",
      t.state == T.FAILED and w.delivered == [] and t.tries == 0 and w.untyped == [("no_draft", "Gemini didn't finish the draft", "")], w.untyped)
w = world([T.Delivery(T.TYPED)], write_fails=2); t = loop.run_until_complete(drive(w))
check("the third writing try works: the draft is typed, and the 10 typing tries are untouched",
      w.writes == 3 and gaps(w) == [5, 10] and t.state == T.DONE and t.tries == 0 and w.delivered == [T.TYPED], (w.writes, gaps(w)))

# ====================== through Clicky: the failure bubble and the tray lines
setup(errors=1); ask(BG_REQ); ok = until(lambda: sm._typer.calls != [])
check("through Clicky: Gemini fails once to write the draft, the second try is typed, once",
      ok and sm._typer.calls == [f"BG typed {MARK}"] and len(sm._router.calls) == 2 and len(logged("writing the draft again")) == 1, sm._router.calls)
setup(errors=99); ask(BG_REQ); ok = until(lambda: logged("bubble: showed background_no_draft"), 4.0)
check("through Clicky: every writing try fails: the bubble says the draft couldn't be written, nothing is typed",
      ok and len(sm._router.calls) == 1 + len(T.DRAFT_GAPS_S) == 6 and sm._typer.calls == [] and clip == []
      and "The draft couldn't be written: Gemini is busy right now" in bubble_text(), (len(sm._router.calls), bubble_text()))
check("the retry log lines have no request text", MARK not in "".join(LOG))

said = []
sm._say = lambda text: said.append(text)
setup(script=[STOP_REPLY]); sm._tasks._gaps_s = (0.01,); sm._tasks._cap_s = 9.0  # ten tries with a screenshot each, on a busy computer
sm._persisted.speak_on = True; ask(BG_REQ)
mid = until(lambda: any("try" in line for _, line in sm.background_lines()))
lines = sm.background_lines()
ok = until(lambda: clip != [], 12.0)
sm._persisted.speak_on = False
check("the tray gets one line per task with the try it is on", mid and len(lines) == 1 and lines[0][1].startswith("Draft for firefox: try ") and lines[0][1].endswith(" of 10"), lines)
check("after the 10th failed try the bubble says plainly that it couldn't get the draft in, with the last reason",
      ok and sm._explanation.startswith("Zov tried but couldn't get your draft into firefox. Last reason: this page has no place for it")
      and len(logged("delivery try")) == 10, (sm._explanation, len(logged("delivery try"))))
check("the draft stays in the bubble and is copied; nothing was typed", clip == [f"BG draft {MARK}"] and sm._typer.calls == [])
check("nothing is spoken for the failed tries (only the 'ready' line was said)", said == [st.BACKGROUND_READY_LINE], said)
check("the log has the bubble's code, never its text", logged("bubble: showed background_failed_tries_used") and MARK not in "".join(LOG))

from google.genai import errors
DOWN = [True]
setup(script=[lambda: errors.ServerError(503, {"error": {"message": "busy"}}) if DOWN[0] else None]); ask(BG_REQ)
until(lambda: logged("not counted as a try"), 6.0); DOWN[0] = False
ok = until(lambda: sm._typer.calls != [], 8.0)
check("Gemini answers 503 for a whole check: not a try; the next check lands it",
      ok and logged("no answer (no_plan), not counted as a try") and logged("delivery try 1: typed"), logged("delivery try"))

setup(delay=0.4); ask(BG_REQ); spin(0.05)
tid = sm.background_lines()[0][0]; sm.cancel_background_task(tid); spin(0.6)
check("Cancel on one tray line stops that task: nothing typed", sm._typer.calls == [] and sm.background_count() == 0 and sm.background_lines() == [])
from clicky.ui.tray import TrayController
tray = TrayController(); got = []
tray.cancel_task_requested.connect(got.append)
tray.set_background_tasks([("abc", "Draft for opera: try 3 of 10"), ("def", "Draft for slack: writing the draft")])
check("the tray menu shows a line per task", tray.background_task_lines() == ["Draft for opera: try 3 of 10", "Draft for slack: writing the draft"])
tray._task_menus[0].actions()[0].trigger()
check("each line has its own Cancel", got == ["abc"])
tray.set_background_tasks([])
check("finished tasks leave the menu", tray.background_task_lines() == [])
finish()
