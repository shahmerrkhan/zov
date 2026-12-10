"""The app wired to the provider chain (plan-providers step 7, state.py).

The real state machine and overlay (offscreen) with a fake Gemini client, the real Groq and OpenRouter clients
over a fake HTTP transport, fake screenshots and a fake typer: no key, no network, no real screen, no typing.
Shows that
- Clicky starts with any set of keys, and says what is missing only when nothing can answer,
- a text question takes Groq; one that needs the screen goes to Groq's picture model first (4b) with Gemini as the
  backup, and never to another text provider,
- without Gemini a screenshot goes to Groq alone, and a draft is shown but not typed,
- shutdown closes the clients, and no key reaches the log."""
import asyncio, json, logging, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
for name in ("GEMINI_API_KEY", "TAVILY_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ[name] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Grab(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, r): self.lines.append(r.getMessage())
grab = Grab()
logging.getLogger().addHandler(grab)
logging.getLogger().setLevel(logging.DEBUG)

import httpx
import qasync
from PIL import Image
from PyQt6.QtWidgets import QApplication
app = QApplication([])
loop = qasync.QEventLoop(app); asyncio.set_event_loop(loop)

from clicky import state as st
import gate_fakes; gate_fakes.install(st)
st.CompanionStateMachine.EARLY_CHECK_ON = False
st.CompanionStateMachine._warm_up = lambda self: None
from clicky.config import settings
from clicky.llm.gemini import GeminiReply, LabeledImage, types
from clicky.privacy import gate as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.llm.prefixes import AskOptions
from clicky.ui.overlay import Overlay

settings.answer_shapes_on = False
settings.tavily_api_key = ""
GQ, OR, GM = "gsk_" + "Q" * 40, "sk-or-v1-" + "R" * 40, "AIza" + "S" * 35

GEM = []  # (model, images) per Gemini call
class FakeGemini:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    closed = 0
    def __init__(self, api_key, max_tokens=8192): pass
    async def stream_response(self, request, system_prompt, model, thinking_level):
        GEM.append((model, len(request.images)))
        yield GeminiReply(text="gemini draft", finish_reason=types.FinishReason.STOP)
    async def generate_text(self, *a, **k): return ""
    async def warm_up(self, model): return True
    async def aclose(self): FakeGemini.closed += 1
st.GeminiClient = FakeGemini

SENT, SAY = [], {"groq": "groq draft"}
def handler(request):
    who = "groq" if "groq" in request.url.host else "openrouter"
    body = json.loads(request.content)
    SENT.append((who, body))
    with_picture = any(isinstance(m["content"], list) and any(p.get("type") == "image_url" for p in m["content"])
                       for m in body["messages"])
    text = SAY.get("groq_picture", SAY["groq"]) if with_picture and who == "groq" else SAY.get(who, who)
    chunk = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)
SCREENS = []
st.cleared_screens = lambda idx: list(SCREENS)
st.active_window_target = lambda *a, **k: None

class Typer:
    def __init__(self): self.calls = []
    async def type_text(self, *a, **k): self.calls.append(a)
    async def aclose(self): pass

ov = Overlay(); sm = st.CompanionStateMachine(ov)
BUBBLE = []
real_update = ov.update_bubble_text
ov.update_bubble_text = lambda text: (BUBBLE.append(str(text)), real_update(text))
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
async def fake_shot(target=None):
    return [LabeledImage(G.encode(PX), G.fixed("screen1"))]
sm._capture_for_writing = fake_shot

def keys(gemini="", groq="", openrouter=""):
    settings.gemini_api_key, settings.groq_api_key, settings.openrouter_api_key = gemini, groq, openrouter
    sm._router = None; sm._gemini = None; sm._text_providers = []
    sm._usage.set_provider_cooldowns({})
    GEM.clear(); SENT.clear(); BUBBLE.clear(); SAY["groq"] = "groq draft"; SAY.pop("groq_picture", None)

def start():
    router = sm._ensure_clients()
    for _, client in sm._text_providers:
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return router

def ask(mode, text):
    sm._persisted.agent_mode = mode; sm._writing_target = None; sm._typer = Typer(); sm._web_search = None
    async def go():  # Vision needs the loop running when the prompt arrives, as in the app
        ov.prompt_submitted.emit(text, None, AskOptions())
        if sm._current_task is not None:
            await asyncio.gather(sm._current_task, return_exceptions=True)
        await asyncio.sleep(0.2)
    loop.run_until_complete(go()); app.processEvents()
    return BUBBLE[-1] if BUBBLE else ""

for label, k, want in (("gemini only", dict(gemini=GM), (True, False, [])),
                       ("groq only", dict(groq=GQ), (False, True, ["groq"])),
                       ("openrouter only", dict(openrouter=OR), (False, False, [])),
                       ("all three", dict(gemini=GM, groq=GQ, openrouter=OR), (True, True, ["groq"])),
                       ("no keys", {}, (False, False, []))):
    keys(**k); router = start()
    plain = isinstance(router, st.ModelRouter)  # no other provider: Gemini's router itself, as before
    got = (plain or router.today is not None, not plain and router.chain is not None,
           [n for n, _ in sm._text_providers])
    check(f"starts with {label}", got == want and (sm._client() is not None) == want[0], got)
    check(f"{label}: setup message only when nothing is set up", (st._setup_problem() is not None) == (label in ("no keys", "openrouter only")))

keys(gemini=GM)
check("gemini only: the app's router is Gemini's own, nothing around it", type(start()) is st.ModelRouter)

keys()
check("no keys: the bubble names the gemini key", "GEMINI_API_KEY" in ask("vision", "hello") and not SENT and not GEM)

# --- Write: Groq first, Gemini for the screen
keys(gemini=GM, groq=GQ); start()
shown = ask("writing", "write a thank you note")
check("write, no screen needed: groq drafts it", [s[0] for s in SENT] == ["groq"] and not GEM, (SENT and SENT[0][0], GEM))
keys(gemini=GM, groq=GQ); start(); SAY["groq"] = "[NEED_SCREEN]"; SAY["groq_picture"] = "groq picture draft"
shown = ask("writing", "write a thank you note")
def has_picture(body): return "image_url" in json.dumps(body["messages"][-1])
check("write needing the screen: groq asks, then groq's picture model gets the picture (4b), gemini not asked",
      [s[0] for s in SENT] == ["groq", "groq"] and not has_picture(SENT[0][1]) and has_picture(SENT[1][1]) and not GEM,
      (len(SENT), GEM))
check("the picture went over HTTP only to Groq's picture request, never to a text-only request or another provider",
      [has_picture(s[1]) for s in SENT] == [False, True] and {s[0] for s in SENT} == {"groq"})
keys(gemini=GM, groq=GQ); start(); SAY["groq"] = "[NEED_SCREEN]"; SAY["groq_picture"] = "[NEED_SCREEN]"
shown = ask("writing", "write a thank you note")
check("write: if Groq's picture answer is empty of a draft the app does not loop; nothing typed",
      len(SENT) <= 3 and sm._typer.calls == [], (len(SENT), sm._typer.calls))
keys(groq=GQ); start(); SAY["groq"] = "[NEED_SCREEN]"; SAY["groq_picture"] = "groq picture draft"
shown = ask("writing", "write a thank you note")
check("write needing the screen without gemini: groq's picture model drafts it, shown and not typed",
      len(SENT) == 2 and not GEM and any("groq picture draft" in t for t in BUBBLE) and sm._typer.calls == [],
      (len(SENT), shown[:80]))
keys(groq=GQ); start()
ask("writing", "write a thank you note")
check("groq only: the draft is shown and nothing is typed", any("groq draft" in t for t in BUBBLE) and sm._typer.calls == [])

# --- Vision
SCREENS[:] = [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), G.encode(PX), 1600, 900, True)]
keys(gemini=GM, groq=GQ); start()
ask("vision", "what is this")
check("vision with a screenshot: groq's picture model first (4b), gemini not asked",
      [s[0] for s in SENT] == ["groq"] and "image_url" in json.dumps(SENT[0][1]["messages"][-1]) and not GEM, (GEM, len(SENT)))
keys(gemini=GM); start()
ask("vision", "what is this")
check("vision with a screenshot and no groq: gemini only", len(GEM) == 1 and GEM[0][1] == 1 and not SENT, (GEM, len(SENT)))
keys(groq=GQ); start()
shown = ask("vision", "what is this")
check("vision with a screenshot and no gemini: groq alone answers it",
      len(SENT) == 1 and "image_url" in json.dumps(SENT[0][1]["messages"][-1]) and not GEM and "groq draft" in shown, shown[:80])
SCREENS[:] = []
keys(gemini=GM, groq=GQ); start()
ask("vision", "what is two plus two")
check("vision with no screenshot: groq answers", [s[0] for s in SENT] == ["groq"] and not GEM, (len(SENT), GEM))

# --- wording names the provider that answered
from clicky.llm.model_router import ModelChoice, RoutedAnswer
def answered(provider, text=""):
    return RoutedAnswer(reply=GeminiReply(text=text), choice=ModelChoice("fast", "m-1", "low", 1.0), provider=provider)
check("footer: the chain names its provider", st._answered_by_line(answered("groq")) == "answered by groq (m-1).")
check("footer: Gemini's router keeps its wording",
      st._answered_by_line(answered("")) == "answered by the fast model (m-1).")
check("empty draft: named after the provider, gemini without one",
      st._final_draft_text(answered("openrouter"), "").startswith("openrouter sent back")
      and st._final_draft_text(answered(""), "").startswith("gemini sent back"))
FOOT = []
real_footer = ov.update_bubble_footer
ov.update_bubble_footer = lambda html: (FOOT.append(html), real_footer(html))
SCREENS[:] = []
keys(gemini=GM, groq=GQ); start()
ask("vision", "what is two plus two")
check("a chain answer's footer says groq", any("answered by groq (" in f for f in FOOT), FOOT[-1:])

# --- shutdown
keys(groq=GQ); start()
client = sm._text_providers[0][1]
closed = []
async def noted(): closed.append(True)
client.aclose = noted
loop.run_until_complete(sm.aclose())
check("shutdown without gemini still closes the clients", closed == [True])

check("no key in any log line", not any(k in line for line in grab.lines for k in (GQ, OR, GM)), len(grab.lines))
print(f"{sum(PASS)}/{len(PASS)} passed")
