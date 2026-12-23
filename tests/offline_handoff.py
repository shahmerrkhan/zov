"""The automatic handoff of a slow Write request to the background.
Part 1: the steps, the percent and the pausable clock alone (clicky/progress.py).
Part 2: through Clicky's state machine with fakes (harness_bg.py)."""
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"  # no .env needed (harness_bg is only imported in part 2)
from clicky import progress as P
PASS1 = []
def check1(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS1.append(bool(cond))

# ====================== Part 1
check1("there is a fixed step list for email, chat, form and comment, and a general one",
       set(P.PLANS) == {"email", "chat", "form", "comment", "general"} and all(p[0] == "draft" and p[-1] == "type" for p in P.PLANS.values()))
check1("the weights come from the logged timings (draft 2-7 s, check 2.5-8.5 s, open ~3 s, settle ~2.5 s, typing < 1 s)",
       2 <= P.WEIGHTS["draft"] <= 7 and 2.5 <= P.WEIGHTS["check"] <= 8.5 and P.WEIGHTS["open"] == 3.0 and P.WEIGHTS["settle"] == 2.5 and P.WEIGHTS["type"] <= 1.0)
p = P.Progress("chat")
seen = [p.percent()]
for step in ("draft", "check", "type"): p.finish(step); seen.append(p.percent())
check1("a chat message: 0% at the start, growing with each finished step, 100% when typed", seen == [0, 43, 90, 100], seen)
p = P.Progress("email"); p.finish("draft"); a = p.percent(); p.finish("check"); b = p.percent()
check1("an email after the draft and the first check is still under 60% (Compose is still to press)", a == 25 and b == 53, (a, b))
p.finish("press"); c = p.percent(); p.finish("check"); d = p.percent()
check1("after the press it is past 60%", c == 67 and d == 94, (c, d))
p = P.Progress("email"); p.finish("draft"); p.finish("check"); p.finish("type")
check1("an email that needed no press: the unused steps are dropped, 100% when typed", p.percent() == 100 and p.left == [])
p = P.Progress("general"); p.finish("draft"); p.finish("check"); before = p.percent(); p.expect("open")
check1("the check asks to open a page: the open, the settling and another check are added, so the percent drops",
       p.left == ["open", "settle", "check", "type"] and p.percent() < before and p.stage == "open", (p.left, before, p.percent()))
p = P.Progress("mystery kind")
check1("an unknown kind of task gets the general list", p.kind == "general" and p.left == ["draft", "check", "type"])

p = P.Progress("general"); p.finish("draft"); p.finish("check"); p.set_left(["open", "press", "type"])
check1("a steps_left hint replaces the steps still to come (each action followed by a check)",
       p.left == ["open", "settle", "check", "press", "check", "type"], p.left)
p.set_left(["press"])
check1("a hint without 'type' still ends with the typing", p.left == ["press", "check", "type"])
for bad in (["open", "send"], ["delete"], "open", [1, 2], ["open"] * 7, None, {"open": 1}, ["OPEN"], [["open"]]):
    q = P.Progress("general"); q.finish("draft"); q.set_left(bad)
    check1(f"a hint that isn't only the fixed names, at most 6, is ignored as a whole: {str(bad)[:40]}", q.left == ["check", "type"] and P.valid_hints(bad) is None)
check1("the only names a hint may hold are open, switch, press, click and type", P.HINT_STEPS == ("open", "switch", "press", "click", "type") and P.MAX_HINTS == 6)
check1("nothing in the progress module can act (it imports no acting, typing or Gemini code)",
       not any(w in open(P.__file__).read() for w in ("import asyncio", "from .acting", "from .writing", "from .llm", "subprocess", "xdotool")))

class Now:
    t = 100.0
    def __call__(self): return self.t
now = Now(); c = P.PausableClock(now)
now.t += 10; a = c.elapsed(); c.pause(); now.t += 50; b = c.elapsed(); c.resume(); now.t += 5; d = c.elapsed()
check1("the clock counts only the time it isn't paused", (a, b, d) == (10.0, 10.0, 15.0), (a, b, d))
c.pause(); c.pause(); now.t += 7; c.resume(); mid = (c.paused, c.elapsed()); now.t += 3; c.resume(); now.t += 1
check1("pauses nest: it runs again only when the last one ends", mid == (True, 15.0) and c.elapsed() == 16.0 and not c.paused, (mid, c.elapsed()))
c.resume()
check1("an extra resume does nothing", c.elapsed() == 16.0)

D = P.handoff_due
check1("the marks are 30 s, 60% and 90 s", (P.HANDOFF_AFTER_S, P.HANDOFF_PERCENT, P.HANDOFF_CAP_S) == (30.0, 60, 90.0))
check1("before 30 s nothing is handed off, whatever the percent", not D(29.9, 0, False) and not D(5, 10, False))
check1("at 30 s a request under 60% goes to the background", D(30.0, 59, False) and D(45, 0, False))
check1("at 30 s a request at 60% or more stays in the foreground", not D(30.0, 60, False) and not D(89.9, 95, False))
check1("at 90 s it goes to the background anyway", D(90.0, 95, False) and D(120, 60, False))
check1("typing that has started is never handed off, not even past 90 s", not D(31, 10, True) and not D(500, 99, True))

# ---- the hint inside the where-to-type reply
import json
from clicky.writing import fields as FL
box = FL.Field("0:1", "entry", "editor", "", True, True, 10, 10, 500, 100, True, "", 0)
def reply(**extra):
    return json.dumps(dict(status="go", why="", name_on_screen=None, steps=[{"box": 1, "do": "type", "what": "message", "main": True, "text": "hello"}], **extra))
r = FL.read_reply(reply(steps_left=["type"]), [box], [])
check1("the check's reply may carry a steps_left hint", r is not None and r.status == FL.GO and r.steps_left == ["type"])
r = FL.read_reply(reply(), [box], [])
check1("a reply without the hint works as before", r is not None and r.status == FL.GO and r.steps_left is None)
for bad in (["open", "send"], "type", ["type"] * 7, [{"open": "http://x"}], ["delete everything"]):
    r = FL.read_reply(reply(steps_left=bad), [box], [])
    check1(f"a bad hint is dropped and the plan itself still stands: {str(bad)[:36]}", r is not None and r.status == FL.GO and r.steps_left is None and len(r.steps) == 1)
r = FL.read_reply(reply(steps_left=["open", "press", "click", "type"]), [box], [])
check1("a hint can never cause an action: the plan stays a plain 'go' with nothing to open, press or click",
       r.status == FL.GO and r.open_option is None and r.press is None and r.click is None and r.steps_left == ["open", "press", "click", "type"])
r = FL.read_reply(json.dumps(dict(status="open", open="L1", steps_left=["open", "type"])), [box], [])
check1("without the acting switch an 'open' answer is still unreadable, hint or not", r is None)
check1("the prompt asks for the hint with the fixed names only, and says Clicky never acts on it",
       '"steps_left"' in FL.PLAN_SYSTEM_PROMPT and "never acts on it" in FL.PLAN_SYSTEM_PROMPT and all(f'"{n}"' in FL.PLAN_SYSTEM_PROMPT for n in P.HINT_STEPS))
r = FL.read_reply(reply(steps_left=["press", "type"]), [box], []); r.decided_by = "fast"
check1("the log line for a plan shows the hint (fixed names only)", "steps left: press type" in FL.plan_summary(r), FL.plan_summary(r))

if "--part1" in sys.argv:
    print(f"\n{sum(PASS1)}/{len(PASS1)} passed"); sys.exit(0 if all(PASS1) else 1)
sys.argv = [a for a in sys.argv if a != "--part1"]
from harness_bg import *
st.HIDE_FOR_LOOK_S = 0  # R5: these checks time the handoff on fixed marks; the hide still happens, without the compositor wait
PASS.extend(PASS1)

# ====================== Part 2: through Clicky (marks scaled down: 30 s -> 0.3 s, 90 s -> 0.9 s)
st.HANDOFF_POLL_S = 0.02
def marks(after=0.3, cap=0.9): P.HANDOFF_AFTER_S, P.HANDOFF_CAP_S = after, cap
marks()
FG_REQ = f"note that lunch moved {MARK}"
FG_TYPED = f"FG typed {MARK}"
def handoffs(): return logged("handoff: task")

# ---- A. still writing the draft at the mark
setup(fg_delay=0.7); ask(FG_REQ)
ok = until(lambda: handoffs() != [])
check("A. the draft is still being written at the 30 s mark (under 60%): the request goes to the background",
      ok and "stage draft, draft still being written" in handoffs()[0] and sm.background_count() == 1, handoffs())
check("A. I get my hands back: Clicky is free for a new question", sm._state == st.CompanionState.IDLE and sm._foreground_free())
check("A. the bubble says it will finish in the background", sm._explanation == st.HANDOFF_TEXT
      and st.HANDOFF_TEXT == "This is taking a while, so I'll finish it in the background. Keep working; I'll put it in once you pause.")
check("A. nothing was typed at the handoff", sm._typer.calls == [])
ok = until(lambda: sm._typer.calls != [])
check("A. the same Gemini request carried on: Gemini wrote the draft once", ok and len(sm._router.calls) == 1, sm._router.calls)
spin(0.4)
check("A. the draft is typed once, by the background task", sm._typer.calls == [FG_TYPED] and sm.background_count() == 0, sm._typer.calls)
check("A. the log has the handoff with its percent and stage, as numbers and codes only",
      " s at 0% (stage draft" in handoffs()[0] and logged("bubble: showed handoff") and MARK not in "".join(LOG), handoffs())

# ---- B. the where-to-type check is running at the mark
setup(script=[(0.55, None), None], idle=0.0); ask(FG_REQ)
ok = until(lambda: handoffs() != [])
check("B. the check is running at the mark: it is cancelled, and the request goes to the background with its finished draft",
      ok and "stage check, draft ready" in handoffs()[0] and sm._typer.calls == [] and sm._check_task is None, handoffs())
first_prompts = len(sm._gemini.prompts); spin(0.3)
check("B. nothing is typed while I keep using the keyboard", sm._typer.calls == [] and len(sm._gemini.prompts) == first_prompts)
IDLE[0] = 10.0
ok = until(lambda: sm._typer.calls != [])
check("B. the background try checks again by itself and types, once", ok and len(sm._gemini.prompts) > first_prompts and sm._typer.calls == [FG_TYPED], sm._typer.calls)
spin(0.7)
check("B. the cancelled check's answer was never used: still typed exactly once", sm._typer.calls == [FG_TYPED] and len(sm._router.calls) == 1)
check("B. a draft that was already finished isn't announced as 'ready' again", not logged("bubble: showed background_ready"))

# ---- C. typing has started: never handed off
setup(); sm._typer.delay = 0.7; ask(FG_REQ)
ok = until(lambda: sm._state == st.CompanionState.IDLE and sm._typer.calls != [], 4.0)
check("C. typing started before the mark and runs past it: it finishes in the foreground, no handoff",
      ok and handoffs() == [] and sm._typer.calls == [FG_TYPED] and sm.background_count() == 0, handoffs())
marks(0.2, 0.4); setup(); sm._typer.delay = 0.8; ask(FG_REQ)
ok = until(lambda: sm._state == st.CompanionState.IDLE and sm._typer.calls != [], 4.0)
check("C. even past the 90 s cap, typing that has started is never handed off", ok and handoffs() == [] and sm._typer.calls == [FG_TYPED])
marks()

# ---- D. the 60% line and the 90 s cap
real_weight = P.WEIGHTS["draft"]; P.WEIGHTS["draft"] = 20.0   # the draft alone is 77% of this request
setup(script=[(0.5, None), None]); ask(FG_REQ)
ok = until(lambda: sm._state == st.CompanionState.IDLE and sm._typer.calls != [], 4.0)
check("D. at the 30 s mark with 60% or more done: it stays in the foreground and finishes there",
      ok and handoffs() == [] and sm._typer.calls == [FG_TYPED] and sm.background_count() == 0, handoffs())
setup(script=[(0.75, None)]); ask(FG_REQ)
ok = until(lambda: handoffs() != [], 4.0)
check("D. still not typing at the 90 s cap: it is handed off anyway, although it is past 60%",
      ok and "at 77%" in handoffs()[0] and sm._typer.calls == [], handoffs())
sm.cancel_background(); spin(0.1)
P.WEIGHTS["draft"] = real_weight

# ---- E. the clocks stand still while Clicky waits for me
setup(script=[UNSURE_REPLY]); ask(FG_REQ)
ok = until(lambda: sm._waiting is not None and sm._waiting.kind == "box")
job = sm._job; spin(1.2)
check("E. the click-the-box wait pauses both clocks: no handoff however long I take",
      ok and handoffs() == [] and sm._waiting is not None and job is not None and job.clock.paused and job.clock.elapsed() < 0.3, handoffs())
sm._end_wait(); spin(0.2)
name_plan = go("Hey,\n\nlunch moved\n\nBest regards,\n{MY_NAME}")
setup(script=[name_plan]); settings.my_name = ""; sm._persisted.my_name = None; ask(FG_REQ)
ok = until(lambda: sm._waiting is not None and sm._waiting.kind == "name")
spin(1.2)
check("E. the name question pauses both clocks too", ok and handoffs() == [] and sm._waiting is not None and sm._typer.calls == [])
sm._end_wait(); spin(0.2); settings.my_name = "Sam Tester"

# ---- F. trigger words still go straight to the background
setup(delay=0.1); ask(BG_REQ); spin(0.03)
check("F. 'very long' sends the request to the background at once, without waiting for the mark",
      sm.background_count() == 1 and handoffs() == [] and logged("bubble: showed background_started"))
until(lambda: sm._typer.calls != []); spin(0.1)

# ---- G. what is never handed off
TERM = st.WritingTarget(90, 900, "Xfce4-terminal", "t", 0, 0, 10, 10)
setup(fg_delay=0.6); sm._writing_target = TERM; CURRENT[0] = TERM; ask(FG_REQ)
ok = until(lambda: sm._state == st.CompanionState.IDLE and sm._typer.calls != [], 4.0)
check("G. a terminal request is never handed off (it is typed plainly, in the foreground)", ok and handoffs() == [] and sm.background_count() == 0)
setup(delay=3.0, fg_delay=0.6)
for i in range(3): sm._tasks.start(__import__("gate_fakes").words(f"filler {i} very long"), st.WritingTarget(200 + i, 5151, "Mousepad", "x", 0, 0, 10, 10),
                                  payload=st.ParsedPrompt(__import__("gate_fakes").words(f"filler {i} very long"))).reminded = True
ask(FG_REQ)
ok = until(lambda: sm._state == st.CompanionState.IDLE and sm._typer.calls != [], 4.0)
check("G. with 3 background tasks already running there is no room: the request stays in the foreground and finishes",
      ok and handoffs() == [] and sm._typer.calls == [FG_TYPED], (handoffs(), sm._typer.calls))
sm.cancel_background(); spin(0.1)

# ---- H. a new question after the handoff, and Esc
setup(fg_delay=0.6); ask(FG_REQ); until(lambda: handoffs() != [])
sm._router.fg_delay = 0.0
ask(f"note the second thing {MARK}")
check("H. a new question right after the handoff: Clicky reminds of the unfinished task first", sm._reminder is not None)
ask("Wait")
ok = until(lambda: len(sm._typer.calls) == 2, 5.0)
check("H. after 'Wait' the new question is answered, and the handed-off draft still lands once",
      ok and sm._typer.calls.count(FG_TYPED) == 2 and len(sm._router.calls) == 2, sm._typer.calls)
setup(fg_delay=0.6, idle=0.0); ask(FG_REQ); until(lambda: handoffs() != [])
until(lambda: logged("draft ready")); sm.cancel_background(); IDLE[0] = 10.0; spin(0.4)
check("H. the tray cancel after a handoff: nothing is typed", sm._typer.calls == [] and sm.background_count() == 0)
setup(fg_delay=5.0); ask(FG_REQ); until(lambda: handoffs() != [])
n = len(sm._router.calls); sm.cancel_background(); spin(0.2)
check("H. cancelling a task whose draft Gemini is still writing stops that request too", sm.background_count() == 0 and sm._typer.calls == [] and n == 1)
check("the handoff log lines never hold the request or the draft", MARK not in "".join(LOG))
finish()
