"""The pointer rule, the square padding, the cut-off message and the history (plan-providers section 6,
commit 1).

The real gate, door, Groq client and state machine (offscreen) over fake HTTP and a fake Gemini: no key, no
network, no real screen, no typing. Groq pictures are switched on in a test subclass only."""
import ast, asyncio, base64, io, json, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
for name in ("TAVILY_API_KEY", "OPENROUTER_API_KEY"):
    os.environ[name] = ""
os.environ["GEMINI_API_KEY"] = os.environ["GROQ_API_KEY"] = "fake"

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
from clicky.llm.gemini import ConversationTurn, GeminiReply, GeminiRequest, LabeledImage, UnsealedRequest, types
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.point_parser import parse_point_tag
from clicky.llm.prefixes import AskOptions
from clicky.llm.providers import groq as GQ
from clicky.llm.providers.chain import ChainRouter, slot
from clicky.llm.providers.cooldown import Cooldowns
from clicky.privacy import gate as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

settings.answer_shapes_on = False
settings.tavily_api_key = ""
KEY = "gsk_" + "Q" * 40
MODEL = GQ.POINT_MODEL
WIDE = frozenset({(1280, 720), (1600, 900)})
SPD = G.plain_system_prompt("you are clicky.")
BOX = (100, 100, 500, 300)  # blacked out before the picture was cleared

def cleared(w, h):
    image = Image.new("RGB", (w, h), (200, 200, 200))
    ImageDraw.Draw(image).rectangle(BOX, fill=(0, 0, 0))
    return G.encode(G.from_mask(image, (0, 0), True))

def opened(data): return Image.open(io.BytesIO(bytes(data))).convert("RGB")
def darkest_to_lightest(image, box): return max(high for _, high in image.crop(box).getextrema())

# ============ pad_square
wide = cleared(1600, 900)
padded, scale = G.pad_square(wide, WIDE)
square = opened(padded)
check("pad: a cleared 1600x900 becomes a cleared 1600x1600", type(padded) is G.ClearedImage and square.size == (1600, 1600))
check("pad: the scale maps the square back", abs(scale - 16 / 9) < 1e-9, scale)
check("pad: the picture stays top left", abs(square.getpixel((1000, 500))[0] - 200) < 8, square.getpixel((1000, 500)))
check("pad: black below", darkest_to_lightest(square, (0, 908, 1600, 1600)) < 10)
check("pad: the blacked-out area is still black",
      darkest_to_lightest(square, (BOX[0] + 8, BOX[1] + 8, BOX[2] - 8, BOX[3] - 8)) < 10)

def refused(value):
    try:
        G.pad_square(value, WIDE)
    except G.Refused:
        return True
    return False

check("pad refuses plain bytes", refused(b"\xff\xd8 not a picture"))
check("pad refuses a copy of the bytes", refused(bytes(wide)))
check("pad refuses a PIL image", refused(opened(wide)))
forged = bytes.__new__(G.ClearedImage, bytes(wide) + b"x")  # made around the key: its digest isn't known
forged.width, forged.height = 1600, 900
check("pad refuses a cleared image made around the key", refused(forged))
lied = cleared(1000, 1000); lied.width, lied.height = 1600, 900
check("pad reads the size from the JPEG, not the attributes", G.pad_square(lied, WIDE) is None)
real = cleared(1280, 720); real.width, real.height = 5, 5
check("pad: wrong attributes on a trusted picture change nothing", opened(G.pad_square(real, WIDE)[0]).size == (1280, 1280))
check("pad: a size not asked for gives None", G.pad_square(wide, frozenset({(1280, 720)})) is None)
check("pad: tall and square give None even if listed",
      G.pad_square(cleared(720, 1280), frozenset({(720, 1280)})) is None
      and G.pad_square(cleared(900, 900), frozenset({(900, 900)})) is None)

# ============ the Groq client
check("shipped: no size is trusted", GQ.TRUSTED_SIZES == frozenset())
check("shipped: Groq pictures are on (4b), with no size trusted", GQ.GroqClient.TAKES_IMAGES is True)

SENT = []
SAY = {"text": "it is here [POINT:500,281:save]", "finish": "stop"}
def handler(r):
    SENT.append(json.loads(r.content))
    chunk = {"choices": [{"delta": {"content": SAY["text"]}, "finish_reason": SAY["finish"]}]}
    return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

class Seeing(GQ.GroqClient):
    TAKES_IMAGES = True  # only in this test

def groq(cls=Seeing):
    return cls(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

def request(*images):
    req = GeminiRequest(user_prompt=G.user_words("point at save"))
    req.images = [LabeledImage(data, G.fixed("screen1")) for data in images]
    return req

def stream(client, req, model=MODEL):
    door = D.Door(provider=lambda: None, providers=lambda: [("groq", client)])
    async def go():
        return [r async for r in door.stream_response(req, SPD, model, "low", provider="groq")]
    return loop.run_until_complete(go())[-1]

def pictures():
    content = SENT[-1]["messages"][-1]["content"]
    return [base64.b64decode(p["image_url"]["url"].split(",", 1)[1]) for p in content if p["type"] == "image_url"]

reply = stream(groq(), request(wide))
check("empty list: sent as it is, no scale", pictures() == [bytes(wide)] and reply.point_y_scale is None)

GQ.TRUSTED_SIZES = WIDE
client = groq()
req = request(wide)
reply = stream(client, req)
check("trusted size: sent padded, with a scale",
      opened(pictures()[0]).size == (1600, 1600) and abs(reply.point_y_scale - 16 / 9) < 1e-9)
check("the request itself is unchanged", len(req.images) == 1 and req.images[0].data is wide)
other = cleared(1366, 768)
reply = stream(client, request(other))
check("per request: the same client, next another size: no scale", reply.point_y_scale is None and pictures() == [bytes(other)])
reply = stream(client, request(wide, wide))
check("two pictures: sent as they are, no scale", reply.point_y_scale is None and pictures() == [bytes(wide)] * 2)
for size in ((900, 1600), (900, 900)):
    shot = cleared(*size)
    reply = stream(client, request(shot))
    check(f"{size[0]}x{size[1]}: sent as it is, no scale", reply.point_y_scale is None and pictures() == [bytes(shot)])
reply = stream(client, request(wide), model="another/model")
check("another model: sent as it is, no scale", reply.point_y_scale is None and pictures() == [bytes(wide)])
before = len(SENT)
try:
    loop.run_until_complete(groq().stream_response(request(wide), SPD, MODEL, "low").__anext__())
    unsealed = False
except UnsealedRequest:
    unsealed = True
check("an unsealed request is still refused, nothing sent", unsealed and len(SENT) == before)

check("cap: a Groq picture reply says 2048", stream(client, request(wide)).max_output_tokens == GQ.IMAGE_MAX_TOKENS == 2048)
check("cap: a Groq text reply says 4096", stream(groq(GQ.GroqClient), request()).max_output_tokens == 4096)
GQ.TRUSTED_SIZES = frozenset()

# ============ only groq.py may name pad_square (the no-bypass scan checks it too)
root = pathlib.Path(sys.argv[1]) / "clicky"
users = set()
for path in root.rglob("*.py"):
    for node in ast.walk(ast.parse(path.read_text())):
        named = (isinstance(node, ast.Attribute) and node.attr == "pad_square"
                 or isinstance(node, ast.Name) and node.id == "pad_square"
                 or isinstance(node, ast.alias) and node.name == "pad_square"
                 or isinstance(node, ast.Constant) and node.value == "pad_square")
        if named:
            users.add(path.relative_to(root).as_posix())
check("only the Groq client names pad_square", users == {"llm/providers/groq.py"}, sorted(users))

# ============ the cut-off message
def answered(provider, text="", cap=None, scale=None, finish=types.FinishReason.STOP):
    made = GeminiReply(text=text, finish_reason=finish, max_output_tokens=cap, point_y_scale=scale)
    return RoutedAnswer(reply=made, choice=ModelChoice("fast", "m-1", "low", 1.0), provider=provider)

settings.max_tokens = 7777
for label, provider, cap, want in (("Groq picture", "groq", 2048, "2048"), ("Groq text", "groq", 4096, "4096"),
                                   ("Gemini", "", None, "7777"), ("Gemini in the chain", "gemini", None, "7777")):
    cut = answered(provider, "half", cap, finish=types.FinishReason.MAX_TOKENS)
    bubble = st._final_bubble_text(cut, parse_point_tag("half"))
    draft = st._final_draft_text(cut, "half")
    check(f"cut off, {label}: answer and draft name {want}",
          f"{want}-token" in bubble and f"{want}-token" in draft, bubble)

# ============ the app: pointer and history
ov = Overlay(); sm = st.CompanionStateMachine(ov)
FLOWN = []
ov.show_cursor_at = lambda x, y: None
ov.fly_cursor_to = lambda x, y: FLOWN.append((x, y))
MONITOR = MonitorInfo(1, 0, 0, 1920, 1080)
SCREEN = CapturedScreen(MONITOR, wide, 1600, 900, True)

def point(provider, tag, scale=None):
    FLOWN.clear()
    sm._point_cursor(parse_point_tag(tag), [SCREEN], 1, answered(provider, tag, scale=scale))
    return FLOWN[-1] if FLOWN else None

def spot(x, y): return SCREEN.global_point_from_normalized(x, y)

for provider in ("", "gemini"):
    check(f"pointer, {provider!r}: as before", point(provider, "x [POINT:500,500:a]") == spot(500, 500))
    check(f"pointer, {provider!r}: past 1000 is still clamped", point(provider, "x [POINT:1200,1200:a]") == spot(1000, 1000))
check("pointer, Groq without a scale: no flight", point("groq", "x [POINT:500,281:a]") is None)
check("pointer, Groq with a scale: mapped back", point("groq", "x [POINT:500,281:a]", 16 / 9) == spot(500, 500))
check("pointer, Groq: a point in the black doesn't fly", point("groq", "x [POINT:500,600:a]", 16 / 9) is None)
check("pointer, Groq: x past 1000 doesn't fly", point("groq", "x [POINT:1001,100:a]", 16 / 9) is None)
check("pointer, unknown provider: no flight", point("someone", "x [POINT:500,500:a]") is None)

GEM = []
class FakeGemini:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    def __init__(self, *a, **k): pass
    async def stream_response(self, request, system_prompt, model, thinking_level):
        GEM.append([bytes(i.data) for i in request.images])
        yield GeminiReply(text="there [POINT:500,500:save]", finish_reason=types.FinishReason.STOP)
    async def generate_text(self, *a, **k): return ""
    async def aclose(self): pass

# a Gemini answer through the chain (Groq set up, but a test subclass takes no picture here, as before 4b)
class NoPictures(GQ.GroqClient):
    TAKES_IMAGES = False  # only in this test
door = D.Door(provider=lambda: FakeGemini(), providers=lambda: [("groq", groq(NoPictures))])
chain = ChainRouter([slot("groq", MODEL, MODEL), slot("gemini", "g-fast", "g-strong")], door.stream_response,
                    door.names, door.takes_images, Cooldowns(None))
async def through_chain():
    checked, system = G.check_request(request(wide), SPD)
    G.seal(checked, system)
    return await chain.answer(checked, system, lambda t: None, lambda s: None)
got = loop.run_until_complete(through_chain())
FLOWN.clear()
sm._point_cursor(parse_point_tag(got.reply.text), [SCREEN], 1, got)
check("a chain-answered Gemini still points", got.provider == "gemini" and FLOWN == [spot(500, 500)], (got.provider, FLOWN))
check("Gemini gets the unpadded picture", GEM[-1] == [bytes(wide)])

# history: the whole vision path with a router that answers as the named provider
class Router:
    provider = ""
    async def answer(self, request, system_prompt, on_text, on_status, **kwargs):
        reply = GeminiReply(text="press save [POINT:500,281:save]", finish_reason=types.FinishReason.STOP)
        on_text(reply.text)
        return RoutedAnswer(reply=reply, choice=ModelChoice("fast", "m-1", "low", 1.0), provider=self.provider)

router = Router()
st.cleared_screens = lambda idx: [SCREEN]
st.active_window_target = lambda *a, **k: None
st.GeminiClient = FakeGemini
settings.gemini_api_key, settings.groq_api_key = "AIza" + "S" * 35, ""
sm._ensure_clients()
sm._router = router

def ask(provider):
    router.provider = provider
    sm._memory.clear()
    sm._persisted.agent_mode = "vision"
    async def go():
        ov.prompt_submitted.emit("where is save", None, AskOptions())
        if sm._current_task is not None:
            await asyncio.gather(sm._current_task, return_exceptions=True)
        await asyncio.sleep(0.2)
    loop.run_until_complete(go()); app.processEvents()
    return sm._memory.recent[-1] if sm._memory.recent else ConversationTurn("", "")

turn = ask("groq")
check("history, Groq answer: no tag", str(turn.assistant_text) == "press save", repr(str(turn.assistant_text)))
check("history, Groq answer: still gate text the door accepts", type(turn.assistant_text) is G.ModelText
      and G.from_this_session(turn.assistant_text), type(turn.assistant_text).__name__)
turn = ask("")
check("history, Gemini answer: unchanged", str(turn.assistant_text) == "press save [POINT:500,281:save]",
      repr(str(turn.assistant_text)))

loop.run_until_complete(sm.aclose())
print(f"{sum(PASS)}/{len(PASS)} passed")
