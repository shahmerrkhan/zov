"""Phase A, commit b: "two background drafts never go into the same box" now goes by the box a
task really typed into (same window, same place on screen), looked up after the plan is known.

Fakes only (fake Gemini, fake boxes, fake typer, fake windows); nothing on the desktop is touched."""
import sys
sys.argv = [sys.argv[0], sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else __import__("tempfile").mkdtemp(prefix="clicky-tests-state.")]
from harness_bg import ns, sm, F, LOG, check, setup, ask, spin, until, finish, NOTES, INFO, window, field, T, NS, MARK
from dataclasses import replace

SECRET = "SECRET-DRAFT-XYZ"
def leaks(): return [x for x in LOG if SECRET in x or MARK in x]
def arun(coro): return ns["loop"].run_until_complete(coro)

# ============ the lookup itself (tasks.py `taken_by`)
def manager():
    async def nothing(*a): return None
    return T.BackgroundTasks(nothing, nothing, lambda: True, lambda t: None, nothing)
def box(id="0:1", name="editor", x=20, y=60, w=600, h=400, role="text"):
    return F.Field(id, role, name, "", True, False, x, y, w, h, True, "", 0)
m = manager(); m._typed_boxes.append((7, box(), "task-a"))
check("lookup: the same box in the same window is taken, and the task that typed is named", m.taken_by(7, box(id="9:9")) == "task-a")
check("lookup: the same position in another window doesn't count", m.taken_by(8, box()) is None)
check("lookup: another box in the same window doesn't count", m.taken_by(7, box("0:2", "notes", y=500)) is None)
check("lookup: a backup-click point inside a recorded box is taken", m.taken_by(7, point=(300, 200)) == "task-a")
check("lookup: a point outside every recorded box isn't", m.taken_by(7, point=(300, 700)) is None and m.taken_by(8, point=(300, 200)) is None)
check("lookup: a rich-text part inside the recorded box counts as that box", m.taken_by(7, box("0:1.4", "", y=100, h=20)) == "task-a")
m = manager(); m._typed_boxes.append((7, box(w=-1, h=-1, x=-1, y=-1), "task-a"))
check("lookup (Q3): two boxes with no size and the same name and kind count as the same box",
      m.taken_by(7, box("5:5", w=-1, h=-1, x=-1, y=-1)) == "task-a")
check("lookup (Q3): no size and another name: not the same box", m.taken_by(7, box("5:5", "notes", w=-1, h=-1, x=-1, y=-1)) is None)
check("lookup: nothing recorded, nothing taken", manager().taken_by(7, box()) is None and manager().taken_by(7) is None)
check("the old key is gone: a task no longer carries a box key", not hasattr(T.BgTask("r", NS(window_id=7)), "box_key"))
check("a try reports the boxes it typed into (empty unless it says so)", T.Delivery(T.TYPED).boxes == [] and T.Delivery(T.TYPED, boxes=[(7, box())]).boxes[0][0] == 7)

# ============ through Clicky
real_atspi = F.atspi
FOCUS = [None]  # the box that has focus when the user asks (None: no box has focus)
async def atspi_focus(cmd, pid, *args, **k):
    if cmd == "focused":
        f = FOCUS[0]
        if f is None: return {"ok": False, "why": F.NO_FOCUSED_BOX}
        if f == "broken": return {"ok": False, "why": "the app isn't visible to accessibility"}
        return {"ok": True, "field": dict(id=f.id, role=f.role, name=f.name, description="", multi_line=f.multi_line, focused=True,
                                          x=f.x, y=f.y, w=f.w, h=f.h, readable=True, text=f.text, length=f.length)}
    return await real_atspi(cmd, pid, *args, **k)
F.atspi = atspi_focus
TWO = [field("0:1", "editor", multi=True, y=60), field("0:2", "notes", multi=True, y=500)]
class BoxGem(ns["Gem"]):
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """The plan's box by a word in the request: pears -> box 2, anything else -> box 1."""
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        if "belongs to a web browser" in system_prompt: return '{"browser": false}'
        which = "FG" if "FG draft" in request.user_prompt else "BG"
        return ns["go"](f"{which} typed {SECRET}", box=2 if "pears" in request.user_prompt else 1)
def bg(words):
    """Start one background task and return it (earlier tasks count as already reminded of)."""
    for t in sm._tasks._tasks: t.reminded = True
    n = len(sm._tasks._tasks)
    ask(f"write a very long note about {words} {MARK}"); spin(0.02)
    return sm._tasks._tasks[n]
def done(*tasks):
    until(lambda: all(t.state not in T.ACTIVE_STATES for t in tasks), 5.0); spin(0.2)
def start(boxes=TWO, focus=None):
    setup(boxes=boxes); FOCUS[0] = focus; sm._gemini = BoxGem()
def taken_lines(): return [x for x in LOG if "box_taken;" in x]

# --- the 12 Nov case: two tasks, the same window, no box had focus, plans for DIFFERENT boxes
start(); a = bg("apples"); b = bg("pears"); done(a, b)
check("12 Nov case: no box had focus when either was asked", (a.box, a.box_focus, b.box, b.box_focus) == (None, "no", None, "no"))
check("12 Nov case: both drafts are typed, each into its own box (before commit b the second was refused)",
      a.state == T.DONE and b.state == T.DONE and len(sm._typer.calls) == 2 and taken_lines() == [], (a.state, b.state, b.end_code))
check("12 Nov case: both boxes are recorded for the next task", sorted(bx.name for _, bx, _ in sm._tasks._typed_boxes) == ["editor", "notes"]
      and {w for w, _, _ in sm._tasks._typed_boxes} == {NOTES.window_id})

# --- the same box: the second task is refused, after its plan, with the fix 9b detail
start(); a = bg("apples"); b = bg("apples again"); done(a, b)
check("same box: the first is typed, the second gets box_taken and its draft goes to the bubble",
      a.state == T.DONE and b.state == T.FAILED and b.end_code == "box_taken" and len(sm._typer.calls) == 1
      and b.why == "another background draft was already typed into that box", (a.state, b.state, b.end_code, b.why))
check("same box: the refusal comes after the plan (one try ran), not before the try", b.attempts == 1 and b.tries == 0, (b.attempts, b.tries))
check("same box: the log says no box had focus when asked and which task typed there first",
      taken_lines() == [f"background: task {b.id}: box_taken; the box focused when asked: no; same window as task {a.id}"], taken_lines())
check("same box: the second draft is on the clipboard, never lost", any("BG draft" in c for c in ns["clip"]), ns["clip"])
start(focus=TWO[0]); a = bg("apples"); b = bg("apples again"); done(a, b)
check("same box, a box had focus when asked: the log says yes and its kind",
      taken_lines() == [f"background: task {b.id}: box_taken; the box focused when asked: yes (text); same window as task {a.id}"], taken_lines())
start(focus="broken"); a = bg("apples"); b = bg("apples again"); done(a, b)
check("same box, focus couldn't be read when asked: the log says unknown",
      taken_lines() == [f"background: task {b.id}: box_taken; the box focused when asked: unknown; same window as task {a.id}"], taken_lines())

# --- a box had focus when both were asked, but the plans are for different boxes: both typed
start(focus=TWO[0]); a = bg("apples"); b = bg("pears"); done(a, b)
check("the box that had focus when asked is no longer the key: different planned boxes are both typed",
      a.state == T.DONE and b.state == T.DONE and len(sm._typer.calls) == 2, (a.state, b.state, b.end_code))

# --- same window, same spot, another page title: still the same box
start(); a = bg("apples"); done(a)
INFO[NOTES.window_id] = replace(window(), title="Another page entirely - Mousepad")
b = bg("apples again"); done(b)
check("same window, same spot, a different page title: counts as the same box (the title plays no part)",
      a.state == T.DONE and b.state == T.FAILED and b.end_code == "box_taken", (a.state, b.state, b.end_code))

# --- a box typed in an OLDER run doesn't count
OLD = f"typed long ago {SECRET}"
WITH_OLD = [TWO[0], field("0:2", "notes", multi=True, y=500, text=OLD)]  # box 2 still holds an older run's text
start(boxes=WITH_OLD)
sm._last_fill = (NOTES.window_id, [F.Earlier(OLD, "message", "notes", WITH_OLD[1])])
a = bg("apples"); done(a)
remembered = sorted(e.label for e in sm._last_fill[1]) if sm._last_fill else []
check("older run: what Clicky remembers typing in the window holds the older box too", a.state == T.DONE and remembered == ["editor", "notes"],
      (a.state, a.end_code, remembered))
check("older run: only the box typed in THIS run is recorded as taken, not the older one",
      [bx.name for _, bx, _ in sm._tasks._typed_boxes] == ["editor"] and sm._tasks.taken_by(NOTES.window_id, WITH_OLD[1]) is None,
      [bx.name for _, bx, _ in sm._tasks._typed_boxes])
start()
calls = ns["write"](BoxGem(), boxes=TWO)  # a foreground request types into box 1
start_boxes = list(sm._tasks._typed_boxes)
setup(boxes=TWO); FOCUS[0] = None; sm._gemini = BoxGem()
a = bg("apples"); done(a)
check("a foreground draft's box is never recorded as taken", start_boxes == [] and a.state == T.DONE, (start_boxes, a.state, a.end_code))

# --- a try that typed nothing records nothing
start(); sm._gemini = ns["Gem"]()  # every reply is unreadable: no plan
a = bg("apples"); spin(0.4)
check("a try that typed nothing records no box", sm._tasks._typed_boxes == [] and sm._typer.calls == [])
sm._tasks.cancel_all(); spin(0.05)

# --- the saved file stays compatible, and a restored task still types
start(); a = bg("apples"); record = sm._task_record(a); done(a)
check("the saved task holds the same fields as before (no box list, no new keys)",
      sorted(record) == sorted(["id", "request", "draft", "target", "follow_up", "earlier", "tries", "attempts", "typing_started",
                                "ready_at", "label", "reminded", "length", "strong"]), sorted(record))
start()
restored = sm._task_from(dict(record, id="restored1", draft=f"BG draft {SECRET}"))
sm._tasks.resume(restored); done(restored)
check("a task restored from the state file is still typed", restored.state == T.DONE and len(sm._typer.calls) == 1, (restored.state, restored.end_code))
b = bg("apples again"); done(b)
check("and the box it typed into counts for the next task", b.state == T.FAILED and b.end_code == "box_taken", (b.state, b.end_code))

check("no draft text and no user text in any log line", leaks() == [], leaks()[:3])
F.atspi = real_atspi
sm._tasks.cancel_all(); spin(0.05)
finish()
