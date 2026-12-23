"""Background tasks: a long draft written while the user works, then typed once they pause.
Part 1: the task manager alone (clicky/tasks.py) with fake write/deliver/idle pieces.
Part 2: through Clicky's state machine, with the same fakes the text-only suite uses
(fake Gemini, fake typer, fake Esc grab, fake windows). Nothing on the desktop is touched."""
import asyncio, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2] if len(sys.argv) > 2 else __import__("tempfile").mkdtemp(prefix="clicky-tests-state.")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
from types import SimpleNamespace as NS
from clicky import tasks as T

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
LOG = []
class KeepLog(logging.Handler):
    def emit(self, record): LOG.append(record.getMessage())
logging.getLogger().addHandler(KeepLog(level=logging.DEBUG)); logging.getLogger().setLevel(logging.DEBUG)
MARK = "zqxmarker"

# ====================== Part 1: the manager
T.BUSY_POLL_S = 0.01
WIN = NS(window_id=7, app_name="notes")
class World:
    def __init__(self, write_s=0.03, idle=10.0, ready=True, outcomes=None, write_error=None):
        self.write_s, self.idle, self.ready, self.write_error = write_s, idle, ready, write_error
        self.outcomes = list(outcomes or [T.Delivery(T.TYPED)])
        self.delivered, self.announced, self.untyped, self.changes, self.active = [], [], [], 0, 0
        self.max_active = 0
        self.m = T.BackgroundTasks(self.write, self.deliver, lambda: self.ready, lambda t: self.announced.append(t.id),
                                   self.show_untyped, self.changed, lambda: self.idle,
                                   cap_s=0.5, try_gaps_s=(0.03, 0.06), no_answer_gap_s=0.03, show_wait_s=0.2,
                                   draft_gaps_s=(0.01,) * 5)
    def changed(self): self.changes += 1
    async def write(self, task):
        await asyncio.sleep(self.write_s)
        if self.write_error: raise self.write_error
        return f"draft for {task.request} {MARK}"
    async def deliver(self, task):
        self.active += 1; self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.02)
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if callable(out): out = out(task)
        if out.outcome in (T.TYPED, T.FINAL): task.typing_started = True
        self.delivered.append((task.id, out.outcome)); self.active -= 1
        return out
    async def show_untyped(self, task, why): self.untyped.append((task.id, why, task.draft))
async def settle(w, task, limit=2.0):
    end = time.monotonic() + limit
    while task.state in T.ACTIVE_STATES and time.monotonic() < end: await asyncio.sleep(0.01)
def run(coro): return asyncio.run(coro)

async def t_simple():
    w = World(); t = w.m.start("hello", WIN, NS(id="b1")); n = w.m.count()
    await settle(w, t); return w, t, n
w, t, n = run(t_simple())
check("a task writes, says it's ready, then types: once", t.state == T.DONE and w.delivered == [(t.id, T.TYPED)] and w.announced == [t.id] and n == 1)
check("the count goes back to 0, and the tray was told", w.m.count() == 0 and w.changes >= 2)
check("the log has ids, counts and timings only, never the draft", any("draft ready after" in x for x in LOG) and MARK not in "".join(LOG))

async def t_busy():
    w = World(idle=0.4); t = w.m.start("r", WIN)
    await asyncio.sleep(0.15); mid = (list(w.delivered), list(w.announced), t.state)
    w.idle = 3.5; await settle(w, t); return w, t, mid
w, t, mid = run(t_busy())
check("finished while the user is typing: the bubble says ready, but nothing is typed yet", mid == ([], [t.id], T.WAITING), mid)
check("once they've been idle 3 s it is typed, once", w.delivered == [(t.id, T.TYPED)] and T.IDLE_BEFORE_FOCUS_S == 3.0)
check("the log says how long the wait was and what it was spent on, with the idle reading",
      any("try 1 of 10 starts after waiting" in x and "you busy" in x and "a question running" in x and "idle reading 3.5 s" in x for x in LOG),
      [x for x in LOG if "starts after" in x][-1:])
async def t_idle_edge():
    w = World(idle=2.9); w.m.start("r", WIN); await asyncio.sleep(0.15); a = list(w.delivered)
    w.idle = None; await asyncio.sleep(0.1); b = list(w.delivered); w.m.cancel_all(); return a, b
a, b = run(t_idle_edge())
check("2.9 s idle isn't enough, and an idle time that can't be read counts as busy", a == [] and b == [])
async def t_busy_forever():
    w = World(idle=0.0); t = w.m.start("r", WIN); await settle(w, t); return w, t
w, t = run(t_busy_forever())
check("busy the whole time: never typed; the draft goes to the bubble and clipboard with the reason",
      w.delivered == [] and t.state == T.FAILED and len(w.untyped) == 1 and "busy" in w.untyped[0][1] and MARK in w.untyped[0][2])

async def t_foreground():
    w = World(ready=False); t = w.m.start("r", WIN); await asyncio.sleep(0.15)
    mid = (list(w.delivered), list(w.announced)); w.ready = True; await settle(w, t); return w, t, mid
w, t, mid = run(t_foreground())
check("a question running in the foreground: the task waits, the bubble isn't touched", mid == ([], []), mid)
check("when the question is done, the task announces and types", w.delivered == [(t.id, T.TYPED)] and w.announced == [t.id])

async def t_retry_lands():
    w = World(outcomes=[T.Delivery(T.RETRY, "the window is closed", "window_gone"), T.Delivery(T.RETRY, "closed"), T.Delivery(T.TYPED)])
    t = w.m.start("r", WIN); await settle(w, t); return w, t
w, t = run(t_retry_lands())
check("target window closed, then back: retried with pauses until it lands", [o for _, o in w.delivered] == [T.RETRY, T.RETRY, T.TYPED] and t.state == T.DONE and t.tries == 2 and t.attempts == 3)
check("said ready only once across the retries", w.announced == [t.id] and w.untyped == [])
async def t_retry_gives_up():
    w = World(outcomes=[T.Delivery(T.RETRY, "the notes window it was for is closed or hidden", "window_gone")])
    t = w.m.start("r", WIN); await settle(w, t); return w, t
w, t = run(t_retry_gives_up())
check("it never lands: after the limit the draft is kept, copied, and the exact reason is given",
      t.state == T.FAILED and len(w.untyped) == 1 and w.untyped[0][1] == "the notes window it was for is closed or hidden" and MARK in w.untyped[0][2] and 2 <= t.tries <= 10, (t.tries, w.untyped))
check("the limits are constants", (T.DELIVERY_CAP_S, T.TRY_GAPS_S, T.MAX_TRIES, T.MAX_TASKS)
      == (600.0, (5.0, 10.0, 15.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0), 10, 3))
async def t_give_up():
    w = World(outcomes=[T.Delivery(T.GIVE_UP, "the window shows a different app now", "window_changed")])
    t = w.m.start("r", WIN); await settle(w, t); return w, t
w, t = run(t_give_up())
check("the window changed into another app: no retry, straight to the bubble and clipboard", t.attempts == 1 and t.tries == 0 and len(w.untyped) == 1)

async def t_final():
    w = World(outcomes=[T.Delivery(T.FINAL, "stopped with Esc", "esc")]); t = w.m.start("r", WIN); await settle(w, t)
    await asyncio.sleep(0.15); return w, t
w, t = run(t_final())
check("Esc during delivery: it ends there and is never tried again", w.delivered == [(t.id, T.FINAL)] and t.state == T.DONE and t.attempts == 1)
async def t_started_then_retry():
    def sneaky(task): task.typing_started = True; return T.Delivery(T.RETRY, "x")
    w = World(outcomes=[sneaky]); t = w.m.start("r", WIN); await settle(w, t); await asyncio.sleep(0.15); return w, t
w, t = run(t_started_then_retry())
check("a delivery that reached typing is never run again, even if it asks to be", t.attempts == 1 and len(w.delivered) == 1)

# Since Phase A commit b the box that counts is the one a task really typed into: the try reports it
# (`Delivery.boxes`) and the next task's try looks it up once its plan is known (`taken_by`).
from clicky.writing.fields import Field
SAME_BOX = Field("0:1", "text", "editor", "", True, False, 20, 60, 600, 400, True, "", 0)
def into_same_box(w):
    def out(task):
        if w.m.taken_by(WIN.window_id, SAME_BOX) is not None:
            return T.Delivery(T.GIVE_UP, "another background draft was already typed into that box", "box_taken")
        return T.Delivery(T.TYPED, boxes=[(WIN.window_id, SAME_BOX)])
    return out
async def t_two_same_box():
    w = World(); w.outcomes = [into_same_box(w)]
    a = w.m.start("first", WIN, NS(id="b1")); b = w.m.start("second", WIN, NS(id="b1"))
    await settle(w, a); await settle(w, b); return w, a, b
w, a, b = run(t_two_same_box())
check("two tasks for the same box: only one types; the other's draft goes to the bubble", sorted(o for _, o in w.delivered) == [T.GIVE_UP, T.TYPED]
      and len(w.untyped) == 1 and "already typed into that box" in w.untyped[0][1])
check("two deliveries never overlap", w.max_active == 1)
async def t_two_boxes():
    w = World(); a = w.m.start("first", WIN, NS(id="b1")); b = w.m.start("second", NS(window_id=8, app_name="mail"), NS(id="b1"))
    await settle(w, a); await settle(w, b); return w
w = run(t_two_boxes())
check("two tasks for different windows both type, one after the other", len(w.delivered) == 2 and w.max_active == 1 and w.untyped == [])
async def t_max():
    w = World(write_s=0.2); ts = [w.m.start(f"r{i}", NS(window_id=i, app_name="x")) for i in range(5)]
    n = w.m.count(); w.m.cancel_all(); await asyncio.sleep(0.05); return ts, n
ts, n = run(t_max())
check("at most 3 run at once; a fourth isn't started", n == 3 and ts[3] is None and ts[4] is None)

async def t_cancel():
    w = World(write_s=0.1); t = w.m.start("r", WIN); await asyncio.sleep(0.02); ok = w.m.cancel(t.id); await asyncio.sleep(0.3); return w, t, ok
w, t, ok = run(t_cancel())
check("cancelled while writing: nothing announced, nothing typed", ok and t.state == T.CANCELLED and w.delivered == [] and w.announced == [] and w.untyped == [])
async def t_cancel_waiting():
    w = World(idle=0.0); t = w.m.start("r", WIN); await asyncio.sleep(0.1); n = w.m.cancel_all(); await asyncio.sleep(0.3); return w, t, n
w, t, n = run(t_cancel_waiting())
check("cancelled while waiting for the user to pause: nothing typed", n == 1 and t.state == T.CANCELLED and w.delivered == [] and w.m.count() == 0)
async def t_quit():
    w = World(idle=0.0); a = w.m.start("r", WIN); b = w.m.start("r2", NS(window_id=9, app_name="y")); await asyncio.sleep(0.1)
    await w.m.aclose(); w.idle = 10.0; await asyncio.sleep(0.2); c = w.m.start("late", WIN); return w, a, b, c
w, a, b, c = run(t_quit())
check("quitting stops every task and types nothing; none can start afterwards", w.delivered == [] and a.state == b.state == T.CANCELLED and c is None)
async def t_write_fails():
    w = World(write_error=RuntimeError("Gemini didn't finish the draft")); t = w.m.start("r", WIN); await settle(w, t); return w, t
w, t = run(t_write_fails())
check("the draft can't be written: the user is told why, nothing is typed", t.state == T.FAILED and w.delivered == [] and w.untyped and "Gemini" in w.untyped[0][1])
async def t_untyped_waits():
    w = World()
    def busy_again(task): w.ready = False; return T.Delivery(T.GIVE_UP, "x")  # a question starts during the try
    w.outcomes = [busy_again]; t = w.m.start("r", WIN)
    while not w.delivered: await asyncio.sleep(0.01)
    await asyncio.sleep(0.1); mid = len(w.untyped); w.ready = True; await settle(w, t); return mid, len(w.untyped)
mid, end = run(t_untyped_waits())
check("an untyped draft waits for the bubble to be free before it is shown (never over a running answer)", mid == 0 and end == 1, (mid, end))

# ====================== Part 2: through Clicky
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_text_only.py")).read()
head = src[:src.index("# ============ the easy case")]
harness = src[src.index("# ============ through Clicky"):src.index("T1, S1 = go(")]
ns = {"__name__": "harness"}
_argv = sys.argv; sys.argv = [_argv[0], _argv[1], os.environ["XDG_STATE_HOME"]]
exec(compile(head.replace("PASS = []", "PASS = __import__('builtins').__dict__.setdefault('_bg_pass', [])"), "harness_head", "exec"), ns)
exec(compile(harness, "harness_state", "exec"), ns)
sys.argv = _argv
sm, st, ov, app, loop, F, TY = ns["sm"], ns["st"], ns["ov"], ns["app"], ns["loop"], ns["F"], ns["TY"]
NOTES, EASY, clip, AskOptions, CURRENT = ns["NOTES"], ns["EASY"], ns["clip"], ns["AskOptions"], ns["CURRENT"]
from clicky.acting import windows as WN
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from google.genai import types
IDLE = [10.0]
sm._tasks._idle_seconds = lambda: IDLE[0]
sm._tasks._draft_gaps_s = (0.01,) * 5; sm._tasks._gaps_s = (0.05, 0.1); sm._tasks._cap_s = 1.0; sm._tasks._no_answer_gap_s = 0.05; sm._tasks._show_wait_s = 0.3
INFO = {NOTES.window_id: WN.WindowInfo(NOTES.window_id, NOTES.pid, NOTES.app_class, NOTES.title, 0, 0, 1200, 800)}
st.windows.window_info = lambda wid: INFO.get(wid)
OTHER = st.WritingTarget(77, 7777, "Thunar", "files", 0, 0, 500, 500)
st.active_window_target = lambda: OTHER
class Typer(ns["CountingTyper"]):
    def __init__(self): super().__init__(); self.activated = []
    async def activate(self, target): self.activated.append(target.window_id); return True
class SlowRouter:
    """A draft per request text; background drafts take `delay` seconds."""
    def __init__(self, delay=0.15): self.delay, self.calls = delay, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        self.calls.append(request.user_prompt)
        slow = "take your time" in request.user_prompt or "very long" in request.user_prompt
        if slow: await asyncio.sleep(self.delay)
        text = f"BG draft {MARK}" if slow else f"FG draft {MARK}"
        on_text(text)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), ModelChoice("fast", ns["FAST"], "low", 20), 1, None)
def plan(text): return ns["go"](text)
class PlanGem(ns["Gem"]):
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """The placement check types whatever draft it was given into the editor box."""
    def __init__(self): super().__init__(); self.prompts = []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        if "belongs to a web browser" in system_prompt: return '{"browser": false}'
        self.prompts.append(request.user_prompt)
        which = "BG" if "BG draft" in request.user_prompt else "FG"
        return ns["go"](f"{which} typed {MARK}", box=PLAN_BOX[0])
PLAN_BOX = [2]
def setup(delay=0.15, idle=10.0, boxes=EASY):
    PLAN_BOX[0] = 2 if boxes is EASY else 1
    ns["WIN_BOXES"][:] = boxes; CURRENT[0] = NOTES; IDLE[0] = idle; clip.clear(); LOG.clear()
    INFO[NOTES.window_id] = WN.WindowInfo(NOTES.window_id, NOTES.pid, NOTES.app_class, NOTES.title, 0, 0, 1200, 800)
    sm._tasks.cancel_all(); sm._tasks._typed_boxes.clear(); sm._tasks._tasks.clear()
    sm._reminder = None; sm._tasks._held_at = None
    sm._typer = Typer(); sm._gemini = PlanGem(); sm._router = SlowRouter(delay); sm._web_search = None
    sm._usage.limited.clear(); sm._writing_target = NOTES; sm._last_draft = None; sm._last_fill = None
    sm._persisted.agent_mode = "writing"; sm._persisted.speak_on = False; ns["settings"].my_name = "Sam Tester"
def ask(text):
    ov.prompt_submitted.emit(text, None, AskOptions()); app.processEvents()
def spin(s):
    end = time.monotonic() + s
    while time.monotonic() < end:
        loop.run_until_complete(asyncio.sleep(0.01)); app.processEvents()
def until(cond, limit=3.0):
    end = time.monotonic() + limit
    while not cond() and time.monotonic() < end:
        loop.run_until_complete(asyncio.sleep(0.01)); app.processEvents()
    return cond()
BG_REQ = f"write a very long note about the launch {MARK}"
bubble = ov._bubble
def bubble_text(): return bubble._text.toPlainText() if hasattr(bubble, "_text") and hasattr(bubble._text, "toPlainText") else ""

setup(); counts = []
sm.background_changed.connect(counts.append)
ask(BG_REQ); spin(0.05)
check("a long request starts a background task and the bubble says Clicky will come back",
      sm.background_count() == 1 and "come back" in st.BACKGROUND_STARTED_TEXT and sm._typer.calls == [])
check("Clicky is free again at once (the input bar can take a new question)", sm._state == st.CompanionState.IDLE and sm._foreground_free())
check("the tray is told a task is running", counts and counts[-1] == 1, counts)
ok = until(lambda: sm._typer.calls != [])
check("when the draft is ready and the user is idle, it is typed into the window they asked from: once",
      ok and sm._typer.calls == [f"BG typed {MARK}"] and NOTES.window_id in sm._typer.activated, sm._typer.calls)
spin(0.3)
check("it is not typed a second time", sm._typer.calls == [f"BG typed {MARK}"] and sm.background_count() == 0)
check("focus goes back to the window the user was in", sm._typer.activated[-1] == OTHER.window_id, sm._typer.activated)
check("the tray count is back to 0", counts[-1] == 0, counts[-3:])
check("the background check never opened or pressed anything (no acting task)", sm._act_task is None and not any("acting: task" in x for x in LOG))
check("the log never has the request or the draft", MARK not in "".join(LOG))
check("the log has a code for what the bubble showed", any(x == "bubble: showed background_started" for x in LOG)
      and any(x == "bubble: showed background_ready" for x in LOG) and any(x == "bubble: showed typed" for x in LOG),
      [x for x in LOG if x.startswith("bubble:")])

setup(idle=0.2); ask(BG_REQ)
until(lambda: any("draft ready" in x for x in LOG)); spin(0.3)
check("draft ready while the user is typing elsewhere: the bubble says so, nothing is typed, focus isn't moved",
      sm._typer.calls == [] and sm._typer.activated == [] and "ready" in sm._explanation.lower(), sm._explanation)
IDLE[0] = 4.0
check("after they pause it is typed once", until(lambda: sm._typer.calls != []) and sm._typer.calls == [f"BG typed {MARK}"])

setup(delay=0.4); ask(BG_REQ); spin(0.05)
ask(f"note that lunch moved {MARK}")
check("a new question while the task runs: Clicky first reminds of the unfinished task (offline_reminder has the details)",
      sm._reminder is not None and sm._typer.calls == [])
ask("Wait")
ok = until(lambda: f"FG typed {MARK}" in sm._typer.calls, 2.0)
check("after 'Wait' the new question is answered and typed on its own", ok and sm._typer.calls == [f"FG typed {MARK}"], sm._typer.calls)
ok = until(lambda: len(sm._typer.calls) == 2)
check("then the background draft lands too; neither is typed twice or mixed up",
      ok and sm._typer.calls == [f"FG typed {MARK}", f"BG typed {MARK}"], sm._typer.calls)

setup(); CURRENT[0] = None; INFO.pop(NOTES.window_id, None); ask(BG_REQ)
until(lambda: any("delivery try 1: retry (window_gone)" in x for x in LOG)); spin(0.05)
check("target window closed: nothing typed, the try is logged with a code", sm._typer.calls == [])
CURRENT[0] = NOTES; INFO[NOTES.window_id] = WN.WindowInfo(NOTES.window_id, NOTES.pid, NOTES.app_class, NOTES.title, 0, 0, 1200, 800)
check("the window comes back: the retry lands it, once", until(lambda: sm._typer.calls != []) and sm._typer.calls == [f"BG typed {MARK}"])

setup(); CURRENT[0] = None; INFO.pop(NOTES.window_id, None); ask(BG_REQ)
ok = until(lambda: clip != [], 4.0)
check("the window never comes back: the finished draft is kept in the bubble and copied, with the exact reason",
      ok and clip == [f"BG draft {MARK}"] and sm._typer.calls == [] and "closed or hidden" in sm._explanation, (clip, sm._explanation))

setup(); INFO[NOTES.window_id] = WN.WindowInfo(NOTES.window_id, NOTES.pid, "Firefox", "x", 0, 0, 1, 1); ask(BG_REQ)
ok = until(lambda: clip != [], 3.0)
check("the window is a different app now: nothing typed there, draft kept and copied", ok and sm._typer.calls == [] and "different app" in sm._explanation)

moved = st.WritingTarget(NOTES.window_id, NOTES.pid, NOTES.app_class, NOTES.title, 640, 300, 900, 700)
setup(); CURRENT[0] = moved; ask(BG_REQ)
check("the window moved while the user worked: the check runs on where it is now, and it is typed", until(lambda: sm._typer.calls != []))

full = [ns["field"]("0:1", "editor", multi=True, focused=True, y=60, text="my own words")]
setup(boxes=full); ask(BG_REQ)
ok = until(lambda: sm._typer.calls != [] or clip != [], 3.0)
check("the box now holds the user's own text: the draft is added before it, nothing is overwritten",
      ok and sm._typer.calls == [f"BG typed {MARK}\n\n"] and clip == [], (sm._typer.calls, clip))

setup(delay=0.3); ask(BG_REQ); spin(0.05); sm.cancel_background(); spin(0.6)
check("cancelled from the tray: nothing is typed, the count is 0", sm._typer.calls == [] and sm.background_count() == 0)

setup(delay=0.3); ask(BG_REQ); spin(0.05)
loop.run_until_complete(sm._tasks.aclose()); spin(0.5)
check("quitting Clicky stops the task and types nothing", sm._typer.calls == [] and sm.background_count() == 0)
sm._tasks._closed = False

# --- the tab mix-up of Nov 10, 20:07: the last thing Clicky typed was in another tab of the same window
from clicky.writing.fields import Earlier
LAST = "what clicky typed last time"
elsewhere = ns["field"]("9:9", "Message Body", multi=True, y=300, text="")
setup(); sm._last_fill = (NOTES.window_id, [Earlier(f"old words from another tab {MARK}", "message", "Message Body", elsewhere)])
ask(BG_REQ); ok = until(lambda: sm._typer.calls != [])
check("replay: Clicky typed in another tab of this window last time; the background draft is NOT a follow-up and is typed",
      ok and sm._typer.calls == [f"BG typed {MARK}"] and any("not a follow-up" in x for x in LOG)
      and not any(LAST in p for p in sm._gemini.prompts) and not any("where-to-type: a follow-up" in x for x in LOG),
      (sm._typer.calls, [x for x in LOG if "follow-up" in x]))
mine = ns["field"]("0:1", "editor", multi=True, focused=True, y=60, text=f"old words here {MARK}")
setup(boxes=[mine]); sm._last_fill = (NOTES.window_id, [Earlier(f"old words here {MARK}", "message", "editor", mine)])
ask(BG_REQ); until(lambda: sm._gemini.prompts != [])
check("the earlier text is still in the window's box when asked: it is a follow-up, and the check is told so",
      any("a follow-up to 1 earlier piece(s)" in x for x in LOG) and any(LAST in p for p in sm._gemini.prompts))
spin(0.3)
setup(delay=0.3); ask(BG_REQ); spin(0.05)
sm._last_fill = (NOTES.window_id, [Earlier(f"typed meanwhile {MARK}", "message", "editor", ns["EMPTY_FOCUSED"])])
ok = until(lambda: sm._typer.calls != [])
check("what Clicky types in that window after the task was asked never turns the task into a follow-up",
      ok and not any(LAST in p for p in sm._gemini.prompts))
check("the follow-up log lines hold counts only", MARK not in "".join(LOG))

setup(); ask(f"note that lunch moved {MARK}")
until(lambda: sm._typer.calls != [])
check("an ordinary Write request is not a background task", sm._typer.calls == [f"FG typed {MARK}"] and not any("background: task" in x for x in LOG))
for text, want in (("write a very long email to sam", True), ("draft this in the background", True), ("take your time and write the report", True),
                   ("write a long email", False), ("reply to sam", False), ("my background is in design", False)):
    check(f"background cue {text!r}: {want}", bool(st.BACKGROUND_CUES.search(text)) is want)
TERM = st.WritingTarget(90, 900, "Xfce4-terminal", "t", 0, 0, 10, 10)
check("never a background task for a terminal or with no window", not sm._start_background(st.ParsedPrompt(__import__("gate_fakes").words("write a very long thing")), TERM)
      and not sm._start_background(st.ParsedPrompt(__import__("gate_fakes").words("write a very long thing")), None))

PASS += __import__("builtins").__dict__.get("_bg_pass", [])
print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
