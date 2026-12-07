"""OpenRouter is switched off (plan-providers step 8, v5).

With an OpenRouter key and model set, nothing reaches openrouter.ai. The real state machine and overlay
(offscreen), the real wiring, door, chain and clients; a fake Gemini client, fake screenshots and a fake
typer. EVERY real httpx transport is replaced by a recorder, so a request from any client would be seen:
no key, no network, no real screen, no typing."""
import ast, asyncio, json, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
for name in ("GEMINI_API_KEY", "TAVILY_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ[name] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

import httpx

HOSTS, FAIL_GROQ = [], [False]
async def record(self, request):
    HOSTS.append(request.url.host)
    if FAIL_GROQ[0] and "groq" in request.url.host:
        return httpx.Response(503, json={"error": {"code": 503}}, request=request)
    chunk = {"choices": [{"delta": {"content": "groq says"}, "finish_reason": "stop"}]}
    return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n", request=request)
httpx.AsyncHTTPTransport.handle_async_request = record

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
from clicky.llm.prefixes import AskOptions
from clicky.llm.providers import openrouter as OR_MOD, wiring as W
from clicky.privacy import gate as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay
from clicky.usage_store import UsageTracker

settings.answer_shapes_on = False
settings.tavily_api_key = ""
GQ, OR, GM = "gsk_" + "Q" * 40, "sk-or-v1-" + "R" * 40, "AIza" + "S" * 35

BUILT = []
real_init = OR_MOD.OpenRouterClient.__init__
def noted_init(self, *a, **k):
    BUILT.append(True)
    real_init(self, *a, **k)
OR_MOD.OpenRouterClient.__init__ = noted_init

GEM = []  # (model, images) per Gemini call
class FakeGemini:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    def __init__(self, api_key, max_tokens=8192): pass
    async def stream_response(self, request, system_prompt, model, thinking_level):
        GEM.append((model, len(request.images)))
        yield GeminiReply(text="gemini says", finish_reason=types.FinishReason.STOP)
    async def generate_text(self, *a, **k): return ""
    async def warm_up(self, model): return True
    async def aclose(self): pass
st.GeminiClient = FakeGemini

PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)
SCREENS = []
st.cleared_screens = lambda idx: list(SCREENS)
st.active_window_target = lambda *a, **k: None

class Typer:
    async def type_text(self, *a, **k): pass
    async def aclose(self): pass

ov = Overlay(); sm = st.CompanionStateMachine(ov)
ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
async def fake_shot(target=None):
    return [LabeledImage(G.encode(PX), G.fixed("screen1"))]
sm._capture_for_writing = fake_shot

def keys(gemini="", groq="", openrouter=OR):
    settings.gemini_api_key, settings.groq_api_key, settings.openrouter_api_key = gemini, groq, openrouter
    sm._router = None; sm._gemini = None; sm._text_providers = []
    sm._usage.set_provider_cooldowns({})
    GEM.clear(); HOSTS.clear(); FAIL_GROQ[0] = False
    sm._ensure_clients()

def ask(mode, text):
    sm._persisted.agent_mode = mode; sm._writing_target = None; sm._typer = Typer(); sm._web_search = None
    async def go():
        ov.prompt_submitted.emit(text, None, AskOptions())
        if sm._current_task is not None:
            await asyncio.gather(sm._current_task, return_exceptions=True)
        await asyncio.sleep(0.2)
    loop.run_until_complete(go()); app.processEvents()

def no_openrouter():
    return not any("openrouter" in h for h in HOSTS) and not BUILT

# ============ the switch and the wiring
check("the switch is off", W.OPENROUTER_ON is False)
check("a key and a model are set for this run", bool(OR) and bool(settings.openrouter_model.strip()))
settings.groq_api_key, settings.openrouter_api_key = GQ, OR
check("wiring: no openrouter client", [n for n, _ in W.text_providers(settings, UsageTracker())] == ["groq"])
check("wiring: no openrouter slot; groq then gemini", [s.name for s in W.chain_slots(settings)] == ["groq", "gemini"])
settings.groq_api_key = ""
check("an openrouter key alone is no text provider", not W.has_text_provider(settings) and W.text_providers(settings, UsageTracker()) == [])

# ============ the whole app
SCREEN = [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), G.encode(PX), 1600, 900, True)]
for label, k in (("openrouter only", {}), ("with gemini", dict(gemini=GM)),
                 ("with groq", dict(groq=GQ)), ("all three", dict(gemini=GM, groq=GQ))):
    for screens in ([], SCREEN):
        for mode, text in (("vision", "what is two plus two"), ("vision", "/p what is two plus two"),
                           ("writing", "write a thank you note"), ("writing", "/p write a thank you note")):
            SCREENS[:] = screens
            keys(**k)
            ask(mode, text)
            check(f"{label}, {mode}{' strong' if text.startswith('/p') else ''}"
                  f"{' with a screenshot' if screens else ''}: nothing to openrouter", no_openrouter(), HOSTS)

# ============ the order that is left: groq, then gemini
SCREENS[:] = []
keys(gemini=GM, groq=GQ)
ask("writing", "write a thank you note")
check("text: groq answers, gemini not asked (the recorder does see requests)",
      HOSTS == ["api.groq.com"] and not GEM, (HOSTS, GEM))
keys(gemini=GM, groq=GQ); FAIL_GROQ[0] = True
ask("writing", "write a thank you note")
check("text: a failing groq is asked once, then gemini",
      HOSTS == ["api.groq.com"] and len(GEM) == 1 and no_openrouter(), (HOSTS, GEM))
keys(groq=GQ); FAIL_GROQ[0] = True
ask("writing", "write a thank you note")
check("text: groq fails and there is no gemini: nothing else is tried", HOSTS == ["api.groq.com"] and not GEM and no_openrouter(), HOSTS)
SCREENS[:] = SCREEN
keys(gemini=GM, groq=GQ)
ask("vision", "what is this")
check("screenshot: groq's picture model first (4b), gemini not asked, nothing to openrouter",
      HOSTS == ["api.groq.com"] and not GEM and no_openrouter(), (HOSTS, GEM))

HOSTS.clear()
loop.run_until_complete(sm.aclose())
check("shutdown: nothing to openrouter", no_openrouter(), HOSTS)

# ============ nothing else in the app can build the client
root = pathlib.Path(sys.argv[1]) / "clicky"
builders, urls = set(), set()
for path in root.rglob("*.py"):
    source = path.read_text()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "OpenRouterClient":
            builders.add(path.relative_to(root).as_posix())
    if "openrouter.ai/api" in source:
        urls.add(path.relative_to(root).as_posix())
check("scan: only the wiring builds the client", builders == {"llm/providers/wiring.py"}, builders)
check("scan: only the client file holds the API address", urls == {"llm/providers/openrouter.py"}, urls)

print(f"{sum(PASS)}/{len(PASS)} passed")
