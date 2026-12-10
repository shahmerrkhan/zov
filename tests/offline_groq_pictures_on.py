"""Groq pictures ON for Vision answers and Write drafts (plan-providers section 6, commit 4b).

The real state machine and overlay (offscreen), the real gate, door, chain and the shipped Groq client over a
fake HTTP transport, a fake Gemini client and fake screenshots: no key, no network, no real screen, no typing.
Nothing is switched on in this test: the shipped class flags are what run. Shows that
- a Vision question and a Write draft that needs the screen go to Groq's picture model first, and the picture
  Groq gets is byte for byte the blacked-out copy Gemini gets when Groq fails (black box still black),
- a Groq picture answer NEVER moves the pointer (no size is trusted, so nothing is padded and no scale is
  set); the same tag from Gemini still does,
- a request holding an image that isn't the gate's blacked-out copy, and a look that may not be sent, send
  nothing to anyone,
- a Groq failure or a resting picture entry gives the answer to Gemini; no Groq key means Gemini only,
- an empty GROQ_VISION_MODEL sends no pictures,
- small screenshot calls and Act mode (generate_text) reach Gemini only, and Groq's own generate_text refuses
  a picture; OpenRouter gets no request at all."""
import asyncio, base64, io, json, os, pathlib, sys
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
import qasync
from PIL import Image, ImageDraw
from PyQt6.QtWidgets import QApplication
app = QApplication([])
loop = qasync.QEventLoop(app); asyncio.set_event_loop(loop)

from clicky import state as st
import gate_fakes; gate_fakes.install(st)
st.CompanionStateMachine.EARLY_CHECK_ON = False
st.CompanionStateMachine._warm_up = lambda self: None
from clicky.config import settings
from clicky.llm import door as D
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage, types
from clicky.llm.prefixes import AskOptions
from clicky.llm.providers import errors as PE, groq as GQ
from clicky.privacy import gate as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

settings.answer_shapes_on = False
settings.tavily_api_key = ""
GROQ_KEY, GEM_KEY, OR_KEY = "gsk_" + "Q" * 40, "AIza" + "S" * 35, "sk-or-v1-" + "R" * 40
VISION = "qwen/qwen3.8-27b"
BOX = (20, 20, 120, 90)  # blacked out before the picture was cleared

def blacked(w=320, h=180):
    image = Image.new("RGB", (w, h), (210, 210, 210))
    ImageDraw.Draw(image).rectangle(BOX, fill=(0, 0, 0))
    return G.encode(G.from_mask(image, (0, 0), True))

SHOT = blacked()  # the one blacked-out copy every path below must send, and nothing else
def opened(data): return Image.open(io.BytesIO(bytes(data))).convert("RGB")

# ============ what ships
check("shipped: Groq takes pictures, no size is trusted (so the pointer never moves)",
      GQ.GroqClient.TAKES_IMAGES is True and GQ.TRUSTED_SIZES == frozenset())
check("the Groq client still checks the seal", GQ.GroqClient.CHECKS_SEAL is True)

GEM = []     # (model, [picture bytes]) per Gemini stream call
GEM_TEXT = []  # (model, number of pictures) per Gemini generate_text call
GEM_SAY = {"text": "gemini hi"}
class FakeGemini:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    def __init__(self, api_key, max_tokens=8192): pass
    async def stream_response(self, request, system_prompt, model, thinking_level):
        GEM.append((model, [bytes(i.data) for i in request.images]))
        yield GeminiReply(text=GEM_SAY["text"], finish_reason=types.FinishReason.STOP)
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        GEM_TEXT.append((model, len(request.images)))
        return "ok"
    async def warm_up(self, model): return True
    async def aclose(self): pass
st.GeminiClient = FakeGemini

SENT = []  # (host, body)
MODE = {"status": 200, "say": lambda body: "groq hi"}
def handler(request):
    body = json.loads(request.content)
    SENT.append((request.url.host, body))
    if "groq" in request.url.host and MODE["status"] != 200:
        return httpx.Response(MODE["status"], json={"error": {"code": MODE["status"]}})
    text = MODE["say"](body)
    chunk = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

def groq_sent(): return [b for host, b in SENT if "groq" in host]
def has_image(body): return any(isinstance(m["content"], list) and any(p.get("type") == "image_url" for p in m["content"])
                                for m in body["messages"])
def pictures(body):
    out = []
    for m in body["messages"]:
        if isinstance(m["content"], list):
            out += [base64.b64decode(p["image_url"]["url"].split(",", 1)[1]) for p in m["content"]
                    if p.get("type") == "image_url"]
    return out

SCREENS = [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), SHOT, 320, 180, True)]
st.cleared_screens = lambda idx: list(SCREENS)
st.active_window_target = lambda *a, **k: None

class Typer:
    def __init__(self): self.calls = []
    async def type_text(self, *a, **k): self.calls.append(a)
    async def aclose(self): pass

ov = Overlay(); sm = st.CompanionStateMachine(ov)
BUBBLE, FLOWN = [], []
real_update = ov.update_bubble_text
ov.update_bubble_text = lambda text: (BUBBLE.append(str(text)), real_update(text))
ov.show_cursor_at = lambda x, y: None
ov.fly_cursor_to = lambda x, y: FLOWN.append((x, y))
async def fake_shot(target=None):
    return [LabeledImage(SHOT, G.fixed("screen1"))]
sm._capture_for_writing = fake_shot

def fresh(gemini=GEM_KEY, groq=GROQ_KEY, openrouter="", vision=VISION, say=None, status=200):
    settings.gemini_api_key, settings.groq_api_key, settings.openrouter_api_key = gemini, groq, openrouter
    settings.groq_vision_model = vision
    sm._router = None; sm._gemini = None; sm._text_providers = []
    sm._usage.set_provider_cooldowns({})
    GEM.clear(); GEM_TEXT.clear(); SENT.clear(); BUBBLE.clear(); FLOWN.clear()
    GEM_SAY["text"] = "gemini hi"
    MODE["status"], MODE["say"] = status, say or (lambda body: "groq hi")
    router = sm._ensure_clients()
    for _, client in sm._text_providers:
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return router

def ask(mode, text):
    sm._persisted.agent_mode = mode; sm._writing_target = None; sm._typer = Typer(); sm._web_search = None
    sm._memory.clear()
    async def go():
        ov.prompt_submitted.emit(text, None, AskOptions())
        if sm._current_task is not None:
            await asyncio.gather(sm._current_task, return_exceptions=True)
        await asyncio.sleep(0.2)
    loop.run_until_complete(go()); app.processEvents()
    return BUBBLE[-1] if BUBBLE else ""

# ============ Vision
fresh(say=lambda body: "this is a page")
shown = ask("vision", "what is this")
sent = groq_sent()
check("vision: the screenshot goes to Groq first, on the picture model, and Gemini hears nothing",
      len(sent) == 1 and sent[0]["model"] == VISION and has_image(sent[0]) and not GEM, (len(sent), GEM))
check("vision: the answer text shows in the bubble", "this is a page" in shown, shown[:60])
check("vision: Groq got exactly the blacked-out copy, black box still black, the rest still light",
      pictures(sent[0]) == [bytes(SHOT)]
      and max(opened(pictures(sent[0])[0]).crop(BOX).getextrema())[1] < 40
      and min(opened(pictures(sent[0])[0]).crop((200, 100, 300, 170)).getextrema())[0] > 150)

# the same question when Groq fails: Gemini gets the very same bytes
fresh(status=503)
shown = ask("vision", "what is this")
check("vision, Groq fails: Gemini answers",
      len(groq_sent()) == 1 and len(GEM) == 1 and "gemini hi" in shown, (len(groq_sent()), GEM and GEM[0][0]))
check("vision: the picture Groq was sent is the same bytes Gemini gets (one blacked-out copy)",
      pictures(groq_sent()[0]) == GEM[0][1] == [bytes(SHOT)])

# a resting picture entry: straight to Gemini, no Groq request
shown = ask("vision", "what is this again")
check("vision, picture entry resting: Gemini answers and Groq gets no request",
      len(groq_sent()) == 1 and len(GEM) == 2 and "gemini hi" in shown, (len(groq_sent()), len(GEM)))

# ============ the pointer
TAG = "it is here [POINT:500,281:save]"
fresh(say=lambda body: TAG)
shown = ask("vision", "where is save")
check("pointer: a Groq picture answer with a point tag never flies, and the text still shows",
      len(groq_sent()) == 1 and FLOWN == [] and "it is here" in shown, (FLOWN, shown[:60]))
check("pointer: the tag is not left in the bubble", "[POINT" not in shown, shown[:80])
fresh(status=503); GEM_SAY["text"] = TAG
ask("vision", "where is save")
check("pointer: the same tag from Gemini (Groq failed) still flies once", len(FLOWN) == 1 and len(GEM) == 1, (FLOWN, len(GEM)))

# the client alone, at the two sizes a screen check used to trust: sent as they are, no scale
def stream_reply(width, height):
    picture = blacked(width, height)
    door = D.Door(provider=lambda: None, providers=lambda: [("groq", GQ.GroqClient(
        GROQ_KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))))])
    req = GeminiRequest(user_prompt=G.user_words("point at save"), images=[LabeledImage(picture, G.fixed("screen1"))])
    SENT.clear(); MODE["status"], MODE["say"] = 200, (lambda body: TAG)
    async def go():
        return [r async for r in door.stream_response(req, G.plain_system_prompt("you are clicky."), GQ.POINT_MODEL,
                                                       "low", provider="groq")]
    return picture, loop.run_until_complete(go())[-1]
for size in ((1280, 720), (1600, 900), (1920, 1080)):
    picture, reply = stream_reply(*size)
    check(f"client, {size[0]}x{size[1]}: the picture goes as it is and no scale is set",
          reply.point_y_scale is None and pictures(groq_sent()[-1]) == [bytes(picture)], reply.point_y_scale)

# ============ Write
def draft_say(body):
    return "Hello, thanks for the note." if has_image(body) else "[NEED_SCREEN]"
fresh(say=draft_say)
shown = ask("writing", "write a thank you note")
sent = groq_sent()
check("write: asks for the screen, then Groq's picture model drafts from it; Gemini hears nothing",
      len(sent) == 2 and not has_image(sent[0]) and has_image(sent[1]) and sent[1]["model"] == VISION and not GEM,
      (len(sent), GEM))
check("write: the picture is the blacked-out copy", pictures(sent[1]) == [bytes(SHOT)])
check("write: the draft shows", any("thanks for the note" in t for t in BUBBLE), BUBBLE[-1][:60] if BUBBLE else "")
# Groq answers the text request ([NEED_SCREEN]), then fails the picture request: Gemini drafts, same bytes
fresh(say=lambda body: "[NEED_SCREEN]")
real_handler = handler
def flaky(request):
    body = json.loads(request.content)
    if has_image(body):
        SENT.append((request.url.host, body))
        return httpx.Response(503, json={"error": {"code": 503}})
    return real_handler(request)
for _, client in sm._text_providers:
    client._http = httpx.AsyncClient(transport=httpx.MockTransport(flaky))
ask("writing", "write a thank you note")
check("write, the picture request to Groq fails: Gemini drafts it from the same blacked-out copy",
      len(GEM) == 1 and GEM[0][1] == [bytes(SHOT)] and any("gemini hi" in t for t in BUBBLE), (len(GEM), BUBBLE[-1:]))

# ============ a look that may not be sent, an image that isn't the gate's copy
fresh()
door = sm._door
def refused_for(images):
    req = GeminiRequest(user_prompt=G.user_words("what is this"), images=images)
    try:
        loop.run_until_complete(door.answer(req, G.plain_system_prompt("you are clicky."),
                                            on_text=lambda t: None, on_status=lambda t: None))
    except G.Refused:
        return True
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__
    return False
fake_raw = bytes(SHOT)  # the same JPEG bytes, but not the gate's object
check("an image that isn't the gate's blacked-out copy is refused and nothing is sent to anyone",
      refused_for([LabeledImage(fake_raw, G.fixed("screen1"))]) is True and SENT == [] and GEM == [])
try:
    G.ClearedImage(b"x", 1, 1)
    forged = False
except TypeError:
    forged = True
check("a cleared image can't be made outside the gate", forged)
unsendable = G.encode(G.from_mask(Image.new("RGB", (64, 48), (9, 9, 9)), (0, 0), False))
check("a look that may not be sent gives no picture at all", unsendable is None)

# ============ Groq off, or no vision model
fresh(groq="")
ask("vision", "what is this")
check("no Groq key: Gemini only, no HTTP", SENT == [] and len(GEM) == 1)
fresh(vision="")
ask("vision", "what is this")
check("empty GROQ_VISION_MODEL: no picture goes to Groq", [b for b in groq_sent() if has_image(b)] == [] and len(GEM) == 1,
      (len(groq_sent()), len(GEM)))
fresh(gemini="")
shown = ask("vision", "what is this")
check("no Gemini key: Groq alone answers the picture", len(groq_sent()) == 1 and has_image(groq_sent()[0])
      and "groq hi" in shown, shown[:60])

# ============ OpenRouter stays off
fresh(openrouter=OR_KEY, say=lambda body: TAG)
ask("vision", "where is save")
ask("writing", "write a note")
check("OpenRouter key set: not one request goes to it (picture or text)",
      all("openrouter" not in host for host, _ in SENT) and [n for n, _ in sm._text_providers] == ["groq"],
      [n for n, _ in sm._text_providers])

# ============ small screenshot calls and Act mode stay on Gemini
fresh()
small = GeminiRequest(user_prompt=G.user_words("is this a text box"), images=[LabeledImage(SHOT, G.fixed("zoom"))])
async def small_call():
    return await sm._door.generate_text(small, G.plain_system_prompt("check"), "m-fast", thinking_level="low")
out = loop.run_until_complete(small_call())
check("a small screenshot check (the where-to-type and Act checks use this call) goes to Gemini only",
      out == "ok" and GEM_TEXT == [("m-fast", 1)] and SENT == [], (GEM_TEXT, len(SENT)))
async def small_via_groq():
    return await sm._door.generate_text(small, G.plain_system_prompt("check"), "m-fast", thinking_level="low",
                                        provider="groq")
try:
    loop.run_until_complete(small_via_groq()); small_refused = False
except PE.ImagesNotAllowed:
    small_refused = True
except Exception as exc:  # noqa: BLE001
    small_refused = type(exc).__name__
check("even if a caller named Groq for a small check, the Groq client refuses the picture and sends nothing",
      small_refused is True and SENT == [], (small_refused, len(SENT)))
users = []
src = pathlib.Path(st.__file__).parent
for path in src.rglob("*.py"):
    text = path.read_text()
    if "generate_text(" in text and 'provider="groq"' in text and path.name not in ("door.py",):
        users.append(path.relative_to(src).as_posix())
check("no code in clicky/ asks Groq for a small check", users == [], users)
only = sorted(path.relative_to(src).as_posix() for path in src.rglob("*.py")
              if "TAKES_IMAGES = True" in path.read_text() and "providers/groq.py" in path.as_posix())
check("only the Groq client file declares its pictures on", only == ["llm/providers/groq.py"], only)

loop.run_until_complete(sm.aclose())
print(f"{sum(PASS)}/{len(PASS)} passed")
