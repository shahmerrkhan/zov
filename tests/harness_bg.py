"""Shared setup for the background suites: Clicky's state machine with the fakes of the text-only
suite (fake Gemini, fake typer, fake Esc grab, fake windows, fake clipboard), plus a fake idle time.
Nothing on the desktop is touched. Import it after sys.argv = [script, project, state dir]."""
import asyncio, json, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else __import__("tempfile").mkdtemp(prefix="clicky-tests-state."))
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
T.BUSY_POLL_S = 0.01

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_text_only.py")).read()
head = src[:src.index("# ============ the easy case")]
harness = src[src.index("# ============ through Clicky"):src.index("T1, S1 = go(")]
ns = {"__name__": "harness"}
exec(compile(head.replace("PASS = []", "PASS = __import__('builtins').__dict__.setdefault('_bg_pass', [])"), "harness_head", "exec"), ns)
exec(compile(harness, "harness_state", "exec"), ns)
sm, st, ov, app, loop, F, TY = ns["sm"], ns["st"], ns["ov"], ns["app"], ns["loop"], ns["F"], ns["TY"]
NOTES, EASY, clip, AskOptions, CURRENT, settings = ns["WEB"], ns["EASY"], ns["clip"], ns["AskOptions"], ns["CURRENT"], ns["settings"]
field, go = ns["field"], ns["go"]
from clicky.acting import windows as WN
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer, RouterError
from google.genai import types
IDLE = [10.0]
INFO = {}
st.windows.window_info = lambda wid: INFO.get(wid)
OTHER = st.WritingTarget(77, 7777, "Thunar", "files", 0, 0, 500, 500)
st.active_window_target = lambda: OTHER
STOP_REPLY = json.dumps(dict(status="stop", why=f"this page has no place for it {MARK}", steps=[]))
UNSURE_REPLY = json.dumps(dict(status="unsure", why="", steps=[{"do": "type", "what": "message", "text": f"BG typed {MARK}"}]))
class Typer(ns["CountingTyper"]):
    """Counts typing calls; notes which windows got focus and whether the task was already marked."""
    def __init__(self): super().__init__(); self.activated, self.marked, self.delay = [], [], 0.0
    async def activate(self, target): self.activated.append(target.window_id); return True
    give_back_focus = activate
    async def type_draft(self, target, draft, cancel, where="caret"):
        self.marked.append(sm._delivering.typing_started if sm._delivering is not None else None)
        if self.delay: await asyncio.sleep(self.delay)
        return await super().type_draft(target, draft, cancel, where)
class SlowRouter:
    """A draft per request; requests with a background cue take `delay` seconds. `errors`: how many
    calls fail first (a RouterError each)."""
    def __init__(self, delay=0.15, errors=0, fg_delay=0.0): self.delay, self.calls, self.errors, self.fg_delay = delay, [], errors, fg_delay
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        self.calls.append(request.user_prompt)
        slow = "take your time" in request.user_prompt or "very long" in request.user_prompt
        await asyncio.sleep(self.delay if slow else self.fg_delay)
        if self.errors > 0:
            self.errors -= 1
            raise RouterError("Gemini is busy right now")
        text = f"BG draft {MARK}" if slow else f"FG draft {MARK}"
        on_text(text)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), ModelChoice("fast", ns["FAST"], "low", 20), 1, None)
PLAN_BOX = [2]
class PlanGem(ns["Gem"]):
    """The where-to-type check. `script`: one entry per check request, the last one repeats:
    None (a plan that types into the editor box), a reply string, an exception, (delay, any of those),
    or a function returning one of them."""
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, script=None): super().__init__(); self.prompts, self.script = [], list(script or [None])
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        if "belongs to a web browser" in system_prompt: return '{"browser": false}'
        self.prompts.append(request.user_prompt)
        b = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if callable(b): b = b()
        if isinstance(b, tuple):
            await asyncio.sleep(b[0]); b = b[1]
        if isinstance(b, BaseException): raise b
        if b is None:
            which = "BG" if "BG draft" in request.user_prompt else "FG"
            return go(f"{which} typed {MARK}", box=PLAN_BOX[0])
        return b
def window(target=NOTES): return WN.WindowInfo(target.window_id, target.pid, target.app_class, target.title, 0, 0, 1200, 800)
def setup(delay=0.15, idle=10.0, boxes=EASY, script=None, errors=0, fg_delay=0.0):
    PLAN_BOX[0] = 2 if boxes is EASY else 1
    ns["WIN_BOXES"][:] = boxes; CURRENT[0] = NOTES; IDLE[0] = idle; clip.clear(); LOG.clear()
    INFO.clear(); INFO[NOTES.window_id] = window()
    sm._tasks.cancel_all(); sm._tasks._typed_boxes.clear(); sm._tasks._tasks.clear(); sm._tasks._closed = False
    if sm._reminder is not None and sm._reminder.finishing is not None: sm._reminder.finishing.cancel()
    sm._reminder = None; sm._tasks._held_at = None; ov.set_bubble_replies([])
    sm._tasks._idle_seconds = lambda: IDLE[0]
    sm._tasks._draft_gaps_s = (0.02,) * 5
    sm._tasks._gaps_s = (0.05, 0.1); sm._tasks._cap_s = 3.0; sm._tasks._no_answer_gap_s = 0.05; sm._tasks._show_wait_s = 0.3
    sm._typer = Typer(); sm._gemini = PlanGem(script); sm._router = SlowRouter(delay, errors, fg_delay); sm._web_search = None
    sm._usage.limited.clear(); sm._writing_target = NOTES; sm._last_fill = None
    sm._persisted.agent_mode = "writing"; sm._persisted.speak_on = False; settings.my_name = "Sam Tester"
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
def bubble_text(): return ov._bubble.text()
def logged(part): return [x for x in LOG if part in x]
def finish():
    PASS.extend(__import__("builtins").__dict__.get("_bg_pass", []))
    print(f"\n{sum(PASS)}/{len(PASS)} passed")
    sys.exit(0 if all(PASS) else 1)
