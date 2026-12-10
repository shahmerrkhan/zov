"""The screen privacy check and Groq pictures together, with `one_picture` off and on.

The real state machine and overlay (offscreen), the real look (`capture.look`, its mask and its OCR rules), gate,
door, routers and Groq client. Only the screen, the window list, the OCR text reader, Gemini and the HTTP
transport are fake: no key, no network, no real screen, no typing. Shows, for both settings, that
- a Vision question and a Write draft send Groq and Gemini the same bytes, the ones the look cleared, with the
  private parts black,
- a screen that couldn't be checked puts no picture in any request,
- a Groq answer with a [POINT] tag never moves the pointer, as the first try and as the strong button's backup,
- `one_picture` is off by default."""
import asyncio, base64, io, json, os, sys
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
from clicky.acting import windows as win
from clicky.config import Settings, settings
from clicky.llm.gemini import GeminiReply, types
from clicky.llm.prefixes import AskOptions
from clicky.privacy import capture as C, ocr as O
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

check("one_picture is off by default", Settings(_env_file=None).one_picture is False)
settings.answer_shapes_on = False
settings.tavily_api_key = ""
GROQ_KEY, GEM_KEY = "gsk_" + "Q" * 40, "AIza" + "S" * 35

# ============ the made-up desktop: each grey value stands for one line of text
W, H = 400, 600
MON = [MonitorInfo(1, 0, 0, W, H)]
TEXT = {40: ("Enter value", 1, 1), 41: ("••••••••", 13, 1), 42: ("Weather today", 2, 1)}
OCR = {"fail": False, "calls": 0}

def fake_read(sheet, lang, psm, deadline):
    OCR["calls"] += 1
    if OCR["fail"]:
        raise O.OcrError("tesseract can't run")
    grey = sheet.convert("L")
    words = []
    for code, (text, block, line) in TEXT.items():
        box = grey.point(lambda v, c=code: 255 if v == c else 0).getbbox()
        if box:
            x0, y0, x1, y1 = box
            words.append(O.Word(text, (x0, y0, x1 - x0, y1 - y0), 95.0, (block, 1, line)))
    return words
O.read = fake_read

def put(img, code, x, y, w=120, h=14):
    d = ImageDraw.Draw(img)
    d.rectangle((x, y, x + w - 1, y + h - 1), outline=(code, code, code))
    return (x, y, w, h)

DESK = Image.new("RGB", (W, H), "white")
put(DESK, 40, 20, 100)
DOTS = put(DESK, 41, 20, 116)  # password dots under a label: the OCR rules black them
PLAIN = put(DESK, 42, 20, 250)
OWN = (200, 400, 150, 100)  # Zov's own window: always black
ImageDraw.Draw(DESK).rectangle((220, 420, 330, 480), fill=(200, 30, 30))  # something inside it
def xwindow(frame, box, title, pid):
    return win.XWindow(frame_id=frame, client_id=frame + 1, viewable=True, x=box[0], y=box[1], width=box[2],
                       height=box[3], depth=24, pid=pid, app_class="app", title=title, workspace=0,
                       types=("_NET_WM_WINDOW_TYPE_NORMAL",), extents=(0, 0, 0, 0))

# bottom to top: two ordinary windows that cover the screen (the old look blacks what no window covers, and the whole
# window that holds a private finding), then Zov's own on top
TREE = (xwindow(10, (0, 0, W, 200), "Notes", 1111), xwindow(30, (0, 200, W, H - 200), "Weather", 2222),
        xwindow(50, OWN, "Zov", os.getpid()))

async def no_helper(pid): return None
REAL_SOURCES = C.Sources
C.Sources = lambda: REAL_SOURCES(
    monitors=lambda: MON, open_display=lambda: None, tree=lambda d: TREE, owner=lambda d: None,
    active=lambda: None, helper=no_helper, grab=lambda x, y, w, h: DESK.copy(), pixels=lambda *a, **k: None)

# ============ the providers
GEM = []  # (model, [picture bytes]) per Gemini stream call
GEM_MODE = {"say": "gemini hi", "fail_model": None}
class FakeGemini:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    def __init__(self, api_key, max_tokens=8192): pass
    async def stream_response(self, request, system_prompt, model, thinking_level):
        GEM.append((model, [bytes(i.data) for i in request.images]))
        if model == GEM_MODE["fail_model"]:
            raise RuntimeError("busy")
        yield GeminiReply(text=GEM_MODE["say"], finish_reason=types.FinishReason.STOP)
    async def generate_text(self, *a, **k): return "ok"
    async def warm_up(self, model): return True
    async def aclose(self): pass
st.GeminiClient = FakeGemini

SENT = []  # Groq request bodies
MODE = {"status": 200, "say": lambda body: "groq hi"}
def handler(request):
    body = json.loads(request.content)
    SENT.append(body)
    if MODE["status"] != 200:
        return httpx.Response(MODE["status"], json={"error": {"code": MODE["status"]}})
    chunk = {"choices": [{"delta": {"content": MODE["say"](body)}, "finish_reason": "stop"}]}
    return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

def pictures(body):
    out = []
    for m in body["messages"]:
        if isinstance(m["content"], list):
            out += [base64.b64decode(p["image_url"]["url"].split(",", 1)[1]) for p in m["content"]
                    if p.get("type") == "image_url"]
    return out

def opened(data): return Image.open(io.BytesIO(bytes(data))).convert("RGB")
def inner(box): return (box[0] + 2, box[1] + 2, box[0] + box[2] - 2, box[1] + box[3] - 2)
def is_black(img, box): return max(hi for _, hi in img.crop(inner(box)).getextrema()) < 40
def has_light(img, box): return max(hi for _, hi in img.crop(inner(box)).getextrema()) > 150

ov = Overlay(); sm = st.CompanionStateMachine(ov)
BUBBLE, FLOWN = [], []
real_update = ov.update_bubble_text
ov.update_bubble_text = lambda text: (BUBBLE.append(str(text)), real_update(text))
ov.show_cursor_at = lambda x, y: None
ov.fly_cursor_to = lambda x, y: FLOWN.append((x, y))
st.active_window_target = lambda *a, **k: None

def fresh(groq_say=None, status=200):
    settings.gemini_api_key, settings.groq_api_key, settings.openrouter_api_key = GEM_KEY, GROQ_KEY, ""
    sm._router = None; sm._gemini = None; sm._text_providers = []
    sm._usage.set_provider_cooldowns({})
    O.clear_cache()
    GEM.clear(); SENT.clear(); BUBBLE.clear(); FLOWN.clear()
    GEM_MODE.update(say="gemini hi", fail_model=None)
    MODE["status"], MODE["say"] = status, groq_say or (lambda body: "groq hi")
    sm._ensure_clients()
    for _, client in sm._text_providers:
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))

class Typer:
    async def type_text(self, *a, **k): pass
    async def aclose(self): pass

def ask(mode, text, strong=False):
    sm._persisted.agent_mode = mode; sm._writing_target = None; sm._typer = Typer(); sm._web_search = None
    sm._memory.clear()
    async def go():
        ov.prompt_submitted.emit(text, None, AskOptions(strong=strong))
        if sm._current_task is not None:
            await asyncio.gather(sm._current_task, return_exceptions=True)
        await asyncio.sleep(0.2)
    loop.run_until_complete(go()); app.processEvents()
    return BUBBLE[-1] if BUBBLE else ""

def groq_pictures(): return [p for body in SENT for p in pictures(body)]
def gemini_pictures(): return [p for _, images in GEM for p in images]

TAG = "it is here [POINT:500,281:save]"
for one in (False, True):
    settings.one_picture = one
    label = "one_picture " + ("on" if one else "off")
    OCR["fail"] = False

    # Groq fails, so the same question reaches Gemini: compare what each was sent
    fresh(status=503)
    ask("vision", "what is this")
    got, backup = groq_pictures(), gemini_pictures()
    check(f"{label}, vision: Groq and Gemini get the same single picture",
          len(got) == 1 and got == backup, (len(got), len(backup)))
    if got:
        picture = opened(got[0])
        check(f"{label}, vision: the password dots and Zov's own window are black",
              is_black(picture, DOTS) and is_black(picture, OWN))
        check(f"{label}, vision: the rest of the screen is still there",
              picture.size == (W, H) and has_light(picture, PLAIN) and not is_black(picture, (0, 0, W, H)))
        check(f"{label}, vision: it is not the raw grab", picture.tobytes() != DESK.tobytes())

    fresh(groq_say=lambda body: "Hello." if pictures(body) else "[NEED_SCREEN]")
    ask("writing", "write a thank you note")
    got = groq_pictures()
    check(f"{label}, write: Groq gets one blacked-out picture",
          len(got) == 1 and is_black(opened(got[0]), DOTS) and is_black(opened(got[0]), OWN), len(got))

    # the screen couldn't be checked
    OCR["fail"] = True
    for mode, say in (("vision", None), ("writing", lambda body: "[NEED_SCREEN]")):
        fresh(groq_say=say)
        OCR["calls"] = 0
        ask(mode, "what is this")
        check(f"{label}, {mode}, failed check: no request holds a picture",
              OCR["calls"] > 0 and (SENT or GEM) and groq_pictures() == [] and gemini_pictures() == [],
              (OCR["calls"], len(SENT), len(GEM), len(groq_pictures()), len(gemini_pictures())))
    OCR["fail"] = False

    # the pointer
    fresh(groq_say=lambda body: TAG)
    shown = ask("vision", "where is save")
    check(f"{label}, pointer: a Groq first-try answer never flies",
          len(groq_pictures()) == 1 and FLOWN == [] and "it is here" in shown and not GEM, (FLOWN, shown[:60]))
    fresh(groq_say=lambda body: TAG)
    GEM_MODE["fail_model"] = settings.gemini_model
    shown = ask("vision", "where is save", strong=True)
    check(f"{label}, pointer: strong fails, Groq answers as the backup and never flies",
          [m for m, _ in GEM] == [settings.gemini_model] and len(groq_pictures()) == 1 and FLOWN == []
          and "it is here" in shown, ([m for m, _ in GEM], len(groq_pictures()), FLOWN, shown[:60]))
    fresh(status=503); GEM_MODE["say"] = TAG
    ask("vision", "where is save")
    check(f"{label}, pointer: the same tag from Gemini still flies", len(FLOWN) == 1, FLOWN)

loop.run_until_complete(sm.aclose())
print(f"{sum(PASS)}/{len(PASS)} passed")
