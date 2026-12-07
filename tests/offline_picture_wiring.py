"""Screenshots through the provider wiring (plan-providers section 6, commit 3: wiring.py, chain.py).

Fake keys, a fake HTTP transport for Groq, a fake Gemini client: no key, no network, no real screen. Groq
pictures are OFF in the app; here the client class is switched on for the test only. Shows that
- with pictures off the routing is today's: no HTTP call, today's router gets no backup,
- on: a normal screenshot gets one Groq try (picture model) then Gemini, with the reason in the footer;
  strong runs strong, Groq backup, fast,
- skips (cooling, empty vision model, more than 3 pictures) send nothing to Groq,
- the picture entry ("groq-pictures") and the text entry ("groq") are separate and both survive a reload,
- with no Gemini key Groq is the only answer, with a plain error when it fails or is cooling,
- text routing and small screenshot calls (generate_text) are unchanged."""
import asyncio, json, logging, os, sys, tempfile, types as T
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="pic-wiring-")
import httpx
from google.genai import errors as genai_errors
from PIL import Image
from clicky.llm import door as D
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage
from clicky.llm.model_router import ModelChoice, ModelRouter, RouterError
from clicky.llm.providers import chain as CH, wiring as W
from clicky.llm.providers.cooldown import Cooldowns
from clicky.llm.providers.groq import GroqClient
from clicky.privacy import gate as G
from clicky.usage_store import UsageTracker

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def run(coro): return asyncio.run(coro)

class Grab(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, r): self.lines.append(r.getMessage())
grab = Grab()
logging.getLogger().addHandler(grab)
logging.getLogger().setLevel(logging.DEBUG)

GQ = "gsk_" + "Q" * 40

def cfg(**over):
    base = dict(groq_api_key=GQ, groq_fast_model="g-fast", groq_model="g-strong", groq_fast_thinking_level="low",
                groq_thinking_level="medium", groq_vision_model="g-vision", openrouter_api_key="",
                openrouter_model="", gemini_fast_model="m-fast", gemini_model="m-strong",
                gemini_fast_thinking_level="medium", gemini_thinking_level="medium")
    base.update(over)
    return T.SimpleNamespace(**base)

SPD = G.plain_system_prompt("you are clicky.")
PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)

def req(n=1):
    return GeminiRequest(user_prompt=G.prompt(G.user_words("what is this")),
                         images=[LabeledImage(G.encode(PX), G.fixed(f"screen{i}")) for i in range(n)])

def busy(): return genai_errors.APIError(503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "m"}})

sent, groq_status = [], {"code": 200}
def handler(request):
    body = json.loads(request.content)
    sent.append(body)
    if groq_status["code"] != 200:
        return httpx.Response(groq_status["code"], json={"error": {"code": groq_status["code"]}})
    chunk = 'data: {"choices":[{"delta":{"content":"groq hi"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
    return httpx.Response(200, text=chunk)

class Gem:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    def __init__(self, fail=()): self.fail, self.got, self.texts = set(fail), [], []
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.got.append(model)
        if model in self.fail:
            raise busy()
        yield GeminiReply(text="gemini hi")
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.texts.append((model, len(request.images)))
        return "ok"

class Spy:
    """Stands in for today's router: records the keywords it gets."""
    def __init__(self): self.kw = []
    async def answer(self, request, system_prompt, **kw):
        self.kw.append(kw)
        return T.SimpleNamespace(reply=None, tries=1, first_failure_reason=None)

def built(gem=None, today="real", pictures=True, settings=None, usage=None):
    """(door, router, usage). Groq's picture switch is set per call; the client class is restored by `off()`."""
    GroqClient.TAKES_IMAGES = pictures
    settings = settings or cfg()
    usage = usage or UsageTracker()
    if usage.provider_cooldowns() and usage is not None and not getattr(usage, "_keep", False):
        usage.set_provider_cooldowns({})
    providers = W.text_providers(settings, usage)
    for _, client in providers:
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    holder = {}
    door = D.Door(lambda: gem, router=lambda: holder["router"], providers=lambda: providers)
    if today == "real":
        today = None if gem is None else ModelRouter(
            client=door, fast=ModelChoice("fast", "m-fast", "medium", 5.0),
            strong=ModelChoice("strong", "m-strong", "medium", 5.0), strong_on_request_timeout_s=5.0,
            limits=usage, rounds=1, round_pause_s=0.0, retry_wait_s=0.0, strong_cap_s=15.0)
    holder["router"] = W.build_router(settings, door, usage, today, providers)
    return door, holder["router"], usage

def ask(door, request, **kw):
    kw.setdefault("on_text", lambda t: None)
    kw.setdefault("on_status", lambda t: None)
    try:
        return run(door.answer(request, SPD, **kw))
    except Exception as exc:  # noqa: BLE001
        return exc

def models(): return [b["model"] for b in sent]
def has_image(b): return any(isinstance(m["content"], list) and any(p.get("type") == "image_url" for p in m["content"])
                             for m in b["messages"])
def cool(router, key): return router.chain._cooldowns.is_cooling(key)

# ---- pictures off: today's routing, nothing to Groq
spy = Spy()
door, router, usage = built(Gem(), today=spy, pictures=False)
ask(door, req())
ask(door, req(), prefer_strong=True)
check("off: today's router gets the request as before, no backup", len(spy.kw) == 2
      and all("backup" not in k for k in spy.kw) and sent == [])
gem = Gem()
door, router, usage = built(gem, pictures=False)
out = ask(door, req())
check("off: a screenshot is answered by gemini's fast model, no HTTP call",
      out.reply.text == "gemini hi" and gem.got == ["m-fast"] and sent == [] and out.provider == "")

# ---- on, normal request
sent.clear(); gem = Gem()
door, router, usage = built(gem)
out = ask(door, req())
check("on: a normal screenshot gets one Groq try with the picture model and the picture",
      out.reply.text == "groq hi" and out.provider == "groq" and models() == ["g-vision"] and has_image(sent[0])
      and gem.got == [])
sent.clear(); gem = Gem(); groq_status["code"] = 503
door, router, usage = built(gem)
out = ask(door, req())
check("on: a failed Groq try falls to gemini, once, and the footer says why",
      out.reply.text == "gemini hi" and models() == ["g-vision"] and gem.got == ["m-fast"]
      and out.first_failure_reason and out.first_failure_reason.startswith("groq") and out.tries == 2,
      out.first_failure_reason)
check("on: the failure is kept under groq-pictures only", cool(router, "groq-pictures") and not cool(router, "groq"))
sent.clear(); before = len(gem.got)
out = ask(door, req())
check("pictures cooling: no normal Groq try", out.reply.text == "gemini hi" and sent == []
      and gem.got[before:] == ["m-fast"])
groq_status["code"] = 200
sent.clear()
out = ask(door, T.SimpleNamespace() if False else GeminiRequest(user_prompt=G.prompt(G.user_words("hi"))))
check("a picture failure leaves text Groq usable", out.reply.text == "groq hi" and models() == ["g-fast"])

# ---- on, strong
sent.clear(); gem = Gem(fail={"m-strong"})
door, router, usage = built(gem)
out = ask(door, req(), prefer_strong=True)
check("strong: gemini strong, then Groq as the backup (picture model), fast not needed",
      out.provider == "groq" and gem.got[0] == "m-strong" and models() == ["g-vision"] and "m-fast" not in gem.got)
check("strong: a backup success leaves no picture entry", not cool(router, "groq-pictures"))
sent.clear(); gem = Gem(fail={"m-strong"}); groq_status["code"] = 503
door, router, usage = built(gem)
out = ask(door, req(), prefer_strong=True)
check("strong: a failed backup goes on to gemini fast and creates the picture entry",
      out.reply.text == "gemini hi" and gem.got[-1] == "m-fast" and cool(router, "groq-pictures")
      and not cool(router, "groq"))
sent.clear(); before = len(gem.got)
out = ask(door, req(), prefer_strong=True)
check("strong, pictures cooling: no backup, strong then fast", sent == [] and gem.got[before:][-1] == "m-fast" and "g-vision" not in models()
      and out.reply.text == "gemini hi")
groq_status["code"] = 200
bk = router.chain.picture_backup()
bk.report(None)
check("a backup's success report clears the entry", not cool(router, "groq-pictures"))

# ---- skips
sent.clear(); gem = Gem()
door, router, usage = built(gem, settings=cfg(groq_vision_model=""))
ask(door, req()); ask(door, req(), prefer_strong=True)
check("empty GROQ_VISION_MODEL: no try, no backup", sent == [] and gem.got == ["m-fast", "m-strong"])
sent.clear(); gem = Gem(fail={"m-strong"})
door, router, usage = built(gem)
ask(door, req(4)); ask(door, req(4), prefer_strong=True)
check("more than 3 pictures: no try, no backup", sent == [])
ask(door, req(3))
check("exactly 3 pictures: tried", models() == ["g-vision"])

# ---- the two entries survive a reload
usage = UsageTracker()
usage.set_provider_cooldowns({})
sent.clear(); groq_status["code"] = 503
door, router, usage = built(Gem(), usage=usage)
ask(door, req())
ask(door, GeminiRequest(user_prompt=G.prompt(G.user_words("hi"))))
check("both entries exist before the reload", cool(router, "groq-pictures") and cool(router, "groq"))
again = Cooldowns(UsageTracker())
check("both entries survive a reload through a new UsageTracker and Cooldowns",
      again.is_cooling("groq-pictures") and again.is_cooling("groq"))
groq_status["code"] = 200
door, router, usage = built(Gem(), usage=again._store)
usage.set_provider_cooldowns({"groq": {"kind": "busy", "until": 9e18}})
router.chain._cooldowns = Cooldowns(usage)
sent.clear()
ask(door, req())
check("a text failure leaves Groq pictures usable", models() == ["g-vision"])

# ---- no Gemini key
sent.clear(); groq_status["code"] = 200
door, router, usage = built(None)
out = ask(door, req())
check("no gemini: Groq alone answers a screenshot", getattr(out.reply, "text", "") == "groq hi" and models() == ["g-vision"])
sent.clear(); groq_status["code"] = 503
door, router, usage = built(None)
out = ask(door, req(), prefer_strong=True)
check("no gemini: a Groq failure is a plain error naming groq", isinstance(out, RouterError) and "groq" in str(out), str(out))
sent.clear()
out = ask(door, req())
check("no gemini: while cooling, a plain error and nothing sent", isinstance(out, RouterError) and sent == []
      and "resting" in str(out), str(out))
sent.clear()
door, router, usage = built(None, pictures=False)
out = ask(door, req())
check("no gemini, pictures off: the key error, nothing sent", isinstance(out, RouterError) and "GEMINI_API_KEY" in str(out)
      and sent == [])

# ---- the caps
seen = []
orig = CH.ChainRouter.picture_try
async def spy_try(self, request, system_prompt, on_text, cap_s=CH.PICTURE_CAP_S):
    seen.append(cap_s)
    return await orig(self, request, system_prompt, on_text, cap_s)
CH.ChainRouter.picture_try = spy_try
groq_status["code"] = 200
door, router, usage = built(None)
ask(door, req()); ask(door, req(), prefer_strong=True)
CH.ChainRouter.picture_try = orig
check("caps: 3 s normal, 10 s strong with no gemini", seen == [3.0, 10.0], seen)
check("the backup's wait is 10 s", router.chain.picture_backup().choice.first_word_timeout_s == 10.0)

# ---- a refusal of the request itself stops everything
async def refuse(self, request, system_prompt, model, thinking_level):
    raise G.Refused("x")
    yield
real_stream = GroqClient.stream_response
GroqClient.stream_response = refuse
gem = Gem()
door, router, usage = built(gem)
out = ask(door, req())
GroqClient.stream_response = real_stream
check("gate.Refused stops everything: gemini is not asked", isinstance(out, G.Refused) and gem.got == [])

# ---- text and small calls unchanged
sent.clear(); gem = Gem(); groq_status["code"] = 200
door, router, usage = built(gem)
out = ask(door, GeminiRequest(user_prompt=G.prompt(G.user_words("hi"))))
check("text routing unchanged: Groq fast model first", out.reply.text == "groq hi" and models() == ["g-fast"])
sent.clear()
run(door.generate_text(req(), SPD, "m-fast", "low"))
check("a small screenshot call reaches gemini only", gem.texts == [("m-fast", 1)] and sent == [])
check("no key in any log line", not any(GQ in line for line in grab.lines), len(grab.lines))
GroqClient.TAKES_IMAGES = False

print(f"{sum(PASS)}/{len(PASS)} passed")
