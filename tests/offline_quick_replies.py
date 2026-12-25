"""Quick-reply buttons: when Clicky asks something, 2 to 4 short buttons from the reply Clicky
already has (no extra Gemini call), or a plain Done / Not now. Fakes only (harness_bg.py)."""
import json
from harness_bg import *
from clicky.writing import fields as FL
FG_REQ = f"note that lunch moved {MARK}"

# ====================== Part 1: reading the buttons from the reply
Q = FL.quick_replies
good = [{"label": "Done", "means": "done"}, {"label": "Not now, later", "means": "not now"}]
check("two buttons with fixed meanings are read", Q(good) == [("Done", "done"), ("Not now, later", "not now")])
check("the only meanings are done, not now, skip name, use the name on screen", FL.REPLY_MEANS == ("done", "not now", "skip name", "use the name on screen"))
check("a button with any other meaning is dropped", Q(good + [{"label": "Send it", "means": "send"}, {"label": "Delete", "means": "press delete"}]) == Q(good))
check("a label over 24 characters is dropped", Q([{"label": "x" * 25, "means": "done"}, {"label": "y" * 24, "means": "done"}]) == [("y" * 24, "done")] and FL.REPLY_LABEL_LIMIT == 24)
check("a label with a line break or control character is dropped", Q([{"label": "Do\nne", "means": "done"}, {"label": "a\tb", "means": "done"}]) == [])
check("at most 4 buttons are kept", len(Q([{"label": f"b{i}", "means": "done"} for i in range(9)])) == 4)
check("the same label twice is kept once", Q([{"label": "Done", "means": "done"}, {"label": "done", "means": "not now"}]) == [("Done", "done")])
for bad in (None, "Done", {"label": "Done"}, [1, "x", None], [{"label": 5, "means": "done"}], [{"label": "", "means": "done"}], [{"means": "done"}]):
    check(f"anything else gives no buttons: {str(bad)[:30]}", Q(bad) == [])
R = FL.replies_for
check("with two fitting buttons from Gemini those are shown", R(Q(good), ("done", "not now"), FL.DEFAULT_REPLIES) == Q(good))
check("with none (or only one that fits) the plain Done / Not now set is shown",
      R([], ("done", "not now"), FL.DEFAULT_REPLIES) == [("Done", "done"), ("Not now", "not now")]
      and R([("OK", "done"), ("Skip", "skip name")], ("done", "not now"), FL.DEFAULT_REPLIES) == [("Done", "done"), ("Not now", "not now")])
box = FL.Field("0:1", "entry", "editor", "", True, True, 10, 10, 500, 100, True, "", 0)
def reply(status="go", **extra):
    step = {"do": "type", "what": "message", "main": True, "text": "hello there"}
    if status == "go": step["box"] = 1
    return json.dumps(dict(status=status, why="", name_on_screen=None, steps=[step], **extra))
r = FL.read_reply(reply(replies=good), [box], [])
check("the buttons come inside the where-to-type reply Clicky already gets", r.replies == Q(good) and r.status == FL.GO)
r = FL.read_reply(reply(replies=[{"label": "Send", "means": "click send"}]), [box], [])
check("bad buttons never spoil the plan itself", r is not None and r.status == FL.GO and r.replies == [] and len(r.steps) == 1)
check("a button can never be a step: the plan has nothing to press or click", not any(hasattr(r, x) for x in ("press", "click", "open_option")))
check("the prompt asks for the buttons, with the fixed meanings, and says they never press anything on the page",
      '"replies"' in FL.PLAN_SYSTEM_PROMPT and all(f'"{m}"' in FL.PLAN_SYSTEM_PROMPT for m in FL.REPLY_MEANS) and "never presses anything on the page" in FL.PLAN_SYSTEM_PROMPT)

# ====================== Part 2: through Clicky
unsure_with = reply("unsure", replies=[{"label": "All done", "means": "done"}, {"label": "Not now, later", "means": "not now"}, {"label": "Send it", "means": "send"}])
def waiting(kind): return sm._waiting is not None and sm._waiting.kind == kind

setup(script=[unsure_with], idle=0.0); ask(FG_REQ); ok = until(lambda: waiting("box"))
asked = len(sm._gemini.prompts); spin(0.3)
check("the click-the-box question shows Gemini's own buttons (the one with an unknown meaning is gone)", ok and ov.bubble_replies() == ["All done", "Not now, later"], ov.bubble_replies())
check("showing them cost no extra Gemini call", len(sm._gemini.prompts) == asked and len(sm._router.calls) == 1)
ov._bubble.reply_clicked.emit("All done"); app.processEvents(); spin(0.2)
check("pressing a button sends its text as my answer (here: 'done', and Clicky asks me to click the box first)",
      "Click the box first" in sm._explanation and waiting("box"), sm._explanation)
check("pressing a button types nothing and presses nothing on the page", sm._typer.calls == [] and sm._typer.activated == [] and not logged("acting: task"))
ov._bubble.reply_clicked.emit("Not now, later"); app.processEvents()
ok = until(lambda: logged("handoff: task"))
check("'Not now' in the click-the-box wait hands the draft to the background", ok and logged('click wait: ended with "not now"') and sm.background_count() == 1 and sm._typer.calls == [], logged("handoff"))
check("the buttons go when the question is over", ov.bubble_replies() == [] and sm._waiting is None)
check("I get my hands back", sm._state == st.CompanionState.IDLE and sm._explanation == st.HANDOFF_TEXT)
check("the draft wasn't written again", len(sm._router.calls) == 1)
sm.cancel_background(); spin(0.1)

setup(script=[UNSURE_REPLY]); ask(FG_REQ); ok = until(lambda: waiting("box"))
check("no buttons from Gemini: a plain Done and Not now", ok and ov.bubble_replies() == ["Done", "Not now"], ov.bubble_replies())
ask("not now"); ok = until(lambda: logged("handoff: task"))
check("typing 'not now' does the same as the button", ok and sm.background_count() == 1)
sm.cancel_background(); spin(0.1)

from google.genai import errors
setup(script=[lambda: errors.ServerError(503, {"error": {"message": "busy"}})]); ask(FG_REQ); ok = until(lambda: waiting("box"), 5.0)
check("no reply from Gemini at all (too slow or busy): still a plain Done and Not now", ok and ov.bubble_replies() == ["Done", "Not now"], ov.bubble_replies())
ask(f"note something else {MARK}"); spin(0.05)
check("a new question instead of an answer ends the wait and removes the buttons", not waiting("box") and ov.bubble_replies() == [])
until(lambda: sm._state == st.CompanionState.IDLE, 5.0); sm._end_wait(); spin(0.2)

TERMLESS = st.WritingTarget(91, None, "Mousepad", "t", 0, 0, 10, 10)
setup(script=[UNSURE_REPLY]); sm._writing_target = TERMLESS; CURRENT[0] = TERMLESS
for i in range(3): sm._tasks.start(__import__("gate_fakes").words(f"filler {i} very long"), st.WritingTarget(200 + i, 5151, "Mousepad", "x", 0, 0, 10, 10), payload=st.ParsedPrompt(__import__("gate_fakes").words("x"))).reminded = True
sm._router.delay = 3.0; sm._writing_target = NOTES; CURRENT[0] = NOTES
ask(FG_REQ); ok = until(lambda: waiting("box"))
ov._bubble.reply_clicked.emit("Not now"); app.processEvents(); spin(0.3)
check("'Not now' with no room for another background task: the wait just ends, the draft is kept and copied",
      ok and not logged("handoff: task") and sm._waiting is None and clip != [] and sm._typer.calls == [], (clip, sm._explanation))
sm.cancel_background(); spin(0.1)

# ---- the name question
name_plan = go("Hey,\n\nlunch moved\n\nBest regards,\n{MY_NAME}")
setup(script=[name_plan]); settings.my_name = ""; sm._persisted.my_name = None; ask(FG_REQ)
ok = until(lambda: waiting("name")); asked = len(sm._gemini.prompts)
check("the name question has a 'Not now' button", ok and ov.bubble_replies() == ["Not now"], ov.bubble_replies())
ov._bubble.reply_clicked.emit("Not now"); app.processEvents()
ok = until(lambda: sm._typer.calls != [])
check("pressing it signs without a name, and Gemini isn't asked what the answer meant",
      ok and "{MY_NAME}" not in sm._typer.calls[0] and len(sm._gemini.prompts) == asked and ov.bubble_replies() == [], (sm._typer.calls, len(sm._gemini.prompts), asked))
with_skip = json.loads(name_plan); with_skip["replies"] = [{"label": "Skip the name", "means": "skip name"}, {"label": "No name", "means": "skip name"}, {"label": "Done", "means": "done"}]
setup(script=[json.dumps(with_skip)]); settings.my_name = ""; sm._persisted.my_name = None; ask(FG_REQ)
ok = until(lambda: waiting("name"))
check("for the name question only buttons that fit it are shown", ok and ov.bubble_replies() == ["Skip the name", "No name"], ov.bubble_replies())
sm._end_wait(); spin(0.2); settings.my_name = "Sam Tester"
check("the buttons' labels are never logged", not any(w in "".join(LOG) for w in ("All done", "Not now, later", "Skip the name", MARK)))
finish()
