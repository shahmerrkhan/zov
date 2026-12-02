"""The provider chain router (plan-providers step 4, llm/providers/chain.py).

Fake providers, a fake clock for the cooldowns, tiny caps for the timing cases: no key, no network, no screen.
Shows that
- the tries go Groq, then OpenRouter, then Gemini, one each, with the approved caps and limits,
- a provider with no key, or cooling down, is skipped without a call,
- a failure (429, 503, empty, error) or a missing first word moves on to the next, with no retry,
- the overall limit stops new tries, and a try it cut short is not held against the provider,
- a screenshot goes only to image-capable providers (through the real door),
- failures are remembered for the cooldown, a success clears it, and no key or text reaches the log."""
import asyncio, logging, os, sys, types as T
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image
from clicky.privacy import gate as G
from clicky.llm import door as D, gemini as GM
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage
from clicky.llm.model_router import RouterError
from clicky.llm.providers import chain as C, errors as E
from clicky.llm.providers.cooldown import Cooldowns

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def run(coro): return asyncio.run(coro)

class Clock:
    def __init__(self, t=1_000_000.0): self.t = t
    def __call__(self): return self.t

class Grab(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, r): self.lines.append(r.getMessage())
grab = Grab()
logging.getLogger("clicky").addHandler(grab)
logging.getLogger("clicky").setLevel(logging.DEBUG)

def http_error(status, headers=None):
    resp = T.SimpleNamespace(status_code=status, headers=headers or {}, text="")
    exc = type("HTTPStatusError", (Exception,), {})("boom")
    exc.response = resp
    return exc

class Net:
    """What each fake provider does when asked, and what it was asked. `how[name]`:
    'ok' (answers), 'stall' (no first word), 'empty', ('raise', exc), 'late' (a first word after 0.2 s)."""
    def __init__(self, how=None):
        self.how = how or {}
        self.calls, self.models, self.closed = [], [], []
    def stream(self, request, system_prompt, model, thinking_level, provider=None):
        self.calls.append(provider)
        self.models.append((provider, model))
        return self._gen(provider)
    async def _gen(self, provider):
        try:
            how = self.how.get(provider, "ok")
            if how == "stall":
                await asyncio.sleep(30)
            elif how == "late":
                await asyncio.sleep(0.2)
                yield GeminiReply(text=f"{provider} late")
            elif how == "empty":
                yield GeminiReply(text="")
            elif isinstance(how, tuple):
                raise how[1]
            else:
                yield GeminiReply(text=f"{provider} says")
                yield GeminiReply(text=f"{provider} says hi")
        finally:
            self.closed.append(provider)

def slots(caps=(0.05, 0.05, 0.05), strong_cap=0.05):
    return [C.slot("groq", "g-fast", "g-strong", fast_cap_s=caps[0], strong_cap_s=strong_cap),
            C.slot("openrouter", "o-fast", "o-strong", fast_cap_s=caps[1], strong_cap_s=strong_cap),
            C.slot("gemini", "m-fast", "m-strong", fast_cap_s=caps[2], strong_cap_s=strong_cap)]

def build(net, listed=("groq", "openrouter", "gemini"), images_ok=("gemini",), cool=None, clock=None,
          overall_s=5.0, overall_strong_s=7.0, **slot_args):
    cool = cool or Cooldowns(None, clock or Clock())
    router = C.ChainRouter(slots(**slot_args), net.stream, lambda: list(listed), lambda n: n in images_ok, cool,
                           overall_s=overall_s, overall_strong_s=overall_strong_s)
    return router, cool

def ask(router, image=False, strong=False):
    texts, status = [], []
    req = T.SimpleNamespace(images=[object()] if image else [], user_prompt="q", history=[])
    try:
        ans = run(router.answer(req, "sys", texts.append, status.append, prefer_strong=strong))
        return ans, None, texts, status
    except RouterError as exc:
        return None, exc, texts, status

# ============ 0. the approved numbers
check("caps: Groq 3 s, OpenRouter 5 s, Gemini fast 5 s", (C.DEFAULT_CAPS["groq"], C.DEFAULT_CAPS["openrouter"], C.DEFAULT_CAPS["gemini"]) == (3.0, 5.0, 5.0))
s = C.slot("groq", "a", "b")
check("caps: a slot takes them by name, strong 15 s", (s.fast.first_word_timeout_s, s.strong.first_word_timeout_s) == (3.0, 15.0))
check("caps: Gemini strong 15 s", C.slot("gemini", "a", "b").strong.first_word_timeout_s == 15.0)
check("overall: 20 s, 30 s with the strong button", (C.OVERALL_S, C.OVERALL_STRONG_S) == (20.0, 30.0))

# ============ 1. order
net = Net()
router, cool = build(net)
ans, err, texts, status = ask(router)
check("order: the first provider (Groq) answers and the others aren't asked", err is None and net.calls == ["groq"] and ans.reply.text == "groq says hi")
check("order: the text streams through on_text", texts == ["groq says", "groq says hi"])
check("order: the fast model is used", net.models == [("groq", "g-fast")])
check("order: the stream is closed", net.closed == ["groq"])

net = Net({"groq": ("raise", http_error(503)), "openrouter": ("raise", http_error(503))})
router, _ = build(net)
ans, err, texts, status = ask(router)
check("order: Groq, OpenRouter, then Gemini last", net.calls == ["groq", "openrouter", "gemini"] and ans.reply.text == "gemini says hi", net.calls)
check("order: tries counted and the first failure named", ans.tries == 3 and ans.first_failure_reason == "groq: busy", (ans.tries, ans.first_failure_reason))
check("order: a status note names the provider taking over", status == ["trying openrouter…", "trying gemini…"], status)

# ============ 2. no key: skipped
net = Net()
router, _ = build(net, listed=("openrouter", "gemini"))
ans, err, *_ = ask(router)
check("no key: Groq isn't asked, OpenRouter answers", net.calls == ["openrouter"] and ans.reply.text == "openrouter says hi", net.calls)
net = Net()
router, _ = build(net, listed=("gemini",))
ans, err, *_ = ask(router)
check("no key: only Gemini set up, Gemini answers", net.calls == ["gemini"] and err is None)
net = Net()
router, _ = build(net, listed=())
ans, err, *_ = ask(router)
check("no key: none set up, one clear error and no call", net.calls == [] and err is not None and "no key" in str(err).lower())

# ============ 3. cooldown: skipped
net = Net()
clock = Clock()
cool = Cooldowns(None, clock)
cool.record_failure("groq", E.Failure(E.FailureKind.RATE, 30.0))
router, _ = build(net, cool=cool)
ans, err, *_ = ask(router)
check("cooldown: a cooling Groq is skipped without a call", net.calls == ["openrouter"], net.calls)
clock.t += 31
net.calls.clear()
ans, err, *_ = ask(router)
check("cooldown: after it ends Groq is tried again", net.calls == ["groq"], net.calls)
net = Net()
cool = Cooldowns(None, Clock())
for n in ("groq", "openrouter", "gemini"):
    cool.record_failure(n, E.Failure(E.FailureKind.BUSY))
router, _ = build(net, cool=cool)
ans, err, *_ = ask(router)
check("cooldown: all cooling, one clear error and no call", net.calls == [] and err is not None)

# ============ 4. a failure moves on, no retry
for label, how, kind in [("429", ("raise", http_error(429, {"retry-after": "7"})), "rate"), ("503", ("raise", http_error(503)), "busy"),
                          ("401", ("raise", http_error(401)), "bad_key"), ("400", ("raise", http_error(400)), "bad_request"),
                          ("empty answer", "empty", "other"), ("odd error", ("raise", ValueError("x")), "other")]:
    net = Net({"groq": how})
    router, cool = build(net)
    ans, err, *_ = ask(router)
    check(f"failure {label}: moves on to OpenRouter, Groq asked once", net.calls == ["groq", "openrouter"] and ans.reply.text == "openrouter says hi", net.calls)
    check(f"failure {label}: remembered as {kind}", cool.kind("groq") is not None and cool.kind("groq").value == kind, cool.kind("groq"))
net = Net({"groq": ("raise", http_error(503)), "openrouter": ("raise", http_error(429)), "gemini": ("raise", http_error(500))})
router, cool = build(net)
ans, err, *_ = ask(router)
check("failure all: no retry, each asked once, one error that names them", net.calls == ["groq", "openrouter", "gemini"] and err is not None and "groq" in str(err) and "openrouter" in str(err), str(err))

# ============ 5. first-word cap
net = Net({"groq": "stall"})
router, cool = build(net)
ans, err, *_ = ask(router)
check("cap: a stalled Groq is passed over and OpenRouter answers", net.calls == ["groq", "openrouter"] and ans.reply.text == "openrouter says hi", net.calls)
check("cap: that is a timeout, remembered", cool.kind("groq") is not None and cool.kind("groq").value == "timeout")
check("cap: the stalled stream was closed", "groq" in net.closed)
net = Net({"groq": "late"})  # a first word at 0.2 s is past a 0.05 s cap
router, _ = build(net)
ans, err, *_ = ask(router)
check("cap: a first word after the cap is too late", net.calls[0] == "groq" and ans.reply.text.startswith("openrouter"))
net = Net({"groq": "late"})  # with a roomy cap the same word is accepted
router, _ = build(net, caps=(1.0, 1.0, 1.0))
ans, err, *_ = ask(router)
check("cap: within the cap it is accepted, and the answer then streams with no limit", net.calls == ["groq"] and ans.reply.text == "groq late")

# ============ 6. overall limit
net = Net({"groq": "stall", "openrouter": "stall", "gemini": "stall"})
router, cool = build(net, caps=(0.2, 0.2, 0.2), overall_s=0.3)
import time
t0 = time.monotonic()
ans, err, *_ = ask(router)
took = time.monotonic() - t0
check("overall: stops near the limit, not after every cap", err is not None and took < 0.55, f"{took:.2f}s")
check("overall: no third try after the limit", net.calls == ["groq", "openrouter"], net.calls)
check("overall: the try the limit cut short isn't held against OpenRouter", cool.kind("groq") is not None and cool.kind("openrouter") is None, (cool.kind("groq"), cool.kind("openrouter")))
net = Net({"groq": "stall", "openrouter": "stall", "gemini": "stall"})
router, _ = build(net, caps=(0.2, 0.2, 0.2), overall_s=0.3, overall_strong_s=1.0, strong_cap=0.2)
t0 = time.monotonic()
ans, err, *_ = ask(router, strong=True)
took = time.monotonic() - t0
check("overall: the strong button gets the longer limit (all three tried)", net.calls == ["groq", "openrouter", "gemini"] and 0.55 < took < 0.9, f"{took:.2f}s {net.calls}")

# ============ 7. strong button: each provider's strong model, same chain
net = Net({"groq": ("raise", http_error(503))})
router, _ = build(net)
ans, err, *_ = ask(router, strong=True)
check("strong: each provider's strong model, same order", net.models == [("groq", "g-strong"), ("openrouter", "o-strong")], net.models)

# ============ 8. screenshots only to image-capable providers (the router's own skip)
net = Net()
router, _ = build(net, images_ok=("gemini",))
ans, err, *_ = ask(router, image=True)
check("image: Groq and OpenRouter aren't asked, Gemini gets it", net.calls == ["gemini"] and err is None, net.calls)
net = Net()
router, _ = build(net, images_ok=("openrouter", "gemini"))
ans, err, *_ = ask(router, image=True)
check("image: an image-capable OpenRouter is used before Gemini", net.calls == ["openrouter"], net.calls)
net = Net()
router, _ = build(net, images_ok=("openrouter", "gemini"))
ans, err, *_ = ask(router, image=False)
check("image: a text question still starts at Groq", net.calls == ["groq"])
net = Net()
router, _ = build(net, listed=("groq", "openrouter"), images_ok=())
ans, err, *_ = ask(router, image=True)
check("image: none image-capable, one clear error and no call", net.calls == [] and err is not None)

# ============ 9. through the real door: sealed copy, the door's own image rule
KEY = "AIza" + "A" * 35
SPD = G.plain_system_prompt("you are clicky.")
PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)

class Fake:
    CHECKS_SEAL = True
    def __init__(self, name, take_images=False, fail=None):
        self.name, self.fail, self.got = name, fail, []
        self.TAKES_IMAGES = take_images
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.got.append((request, G.is_sealed(request, system_prompt)))
        if self.fail:
            raise self.fail
        yield GeminiReply(text=f"{self.name} says")
        yield GeminiReply(text=f"{self.name} says hi")
    async def generate_text(self, *a, **k): return ""
    async def warm_up(self, model): return True
    async def aclose(self): pass

def make_class(name, take_images, fail=None):
    cls = type(f"Fake_{name}", (Fake,), {"TAKES_IMAGES": take_images})
    return cls(name, take_images, fail)

def real_door(groq, orouter, gemini):
    holder = {}
    door = D.Door(lambda: gemini, router=lambda: holder["r"], providers=lambda: [("groq", groq), ("openrouter", orouter)])
    holder["r"] = C.ChainRouter(slots(caps=(1.0, 1.0, 1.0)), door.stream_response, door.names, door.takes_images, Cooldowns(None, Clock()))
    return door

def real_req(image):
    return GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words(f"my key {KEY}")),
                         images=[LabeledImage(G.encode(PX), G.fixed("screen1"))] if image else [])

groq, orouter, gem = make_class("groq", False), make_class("openrouter", False), make_class("gemini", True)
door = real_door(groq, orouter, gem)
out = run(door.answer(real_req(True), SPD, on_text=lambda t: None, on_status=lambda t: None))
check("door: an image skips Groq and OpenRouter (never even offered) and reaches Gemini sealed",
      groq.got == [] and orouter.got == [] and len(gem.got) == 1 and gem.got[0][1] and len(gem.got[0][0].images) == 1)
check("door: the answer is model text from this session", type(out.reply.text) is G.ModelText and G.from_this_session(out.reply.text))
check("door: the key was hidden in what the provider got", KEY not in gem.got[0][0].user_prompt and "[hidden]" in gem.got[0][0].user_prompt)

groq, orouter, gem = make_class("groq", False, fail=http_error(503)), make_class("openrouter", False), make_class("gemini", True)
door = real_door(groq, orouter, gem)
out = run(door.answer(real_req(False), SPD, on_text=lambda t: None, on_status=lambda t: None))
check("door: a text question falls from Groq to OpenRouter, both sealed, the same checked copy",
      len(groq.got) == 1 and len(orouter.got) == 1 and groq.got[0][1] and orouter.got[0][1] and groq.got[0][0] is orouter.got[0][0] and gem.got == [])
check("door: nothing refused", door.refused == 0)

class Undeclared(Fake):
    CHECKS_SEAL = False
groq, orouter, gem = Undeclared("groq"), make_class("openrouter", False), make_class("gemini", True)
door = real_door(groq, orouter, gem)
out = run(door.answer(real_req(False), SPD, on_text=lambda t: None, on_status=lambda t: None))
check("door: an undeclared provider is refused by the door, never called, and the chain moves on", groq.got == [] and len(orouter.got) == 1 and door.refused >= 1)

# a request the gate refuses is not swallowed by the chain
class Raw:
    images, user_prompt, history = [], "plain str", []
door = real_door(make_class("groq", False), make_class("openrouter", False), make_class("gemini", True))
try:
    run(door.answer(Raw(), SPD, on_text=lambda t: None, on_status=lambda t: None))
    refused = False
except G.Refused:
    refused = True
check("door: a request the gate refuses stops there (not turned into a fall-through)", refused)

# ============ 10. the log
text = "\n".join(grab.lines)
check("log: provider names and kinds are logged", "chain: groq" in text and "busy" in text)
check("log: no key, prompt or answer text", KEY not in text and "my key" not in text and " says" not in text)

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
