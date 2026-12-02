"""The OpenRouter client (plan-providers step 6, llm/providers/openrouter.py).

httpx.MockTransport only: no key, no network, no screen. State goes to a temp folder of this suite's own.
Shows that
- the request has the right URL, bearer header and body, and the deny-data-collection flag is on every
  call (streaming and not), with no Referer or X-Title header,
- the answer streams as cumulative snapshots, the first word arrives before the stream ends, and a
  role-only chunk, a usage chunk or a reasoning-only delta never shows,
- every failure (429, per-day, 402, 503, timeout, an SSE error event, a finish_reason "error" after the
  first word) lands in the shared kinds,
- it is text only and sealed only: an image or an unsealed request is refused, nothing sent, nothing counted,
- the local counter: 45 calls go out, the 46th is refused with no network call, failed calls count, a
  restart keeps the count, midnight UTC starts it again,
- through the real door and chain with the real usage store: a daily error makes the next request skip
  OpenRouter (Gemini answers), the skip survives a restart, it ends at midnight UTC (not Pacific),
- the key never appears in a log line, an error message or a repr."""
import asyncio, json, logging, os, shutil, sys, tempfile, time
sys.path.insert(0, sys.argv[1])
TMP = tempfile.mkdtemp(prefix="or-suite-")
os.environ["XDG_STATE_HOME"] = TMP
os.environ["GEMINI_API_KEY"] = "fake"
import httpx
from PIL import Image
from clicky import usage_store as US
from clicky.privacy import gate as G
from clicky.llm import door as D
from clicky.llm.gemini import ConversationTurn, GeminiReply, GeminiRequest, LabeledImage, UnsealedRequest
from clicky.llm.model_router import RouterError
from clicky.llm.providers import base, chain as C, cooldown as CD, errors as E, openrouter as OR
from clicky.config import settings

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def run(coro): return asyncio.run(coro)

class Grab(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, r): self.lines.append(r.getMessage() + " " + str(r.exc_info[1] if r.exc_info else ""))
grab = Grab()
logging.getLogger("clicky").addHandler(grab)
logging.getLogger("clicky").setLevel(logging.DEBUG)

KEY = "sk-or-v1-" + "Q" * 40
SPD = G.plain_system_prompt("you are clicky.")
PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)

def sealed(images=False, history=False, search=False):
    req = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("what is 2+2")))
    if history:
        req.history = [ConversationTurn(G.user_words("hi"), G.prompt(G.fixed("hello")))]
    if search:
        req.search_context = G.search_text("search says 4")
    if images:
        req.images = [LabeledImage(G.encode(PX), G.fixed("screen1"))]
    checked, system = G.check_request(req, SPD)
    G.seal(checked, system)
    return checked, system

def sse(*events, done=True):
    lines = [f"data: {json.dumps(e)}\n\n" if not isinstance(e, str) else e for e in events]
    if done:
        lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()

def chunk(text=None, finish=None, **delta):
    d = dict(delta)
    if text is not None:
        d["content"] = text
    return {"choices": [{"index": 0, "delta": d, "finish_reason": finish}]}

class Net:
    """A fake OpenRouter: records each request; answers with `handler(request)` or `body`/`status`/`headers`."""
    def __init__(self, body=b"", status=200, headers=None, exc=None, **kw):
        self.kw = kw
        self.requests, self.body, self.status, self.headers, self.exc = [], body, status, headers or {}, exc
    def __call__(self, request):
        self.requests.append(request)
        if self.exc is not None:
            raise self.exc
        return httpx.Response(self.status, headers=self.headers, content=self.body)
    def client(self):
        return OR.OpenRouterClient(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(self)), **self.kw)

async def collect(client, request, system, model="google/gemma-4-31b-it:free", level="low"):
    out = []
    async for reply in client.stream_response(request, system, model, level):
        out.append((reply.text, reply.finish_reason))
    return out

def kind_of(fn):
    try:
        run(fn())
    except Exception as exc:  # noqa: BLE001
        return E.classify(exc), exc
    return None, None


# ============ 0. declaration and config
check("declares CHECKS_SEAL and not TAKES_IMAGES", OR.OpenRouterClient.CHECKS_SEAL is True and OR.OpenRouterClient.TAKES_IMAGES is False)
check("the door's declaration helpers agree", base.declares_seal(OR.OpenRouterClient(KEY)) and not base.declares_images(OR.OpenRouterClient(KEY)))
check("config: one pinned model, the approved default", settings.openrouter_model == "google/gemma-4-31b-it:free")
check("config: the key comes from the settings (.env)", isinstance(settings.openrouter_api_key, str))
check("the daily limit is 45", OR.DAILY_LIMIT == 45)
try:
    OR.OpenRouterClient("  ")
    refused = False
except ValueError as exc:
    refused = "sk-or" not in str(exc)
check("no key: an empty key is refused", refused)
check("repr never shows the key", KEY not in repr(OR.OpenRouterClient(KEY)))

# ============ 1. request shape and the deny flag
MODEL = "google/gemma-4-31b-it:free"
net = Net(sse(chunk("4"), chunk(None, "stop")))
req, system = sealed(history=True, search=True)
out = run(collect(net.client(), req, system, MODEL, "low"))
r = net.requests[0]
body = json.loads(r.content)
check("shape: POST to the chat completions URL", r.method == "POST" and str(r.url) == "https://openrouter.ai/api/v1/chat/completions", str(r.url))
check("shape: bearer header carries the key", r.headers["authorization"] == f"Bearer {KEY}")
check("shape: model, stream and token cap", body["model"] == MODEL and body["stream"] is True and body["max_tokens"] == OR.DEFAULT_MAX_TOKENS)
check("deny: the streaming body carries data_collection deny", body["provider"] == {"data_collection": "deny"}, body.get("provider"))
net2 = Net(json.dumps({"choices": [{"message": {"content": "x"}}]}).encode())
run(net2.client().generate_text(*sealed(), MODEL, "low"))
check("deny: the non-streaming body carries it too", json.loads(net2.requests[0].content)["provider"] == {"data_collection": "deny"})
check("headers: no HTTP-Referer and no X-Title", "http-referer" not in r.headers and "x-title" not in r.headers and "referer" not in r.headers)
check("shape: no reasoning or thinking field is sent", not any(k in body for k in ("reasoning", "reasoning_effort", "thinking")))
roles = [m["role"] for m in body["messages"]]
check("shape: system, history pair, then one user turn", roles == ["system", "user", "assistant", "user"], roles)
check("shape: system text and history text", body["messages"][0]["content"] == "you are clicky." and body["messages"][1]["content"] == "hi" and body["messages"][2]["content"] == "hello")
last = body["messages"][-1]["content"]
check("shape: search results come before the prompt in the last turn", last.index("search says 4") < last.index("what is 2+2"), last)
check("shape: every content is a plain string", all(type(m["content"]) is str for m in body["messages"]))
check("shape: no image part anywhere", "image" not in r.content.decode())
check("shape: the key is not in the body", KEY not in r.content.decode())

# ============ 2. streaming
net = Net(sse(chunk(None, role="assistant"), chunk("The"), chunk(" answer"), chunk(" is 4", "stop"),
              {"choices": [], "usage": {"total_tokens": 9}}))
out = run(collect(net.client(), *sealed()))
check("stream: cumulative snapshots", [t for t, _ in out][:3] == ["The", "The answer", "The answer is 4"], out)
check("stream: the last snapshot has the finish reason", out[-1][1] is not None and out[-1][1].name == "STOP")
check("stream: a role-only first chunk is not a first word", all(t for t, _ in out))
net = Net(sse(chunk("a", "length")))
out = run(collect(net.client(), *sealed()))
check("stream: finish 'length' is a cut-off answer", out[-1][1].name == "MAX_TOKENS")
net = Net(sse({"choices": [{"delta": {"reasoning": "thinking hard"}, "finish_reason": None}]}, chunk("Done")))
out = run(collect(net.client(), *sealed()))
check("stream: reasoning text never shows", [t for t, _ in out][0] == "Done" and "thinking" not in str(out), out)
net = Net(sse("data: not json\n\n", ": OPENROUTER PROCESSING\n\n", chunk("ok")))
out = run(collect(net.client(), *sealed()))
check("stream: junk lines and keep-alive comments are skipped", out[0][0] == "ok", out)
net = Net(sse(chunk(None, role="assistant")))
out = run(collect(net.client(), *sealed()))
check("stream: an empty answer still yields one empty snapshot", out == [("", None)], out)

class Slow(httpx.AsyncByteStream):
    def __init__(self): self.released = asyncio.Event()
    async def __aiter__(self):
        yield sse(chunk("first"), done=False)
        await self.released.wait()
        yield sse(chunk(" second"))
    async def aclose(self): pass

async def first_word_early():
    stream = Slow()
    client = OR.OpenRouterClient(KEY, http_client=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda rq: httpx.Response(200, stream=stream))))
    gen = client.stream_response(*sealed(), MODEL, "low")
    first = await asyncio.wait_for(gen.__anext__(), 2.0)
    early = first.text
    stream.released.set()
    rest = [r.text async for r in gen]
    return early, rest
early, rest = run(first_word_early())
check("stream: the first word arrives before the stream ends", early == "first" and rest[-1] == "first second", (early, rest))

# ============ 3. generate_text and warm-up
net = Net(json.dumps({"choices": [{"message": {"content": "  four \n"}}]}).encode())
text = run(net.client().generate_text(*sealed(), MODEL, "low", max_output_tokens=77))
b = json.loads(net.requests[0].content)
check("generate_text: one non-streaming call, trimmed text", text == "four" and b["stream"] is False and b["max_tokens"] == 77, text)
net = Net(b"not json")
check("generate_text: an unreadable body gives ''", run(net.client().generate_text(*sealed(), "m", "low")) == "")
net = Net(b"", 429, {"retry-after": "7"})
k, _ = kind_of(lambda: net.client().generate_text(*sealed(), "m", "low"))
check("generate_text: an HTTP error is sorted too", k == E.Failure(E.FailureKind.RATE, 7.0), k)
net = Net(b"{}")
ok = run(net.client().warm_up(MODEL))
check("warm_up: GET /models, no body, bearer header", ok and net.requests[0].method == "GET" and str(net.requests[0].url) == "https://openrouter.ai/api/v1/models" and not net.requests[0].content and net.requests[0].headers["authorization"] == f"Bearer {KEY}", str(net.requests[0].url))
check("warm_up: never raises, False on failure", run(Net(b"", 401).client().warm_up("m")) is False and run(Net(exc=httpx.ConnectError("x")).client().warm_up("m")) is False)

# ============ 4. error mapping into the shared kinds
def stream_kind(status=200, body=b"", headers=None, exc=None):
    n = Net(body, status, headers, exc)
    return kind_of(lambda: collect(n.client(), *sealed()))[0]
F, K = E.Failure, E.FailureKind
check("kind: 429 with retry-after is rate and carries the seconds", stream_kind(429, b'{"error":{"code":429,"message":"Rate limit exceeded"}}', {"retry-after": "12"}) == F(K.RATE, 12.0))
check("kind: 429 without retry-after is rate", stream_kind(429, b'{"error":{"code":429,"message":"Rate limit exceeded"}}').kind is K.RATE)
check("kind: 429 naming the free per-day limit is daily", stream_kind(429, b'{"error":{"code":429,"message":"Rate limit exceeded: free-models-per-day"}}').kind is K.DAILY)
check("kind: 402 (no credits, even on a free model) is a bad key / account", stream_kind(402).kind is K.BAD_KEY)
check("kind: 401 is a bad key", stream_kind(401).kind is K.BAD_KEY)
check("kind: 400, 404 and 422 are a bad request", all(stream_kind(s).kind is K.BAD_REQUEST for s in (400, 404, 422)))
check("kind: 500, 502 and 503 are busy", all(stream_kind(s).kind is K.BUSY for s in (500, 502, 503)))
check("kind: a timeout is timeout", stream_kind(exc=httpx.ReadTimeout("slow")).kind is K.TIMEOUT)
check("kind: a connection error is busy", stream_kind(exc=httpx.ConnectError("down")).kind is K.BUSY)
ev = lambda err: sse({"error": err})
check("kind: an SSE error event with code 429 is rate", stream_kind(200, ev({"code": 429, "message": "slow down"})).kind is K.RATE)
check("kind: an SSE error event naming the per-day limit is daily", stream_kind(200, ev({"code": 429, "message": "free-models-per-day"})).kind is K.DAILY)
check("kind: an SSE error event with no usable code is other", stream_kind(200, ev({"message": "boom"})).kind is K.OTHER and stream_kind(200, ev({"code": "weird"})).kind is K.OTHER)
fin = sse({"choices": [{"delta": {"content": ""}, "finish_reason": "error", "error": {"code": 503, "message": "provider fell over"}}]})
check("kind: finish_reason 'error' with no error object is other, with one it uses the code", stream_kind(200, sse({"choices": [{"delta": {}, "finish_reason": "error"}]})).kind is K.OTHER and stream_kind(200, fin).kind is K.BUSY)
mid = Net(sse(chunk("hi"), {"error": {"code": 429, "message": "rate limit"}, "choices": [{"delta": {"content": ""}, "finish_reason": "error"}]}, done=False))
got = []
async def mid_run():
    async for reply in mid.client().stream_response(*sealed(), "m", "low"):
        got.append(reply.text)
k, _ = kind_of(mid_run)
check("kind: a mid-stream error event after the first word raises as a failure", got == ["hi"] and k.kind is K.RATE, (got, k))

# ============ 5. text only, sealed only (and never counted)
net = Net(sse(chunk("x")))
cl = net.client()
rq, sy = sealed(images=True)
try:
    run(collect(cl, rq, sy)); refused = False
except E.ImagesNotAllowed:
    refused = True
check("images: the client alone refuses a request with an image, and sends nothing", refused and net.requests == [])
unsealed = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("hi")))
try:
    run(collect(cl, unsealed, SPD)); refused = False
except UnsealedRequest:
    refused = True
check("seal: an unsealed request is refused and nothing is sent", refused and net.requests == [])
check("count: refused requests are not counted", cl._budget.openrouter_calls_today() == 0)
run(cl.warm_up("m"))
check("count: warm_up is not a call", cl._budget.openrouter_calls_today() == 0)

def real_door(client):
    return D.Door(provider=lambda: None, providers=lambda: [("openrouter", client)])
net = Net(sse(chunk("x")))
door = real_door(net.client())
img = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("hi")), images=[LabeledImage(G.encode(PX), G.fixed("s"))])
async def via_door(request):
    return [r.text async for r in door.stream_response(request, SPD, "m", "low", provider="openrouter")]
try:
    run(via_door(img)); refused = False
except E.ImagesNotAllowed:
    refused = True
check("door: an image to the OpenRouter client is refused by the door, nothing sent", refused and net.requests == [] and door.takes_images("openrouter") is False)
via = run(via_door(GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("hi")))))
check("door: a text request goes through sealed and comes back as text", set(via) == {"x"} and len(net.requests) == 1, via)
check("door: OpenRouter is listed", door.names() == ["openrouter"])

# ============ 6. the local counter: 45 a day, failed calls count
tracker = US.UsageTracker()
net = Net(sse(chunk("x")))
cl = net.client() if False else OR.OpenRouterClient(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(net)), budget=tracker)
for _ in range(45):
    run(collect(cl, *sealed()))
check("counter: 45 calls go out", len(net.requests) == 45 and tracker.openrouter_calls_today() == 45, len(net.requests))
try:
    run(collect(cl, *sealed())); refused = None
except OR.DailyCapReached as exc:
    refused = exc
check("counter: the 46th is refused before any network call", refused is not None and len(net.requests) == 45)
check("counter: the refusal is a ProviderRefused (the chain moves on, no cooldown) and the count stays", isinstance(refused, E.ProviderRefused) and tracker.openrouter_calls_today() == 45)
try:
    run(cl.generate_text(*sealed(), "m", "low")); refused = None
except OR.DailyCapReached as exc:
    refused = exc
check("counter: generate_text is held to the same budget", refused is not None and len(net.requests) == 45)
saved = json.load(open(US._store_path()))
check("counter: saved in usage.json with the UTC day", saved["openrouter_calls"] == 45 and saved["openrouter_day"] == US._utc_today(), saved.get("openrouter_day"))
tracker2 = US.UsageTracker()
net_b = Net(sse(chunk("x")))
cl_b = OR.OpenRouterClient(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(net_b)), budget=tracker2)
try:
    run(collect(cl_b, *sealed())); refused = None
except OR.DailyCapReached as exc:
    refused = exc
check("counter: a restart keeps the count (a new tracker and client still refuse)", tracker2.openrouter_calls_today() == 45 and refused is not None and net_b.requests == [])

real_utc_today = US._utc_today
US._utc_today = lambda: "2099-01-01"  # the next UTC day
try:
    check("reset: after midnight UTC the count is 0 again", tracker2.openrouter_calls_today() == 0)
    run(collect(cl_b, *sealed()))
    check("reset: and the client sends again, counting from 1", len(net_b.requests) == 1 and tracker2.openrouter_calls_today() == 1)
finally:
    US._utc_today = real_utc_today

# failed calls count
shutil.rmtree(TMP); os.makedirs(TMP)
tr = US.UsageTracker()
for status, exc in ((503, None), (429, None), (200, httpx.ConnectError("x"))):
    n = Net(b"x", status, exc=exc)
    c = OR.OpenRouterClient(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(n)), budget=tr)
    kind_of(lambda: collect(c, *sealed()))
check("counter: failed calls (503, 429, a dropped connection) all count", tr.openrouter_calls_today() == 3, tr.openrouter_calls_today())
check("counter: the Pacific day roll-over does not clear it", (setattr(tr._usage, "day", "1999-01-01"), tr.usage, tr.openrouter_calls_today())[2] == 3)

# ============ 7. daily error through the real door and chain, real usage store
shutil.rmtree(TMP); os.makedirs(TMP)

class FakeGemini:
    CHECKS_SEAL = True
    TAKES_IMAGES = True
    calls = 0
    async def stream_response(self, request, system_prompt, model, thinking_level):
        FakeGemini.calls += 1
        yield GeminiReply(text="gemini answers")

DAILY_BODY = b'{"error":{"code":429,"message":"Rate limit exceeded: free-models-per-day"}}'

def rig(net, now):
    """A fresh 'run of the app': new tracker, cooldowns, client, door and chain over the same usage.json."""
    tracker = US.UsageTracker()
    cool = CD.Cooldowns(tracker, clock=lambda: now[0])
    client = OR.OpenRouterClient(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(net)), budget=tracker)
    door = D.Door(provider=lambda: FakeGemini(), providers=lambda: [("openrouter", client)])
    slots = [C.slot("openrouter", MODEL, MODEL, fast_cap_s=2.0), C.slot("gemini", "g", "g", fast_cap_s=2.0)]
    return C.ChainRouter(slots, door.stream_response, door.names, door.takes_images, cool), cool, tracker

def ask_chain(router):
    texts = []
    req = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("what is 2+2")))
    try:
        ans = run(router.answer(req, SPD, texts.append, lambda s: None))
        return ans, None
    except RouterError as exc:
        return None, exc

now = [time.time()]
net = Net(sse(chunk("openrouter answers")))
router, cool, tracker = rig(net, now)
ans, err = ask_chain(router)
check("chain: with budget left OpenRouter answers first", err is None and ans.reply.text == "openrouter answers" and len(net.requests) == 1 and FakeGemini.calls == 0)

net.status, net.body = 429, DAILY_BODY
ans, err = ask_chain(router)
check("daily: a per-day error from OpenRouter falls through to Gemini in the same request", err is None and ans.reply.text == "gemini answers" and len(net.requests) == 2 and FakeGemini.calls == 1)
check("daily: OpenRouter is now cooling as 'daily'", cool.kind("openrouter") is K.DAILY)
ans, err = ask_chain(router)
check("daily: the next request skips OpenRouter with no network call and Gemini answers", err is None and ans.reply.text == "gemini answers" and len(net.requests) == 2 and FakeGemini.calls == 2)
ans, err = ask_chain(router)
check("daily: and the one after that too", len(net.requests) == 2 and FakeGemini.calls == 3)

until = now[0] + cool.remaining("openrouter")
nxt = US.next_utc_reset().timestamp()
pac = US.next_reset().timestamp()
check("daily: the skip lasts until the next midnight UTC, not midnight Pacific", abs(until - nxt) < 5 and abs(until - pac) > 3600, (until - nxt, until - pac))

now[0] = now[0] + 5  # a restart: new tracker, cooldowns, client, door, chain over the same usage.json
net_r = Net(sse(chunk("openrouter answers")))
router2, cool2, tracker2 = rig(net_r, now)
ans, err = ask_chain(router2)
check("restart: the daily skip survives a restart (no OpenRouter call, Gemini answers)", err is None and net_r.requests == [] and ans.reply.text == "gemini answers" and cool2.kind("openrouter") is K.DAILY)
check("restart: the call count survived too", tracker2.openrouter_calls_today() == 2, tracker2.openrouter_calls_today())

now[0] = until + 1  # past midnight UTC (the usage day is also patched to the next UTC day)
US._utc_today = lambda: "2099-02-02"
try:
    check("reset: after midnight UTC the cooldown is over", cool2.is_cooling("openrouter") is False)
    ans, err = ask_chain(router2)
    check("reset: OpenRouter is asked again and answers", err is None and ans.reply.text == "openrouter answers" and len(net_r.requests) == 1)
    check("reset: and the counter starts again from 1", tracker2.openrouter_calls_today() == 1)
finally:
    US._utc_today = real_utc_today

# at 45 through the chain: skipped with no network call, Gemini answers
shutil.rmtree(TMP); os.makedirs(TMP)
now = [time.time()]
net = Net(sse(chunk("openrouter answers")))
router, cool, tracker = rig(net, now)
for _ in range(45):
    ask_chain(router)
sent = len(net.requests)
g0 = FakeGemini.calls
ans, err = ask_chain(router)
check("limit: 45 questions go to OpenRouter", sent == 45)
check("limit: the 46th goes straight to Gemini with no OpenRouter network call", err is None and ans.reply.text == "gemini answers" and len(net.requests) == 45 and FakeGemini.calls == g0 + 1)
check("limit: the refusal puts no cooldown on OpenRouter (the count is the guard)", cool.is_cooling("openrouter") is False)

# ============ 8. the log and the key
leak = []
for status, body, headers in ((401, b"bad key", {}), (429, b"slow", {"retry-after": "3"}), (503, b"x", {})):
    n = Net(body, status, headers)
    k, exc = kind_of(lambda n=n: collect(n.client(), *sealed()))
    leak.append(KEY in str(exc) or KEY in repr(exc))
check("key: not in any error message", not any(leak))
text = "\n".join(grab.lines)
check("key: not in a log line, and no prompt or answer text", KEY not in text and "what is 2+2" not in text and "openrouter answers" not in text and "The answer" not in text)
check("log: the image refusal is logged without text", "text only" in text)

shutil.rmtree(TMP, ignore_errors=True)
print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
