"""The log never holds draft text: request, draft, the model's plan text, box contents, the length reply.

Drives the real state machine (offscreen Qt) through Write drafts with the REAL where-to-type check
and the real fill, with fakes underneath: fake Gemini, fake screenshot, fake accessibility, fake typer,
fake focus moves, fake Esc grab, fake clipboard. Every log record from every logger (DEBUG and up,
with tracebacks) is captured and searched for a marker word that appears only in user text.
Nothing is typed, clicked or captured for real. No network."""
import asyncio, json, logging, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
TMPROOT = tempfile.mkdtemp(prefix="clicky-privacy-", dir=sys.argv[2] if len(sys.argv) > 2 else None)
os.environ["XDG_STATE_HOME"] = TMPROOT
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
os.environ["MY_NAME"] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# --- capture every log record, formatted the way the log file formats it, tracebacks included
RECORDS = []
class Keep(logging.Handler):
    def emit(self, record):
        RECORDS.append(self.format(record))
keep = Keep(level=logging.DEBUG)
keep.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
root = logging.getLogger()
root.addHandler(keep)
root.setLevel(logging.DEBUG)

from PyQt6.QtWidgets import QApplication
app = QApplication([])
from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
from clicky.config import settings
from clicky.llm import length as L
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay
from clicky.writing import fields as F
from clicky.writing import target as T
from clicky.writing import typer as TY

M = "zqxmarker"  # only ever in user text
def leaks():
    return [r for r in RECORDS if M in r.lower()]

STRONG = ModelChoice("strong", "gemini-3.8-flash", "medium", 20)
class Router:
    def __init__(self, replies): self.replies = list(replies)
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        text = self.replies.pop(0) if self.replies else "an answer"
        on_text(text)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), STRONG, 1, None)

class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Fake Gemini for the quick calls: each model gets its scripted reply (an exception is raised)."""
    def __init__(self): self.by, self.calls = {}, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(model)
        b = self.by.get(model, "")
        if isinstance(b, BaseException): raise b
        return b
    async def aclose(self): pass

class FakeEsc:
    def __init__(self, on_escape, deadline_s, what="typing"): self.released, self.expired = False, False
    def acquire(self): return True
    def extend(self, s): pass
    def release(self): self.released = True
st.EscGrab = FakeEsc
clipboard = []
async def fake_clip(text): clipboard.append(text); return True
st.set_clipboard_text = fake_clip
st.refresh_target = lambda t: t

SHOT = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)
st.cleared_screens = lambda *a, **k: [SHOT]
st.cleared_region = lambda *a, **k: SHOT

WEB = T.WritingTarget(22, 998, "Google-chrome", "Inbox - Gmail", 0, 0, 1920, 1080)
BOXES = [
    dict(id="0:1", role="entry", name="To recipients", description="", multi_line=False, focused=True,
         x=10, y=100, w=500, h=30, readable=True, text="", length=0),
    dict(id="0:2", role="entry", name="Subject", description="", multi_line=False, focused=False,
         x=10, y=140, w=500, h=30, readable=True, text="", length=0),
    dict(id="0:3", role="text", name="Message Body", description="", multi_line=True, focused=False,
         x=10, y=180, w=500, h=300, readable=True, text=f"older text {M} already here\n-- \nsig", length=40),
]
async def fake_atspi(cmd, pid, *args, **k):
    if cmd == "fields":
        return {"ok": True, "fields": [dict(b) for b in BOXES]}
    return {"ok": False, "why": "not faked"}
F.atspi = fake_atspi

async def fake_move(target, place):
    return True, "", place.field
st.move_to = fake_move
typed = []
class Typer:
    async def activate(self, target): return True
    async def type_draft(self, target, draft, cancel, where="caret"):
        typed.append(draft); return TY.TypeResult(True, TY.Method.INSERT, draft, len(draft))
    async def replace_previous(self, previous, new, cancel):
        typed.append(new); return TY.TypeResult(True, TY.Method.REPLACE, new, len(new))
    async def rewrite_part(self, target, old, new, cancel):
        typed.append(new); return TY.TypeResult(True, TY.Method.REWRITE, new, len(new))
    async def aclose(self): pass

loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
ov = Overlay(); sm = st.CompanionStateMachine(ov)
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm._typer = Typer(); gem = Gem(); sm._gemini = gem
settings.my_name = f"Sam {M}son"

REQ = f"email bob that the {M} launch moved to friday"
DRAFT = f"The {M} launch moved to Friday."
def plan(*steps, status="go", why=""):
    return json.dumps(dict(status=status, why=why, name_on_screen=f"Sam {M}son", steps=list(steps)))
SUBJECT = {"box": 2, "do": "type", "what": "subject", "text": f"{M} launch moved"}
BODY = {"box": 3, "do": "add_start", "what": "message", "main": True, "text": f"Hey Bob,\n\n{DRAFT}\n\nThanks,\n{{MY_NAME}}"}

def send(replies=(DRAFT,)):
    RECORDS.clear(); typed.clear(); clipboard.clear(); gem.calls.clear()
    sm._writing_target = WEB; sm._last_draft = None; sm._last_fill = None
    sm._persisted.agent_mode = "writing"; sm._router = Router(replies); sm._web_search = None
    ov.prompt_submitted.emit(REQ, None, AskOptions()); app.processEvents()
    task = sm._current_task
    if task is not None:
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
    app.processEvents()

def where_lines():
    return [r for r in RECORDS if "where-to-type" in r]

# ============ 1. go: two boxes typed
gem.by = {settings.gemini_fast_model: plan(SUBJECT, BODY)}
send()
check("go: the draft was typed (the test really ran the fill)", len(typed) == 2 and any(M in t for t in typed), typed)
check("go: the log has where-to-type lines (the test really saw the log)", len(where_lines()) >= 2, where_lines())
check("go: no draft, request, plan or box text in the log", leaks() == [], leaks())

# ============ 2. the fast model's reply is unreadable but full of user text; strong answers
gem.by = {settings.gemini_fast_model: f"sure! here is {DRAFT} and {{not json",
          settings.gemini_model: plan(SUBJECT, BODY)}
send()
check("unreadable fast reply: strong typed it", len(typed) == 2 and gem.calls[:3] == [settings.gemini_fast_model, settings.gemini_fast_model, settings.gemini_model], gem.calls)
check("unreadable fast reply: logged as unreadable", any("unreadable reply" in r for r in RECORDS))
check("unreadable fast reply: no user text in the log", leaks() == [], leaks())

# ============ 3. stop: the model says why (the reason is shown, but not logged with user text)
gem.by = {settings.gemini_fast_model: plan(SUBJECT, status="stop", why="the subject box already has text")}
send()
check("stop: nothing typed", typed == [])
check("stop: no user text in the log", leaks() == [], leaks())

# ============ 4. vet stops it: a replace with no quote
REPLACE = {"box": 3, "do": "replace", "what": "message", "main": True, "text": f"{DRAFT} {M} extra"}
gem.by = {settings.gemini_fast_model: plan(REPLACE)}
send()
check("vet stop: nothing typed", typed == [])
check("vet stop: no user text in the log", leaks() == [], leaks())

# ============ 5. both models fail (one error, one unreadable): the click wait (shortened here), nobody clicks
gem.by = {settings.gemini_fast_model: RuntimeError("boom"), settings.gemini_model: f"{M} not json"}
st.WAIT_S = 0.3
send()
st.WAIT_S = 30.0
check("both fail: nothing typed in that window", typed == [])
check("both fail: no user text in the log", leaks() == [], leaks())

# ============ 6. a follow-up rewrite of the text typed last time
gem.by = {settings.gemini_fast_model: plan(SUBJECT, BODY)}
send()
first_fill = sm._last_fill
REWRITE = {"box": 3, "do": "rewrite", "what": "message", "main": True, "text": f"Hey Bob,\n\nShorter {M}.\n\nThanks,\n{{MY_NAME}}"}
gem.by = {settings.gemini_fast_model: plan(REWRITE)}
RECORDS.clear(); typed.clear()
sm._last_fill = first_fill
sm._persisted.agent_mode = "writing"; sm._router = Router([f"Shorter {M}."])
ov.prompt_submitted.emit(f"make the {M} one shorter", None, AskOptions()); app.processEvents()
loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True)); app.processEvents()
check("follow-up: went through the check (logged as a follow-up)", any("follow-up" in r for r in RECORDS), RECORDS[-6:])
check("follow-up: no user text in the log", leaks() == [], leaks())

# ============ 7. the length check: an unreadable reply that quotes the spoken words
class LenModel:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        return f"1. maybe? the user said {M} briefly"
class NoLimits:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass
RECORDS.clear()
d = loop.run_until_complete(L.decide_length(__import__("gate_fakes").words(f"tell me {M} briefly please"), "vision", LenModel(), "fast", "strong", NoLimits()))
check("length: unreadable replies logged", sum("unreadable reply" in r for r in RECORDS) == 2, RECORDS)
check("length: no spoken words in the log", leaks() == [], leaks())

# ============ 8. the click-wait match: an unreadable reply full of the pieces' text
class MatchModel:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        return f"piece {M} goes there"
RECORDS.clear()
box = F.Field("0:2", "entry", "Subject", "", False, True, 10, 140, 500, 30, True, f"{M} typed", 9)
pieces = [F.Step(f"{M} subject", "subject"), F.Step(f"{M} body", "message", main=True)]
r = loop.run_until_complete(F.match_piece(pieces, box, WEB, MatchModel(), "fast", NoLimits(), []))
check("match: unreadable → unknown", r[0] is None)
check("match: no piece text in the log", leaks() == [], leaks())

# sanity: the marker check itself works
RECORDS.clear(); logging.getLogger("probe").info("x %s", M)
check("sanity: a leaked marker is caught", len(leaks()) == 1)

print(f"{sum(PASS)}/{len(PASS)} passed")
