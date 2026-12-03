"""The wiring of the provider chain (plan-providers step 7, llm/providers/wiring.py).

Fake keys, fake providers and a fake HTTP transport: no key, no network, no screen. Shows that
- only providers with a key and a model are built, in chain order, with the settings' model ids,
- a screenshot goes to today's router only, never to a text-only provider, even when Gemini is missing,
- a text request takes the chain when Groq or OpenRouter is set up, else today's router,
- through the real door and real clients, Groq then OpenRouter are asked, sealed, and no key is logged."""
import asyncio, json, logging, os, sys, types as T
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
import httpx
from PIL import Image
from clicky.llm import door as D
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage
from clicky.llm.model_router import RouterError
from clicky.llm.providers import wiring as W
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

GQ, OR = "gsk_" + "Q" * 40, "sk-or-v1-" + "R" * 40

def cfg(**over):
    base = dict(groq_api_key=GQ, groq_fast_model="g-fast", groq_model="g-strong", groq_fast_thinking_level="low",
                groq_thinking_level="medium", openrouter_api_key=OR, openrouter_model="o-model",
                gemini_fast_model="m-fast", gemini_model="m-strong", gemini_fast_thinking_level="medium",
                gemini_thinking_level="medium")
    base.update(over)
    return T.SimpleNamespace(**base)

def names(**over): return [n for n, _ in W.text_providers(cfg(**over), UsageTracker())]

check("both keys: groq then openrouter", names() == ["groq", "openrouter"])
check("no groq key: openrouter only", names(groq_api_key="") == ["openrouter"])
check("a blank openrouter key: groq only", names(openrouter_api_key="  ") == ["groq"])
check("an empty groq model id leaves groq out", names(groq_model="") == ["openrouter"])
check("an empty openrouter model id leaves it out", names(openrouter_model=" ") == ["groq"])
check("no keys: none", names(groq_api_key="", openrouter_api_key="") == [])
slots = W.chain_slots(cfg())
check("slots: chain order and the settings' models",
      [(s.name, s.fast.model, s.strong.model) for s in slots] ==
      [("groq", "g-fast", "g-strong"), ("openrouter", "o-model", "o-model"), ("gemini", "m-fast", "m-strong")])
check("slots: first-word caps 3 / 5 / 5 s, strong 15 s",
      [s.fast.first_word_timeout_s for s in slots] == [3.0, 5.0, 5.0]
      and {s.strong.first_word_timeout_s for s in slots} == {15.0})

SPD = G.plain_system_prompt("you are clicky.")
PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)

def req(image=False):
    return GeminiRequest(user_prompt=G.prompt(G.user_words("hello")),
                         images=[LabeledImage(G.encode(PX), G.fixed("screen1"))] if image else [])

class Route:
    def __init__(self, tag): self.tag, self.got = tag, []
    async def answer(self, request, system_prompt, **kw):
        self.got.append((request, kw))
        return self.tag

def ask(sw, image):
    try:
        return run(sw.answer(req(image), SPD, on_text=None, on_status=None, prefer_strong=True))
    except RouterError as exc:
        return exc

today, chain = Route("today"), Route("chain")
check("a screenshot takes today's router", ask(W.SwitchRouter(today, chain), True) == "today" and chain.got == [])
check("text takes the chain", ask(W.SwitchRouter(today, chain), False) == "chain" and len(today.got) == 1)
check("the caller's options are passed on", chain.got[0][1]["prefer_strong"] is True)
check("text with no other provider takes today's router", ask(W.SwitchRouter(today, None), False) == "today")
chain = Route("chain")
out = ask(W.SwitchRouter(None, chain), True)
check("a screenshot without gemini: an error naming the key, nothing asked",
      isinstance(out, RouterError) and "GEMINI_API_KEY" in str(out) and chain.got == [])
check("nothing set up: an error", isinstance(ask(W.SwitchRouter(None, None), False), RouterError))

# the real door and the real Groq and OpenRouter clients over a fake transport
sent, status = [], {"groq": 200}
def handler(request):
    who = "groq" if "groq" in request.url.host else "openrouter"
    sent.append((who, request.headers.get("authorization", ""), json.loads(request.content)))
    if status.get(who, 200) != 200:
        return httpx.Response(status[who], json={"error": {"code": status[who]}})
    body = 'data: {"choices":[{"delta":{"content":"' + who + ' hi"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
    return httpx.Response(200, text=body)

class Gem:
    CHECKS_SEAL, TAKES_IMAGES = True, True
    def __init__(self): self.got = []
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.got.append(model)
        yield GeminiReply(text="gemini hi")

def built(today=None, gem=None):
    usage = UsageTracker()
    usage.set_provider_cooldowns({})
    providers = W.text_providers(cfg(), usage)
    for _, client in providers:
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    holder = {}
    door = D.Door(lambda: gem, router=lambda: holder["router"], providers=lambda: providers)
    holder["router"] = W.build_router(cfg(), door, usage, today, providers)
    return door

def through(door, image=False):
    try:
        return run(door.answer(req(image), SPD, on_text=lambda t: None, on_status=lambda t: None))
    except RouterError as exc:
        return exc

out = through(built())
check("door: a text question is answered by groq with its fast model",
      out.reply.text == "groq hi" and [s[0] for s in sent] == ["groq"] and sent[0][2]["model"] == "g-fast")
check("door: the key goes in the header only", sent[0][1] == f"Bearer {GQ}" and GQ not in json.dumps(sent[0][2]))
sent.clear(); status["groq"] = 503
out = through(built())
check("door: a busy groq falls to openrouter, with the deny flag",
      out.reply.text == "openrouter hi" and [s[0] for s in sent] == ["groq", "openrouter"]
      and sent[1][2]["provider"] == {"data_collection": "deny"})
sent.clear(); gem, today = Gem(), Route(T.SimpleNamespace(reply=None))
through(built(today=today, gem=gem), image=True)
check("door: a screenshot reaches today's router only; no HTTP call", len(today.got) == 1 and sent == [])
sent.clear()
out = through(built(), image=True)
check("door: a screenshot without gemini sends nothing", isinstance(out, RouterError) and sent == [])
check("no key in any log line", not any(GQ in line or OR in line for line in grab.lines), len(grab.lines))

print(f"{sum(PASS)}/{len(PASS)} passed")
