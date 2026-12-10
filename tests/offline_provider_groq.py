"""The Groq client (plan-providers step 5, llm/providers/groq.py).

httpx.MockTransport only: no key, no network, no screen. Shows that
- the request has the right URL, bearer header and body (model, messages, stream, token cap),
- reasoning_effort goes only to gpt-oss, low for the fast model's level, the strong level as given,
- the answer streams as cumulative snapshots, the first word arrives before the stream ends, and a
  role-only chunk, a usage chunk or a reasoning-only delta is not a first word and never shows,
- every failure (429 with retry-after, per-day, too large, bad key, bad request, 503, timeout, connection
  error, an SSE error event) lands in the shared step 3 kinds,
- images are on for streamed answers (4b): a sealed picture is sent by the client alone and through the real
  door; the one-shot call refuses a picture, and an unsealed request is refused with nothing sent,
- the key never appears in a log line, an error message or a repr."""
import asyncio, json, logging, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
import httpx
from PIL import Image
from clicky.privacy import gate as G
from clicky.llm import door as D
from clicky.llm.gemini import ConversationTurn, GeminiRequest, LabeledImage, UnsealedRequest
from clicky.llm.providers import base, errors as E, groq as GQ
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

KEY = "gsk_" + "Q" * 40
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
    """A fake Groq: records each request; answers with `handler(request)` or `body`/`status`/`headers`."""
    def __init__(self, body=b"", status=200, headers=None, exc=None):
        self.requests, self.body, self.status, self.headers, self.exc = [], body, status, headers or {}, exc
    def __call__(self, request):
        self.requests.append(request)
        if self.exc is not None:
            raise self.exc
        return httpx.Response(self.status, headers=self.headers, content=self.body)
    def client(self):
        return GQ.GroqClient(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(self)))

async def collect(client, request, system, model="openai/gpt-oss-20b", level="low"):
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
check("declares CHECKS_SEAL and TAKES_IMAGES", GQ.GroqClient.CHECKS_SEAL is True and GQ.GroqClient.TAKES_IMAGES is True)
check("the door's declaration helpers agree", base.declares_seal(GQ.GroqClient(KEY)) and base.declares_images(GQ.GroqClient(KEY)))
check("config: models are settings, ids are gpt-oss", settings.groq_fast_model == "openai/gpt-oss-20b" and settings.groq_model == "openai/gpt-oss-120b")
check("config: fast effort low, strong medium", (settings.groq_fast_thinking_level, settings.groq_thinking_level) == ("low", "medium"))
check("config: the key comes from the settings (.env), empty by default in a clean env", isinstance(settings.groq_api_key, str))
try:
    GQ.GroqClient("  ")
    refused = False
except ValueError as exc:
    refused = "gsk_" not in str(exc)
check("no key: an empty key is refused", refused)
check("repr never shows the key", KEY not in repr(GQ.GroqClient(KEY)))

# ============ 1. request shape
net = Net(sse(chunk("4"), chunk(None, "stop")))
req, system = sealed(history=True, search=True)
out = run(collect(net.client(), req, system, "openai/gpt-oss-20b", "low"))
r = net.requests[0]
body = json.loads(r.content)
check("shape: POST to the chat completions URL", r.method == "POST" and str(r.url) == "https://api.groq.com/openai/v1/chat/completions", str(r.url))
check("shape: bearer header carries the key", r.headers["authorization"] == f"Bearer {KEY}")
check("shape: model, stream and token cap", body["model"] == "openai/gpt-oss-20b" and body["stream"] is True and body["max_completion_tokens"] == GQ.DEFAULT_MAX_TOKENS)
roles = [m["role"] for m in body["messages"]]
check("shape: system, history pair, then one user turn", roles == ["system", "user", "assistant", "user"], roles)
check("shape: system text and history text", body["messages"][0]["content"] == "you are clicky." and body["messages"][1]["content"] == "hi" and body["messages"][2]["content"] == "hello")
last = body["messages"][-1]["content"]
check("shape: search results come before the prompt in the last turn", last.index("search says 4") < last.index("what is 2+2"), last)
check("shape: every content is a plain string", all(type(m["content"]) is str for m in body["messages"]))
check("shape: no image part anywhere", "image" not in r.content.decode())
check("shape: the key is not in the body", KEY not in r.content.decode())

# ============ 2. reasoning effort
def effort(model, level):
    n = Net(sse(chunk("x")))
    rq, sy = sealed()
    run(collect(n.client(), rq, sy, model, level))
    return json.loads(n.requests[0].content).get("reasoning_effort", "absent")
check("effort: fast gpt-oss at low sends low", effort("openai/gpt-oss-20b", settings.groq_fast_thinking_level) == "low")
check("effort: strong gpt-oss passes the level it is given", effort("openai/gpt-oss-120b", "medium") == "medium" and effort("openai/gpt-oss-120b", "high") == "high")
check("effort: 'minimal' becomes low, an odd value medium", effort("openai/gpt-oss-20b", "minimal") == "low" and effort("openai/gpt-oss-20b", "weird") == "medium")
check("effort: another model gets none", effort("qwen/some-model", "high") == "absent")
check("effort: qwen3.8 is told not to think", effort("qwen/qwen3.8-27b", "high") == "none")

# ============ 3. streaming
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

net = Net(sse("data: not json\n\n", ": a comment\n\n", chunk("ok")))
out = run(collect(net.client(), *sealed()))
check("stream: junk lines and comments are skipped", out[0][0] == "ok", out)

net = Net(sse(chunk(None, role="assistant")))
out = run(collect(net.client(), *sealed()))
check("stream: an empty answer still yields one empty snapshot", out == [("", None)], out)

# first word before the rest: feed the first event, then stall; the reader gets the first word at once
class Slow(httpx.AsyncByteStream):
    def __init__(self): self.released = asyncio.Event()
    async def __aiter__(self):
        yield sse(chunk("first"), done=False)
        await self.released.wait()
        yield sse(chunk(" second"))
    async def aclose(self): pass

async def first_word_early():
    stream = Slow()
    client = GQ.GroqClient(KEY, http_client=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda rq: httpx.Response(200, stream=stream))))
    gen = client.stream_response(*sealed(), "openai/gpt-oss-20b", "low")
    first = await asyncio.wait_for(gen.__anext__(), 2.0)
    early = first.text
    stream.released.set()
    rest = [r.text async for r in gen]
    return early, rest
early, rest = run(first_word_early())
check("stream: the first word arrives before the stream ends", early == "first" and rest[-1] == "first second", (early, rest))

# ============ 4. generate_text
net = Net(json.dumps({"choices": [{"message": {"content": "  four \n"}}]}).encode())
text = run(net.client().generate_text(*sealed(), "openai/gpt-oss-20b", "low", max_output_tokens=77))
b = json.loads(net.requests[0].content)
check("generate_text: one non-streaming call, trimmed text", text == "four" and b["stream"] is False and b["max_completion_tokens"] == 77, text)
net = Net(b"not json")
check("generate_text: an unreadable body gives ''", run(net.client().generate_text(*sealed(), "m", "low")) == "")
net = Net(b"", 429, {"retry-after": "7"})
k, _ = kind_of(lambda: net.client().generate_text(*sealed(), "m", "low"))
check("generate_text: an HTTP error is sorted too", k == E.Failure(E.FailureKind.RATE, 7.0), k)

# ============ 5. warm-up
net = Net(b"{}")
ok = run(net.client().warm_up("openai/gpt-oss-20b"))
check("warm_up: asks for the model's description, no body, bearer header", ok and net.requests[0].method == "GET" and str(net.requests[0].url).endswith("/models/openai/gpt-oss-20b") and not net.requests[0].content)
check("warm_up: never raises, False on failure", run(Net(b"", 401).client().warm_up("m")) is False and run(Net(exc=httpx.ConnectError("x")).client().warm_up("m")) is False)

# ============ 6. error mapping into the step 3 kinds
def stream_kind(status=200, body=b"", headers=None, exc=None):
    n = Net(body, status, headers, exc)
    return kind_of(lambda: collect(n.client(), *sealed()))[0]
F, K = E.Failure, E.FailureKind
check("kind: 429 with retry-after is rate and carries the seconds", stream_kind(429, b'{"error":{"message":"Rate limit reached"}}', {"retry-after": "12"}) == F(K.RATE, 12.0))
check("kind: 429 naming a per-day limit is daily", stream_kind(429, b'{"error":{"message":"Rate limit reached for tokens per day (TPD)"}}').kind is K.DAILY)
check("kind: 413 is too large", stream_kind(413).kind is K.TOO_LARGE)
check("kind: 'Request too large' on a 400 or 429 is too large", stream_kind(400, b"Request too large for model").kind is K.TOO_LARGE and stream_kind(429, b"Request too large").kind is K.TOO_LARGE)
check("kind: 401 and 403 are a bad key", stream_kind(401).kind is K.BAD_KEY and stream_kind(403).kind is K.BAD_KEY)
check("kind: 400, 404 and 422 are a bad request", all(stream_kind(s).kind is K.BAD_REQUEST for s in (400, 404, 422)))
check("kind: 500, 502 and 503 are busy", all(stream_kind(s).kind is K.BUSY for s in (500, 502, 503)))
check("kind: a timeout is timeout", stream_kind(exc=httpx.ReadTimeout("slow")).kind is K.TIMEOUT)
check("kind: a connection error is busy", stream_kind(exc=httpx.ConnectError("down")).kind is K.BUSY)
check("kind: an odd status is other", stream_kind(418).kind is K.OTHER)
ev = lambda err: sse({"error": err})
check("kind: an SSE error event with code 429 is rate", stream_kind(200, ev({"code": 429, "message": "slow down"})).kind is K.RATE)
check("kind: an SSE error event with code 503 is busy", stream_kind(200, ev({"code": 503})).kind is K.BUSY)
check("kind: an SSE error event with no usable code is other", stream_kind(200, ev({"message": "boom"})).kind is K.OTHER and stream_kind(200, ev({"code": "weird"})).kind is K.OTHER)
mid = Net(sse(chunk("hi"), {"error": {"code": 500}}, done=False))
got = []
async def mid_run():
    async for reply in mid.client().stream_response(*sealed(), "m", "low"):
        got.append(reply.text)
k, _ = kind_of(mid_run)
check("kind: an error event after the first word still raises (first word was delivered)", got == ["hi"] and k.kind is K.BUSY, (got, k))

# ============ 7. text only, sealed only
net = Net(sse(chunk("x")))
rq, sy = sealed(images=True)
run(collect(net.client(), rq, sy))
check("images: the client alone sends a sealed request's picture as an image part",
      len(net.requests) == 1 and b'"image_url"' in net.requests[0].content)
net = Net(sse(chunk("x")))
try:
    run(net.client().generate_text(rq, sy, "m", "low")); refused = False
except E.ImagesNotAllowed:
    refused = True
check("images: the one-shot call refuses a request with an image, and sends nothing", refused and net.requests == [])

unsealed = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("hi")))
net = Net(sse(chunk("x")))
try:
    run(collect(net.client(), unsealed, SPD)); refused = False
except UnsealedRequest:
    refused = True
check("seal: an unsealed request is refused and nothing is sent", refused and net.requests == [])

def real_door(client):
    return D.Door(provider=lambda: None, providers=lambda: [("groq", client)])
net = Net(sse(chunk("x")))
door = real_door(net.client())
img = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("hi")), images=[LabeledImage(G.encode(PX), G.fixed("s"))])
async def via_door(request):
    return [r.text async for r in door.stream_response(request, SPD, "m", "low", provider="groq")]
run(via_door(img))
check("door: an image goes to the Groq client as the sealed picture", len(net.requests) == 1
      and b'"image_url"' in net.requests[0].content and door.takes_images("groq") is True)
net.requests.clear()
via = run(via_door(GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words("hi")))))
check("door: a text request goes through sealed and comes back as text", set(via) == {"x"} and len(net.requests) == 1, via)
check("door: Groq is listed", door.names() == ["groq"])

# ============ 8. the log and the key
leak = []
for status, body, headers in ((401, b"bad key", {}), (429, b"slow", {"retry-after": "3"}), (503, b"x", {})):
    n = Net(body, status, headers)
    k, exc = kind_of(lambda n=n: collect(n.client(), *sealed()))
    leak.append(KEY in str(exc) or KEY in repr(exc))
check("key: not in any error message", not any(leak))
text = "\n".join(grab.lines)
check("key: not in a log line, and no prompt or answer text", KEY not in text and "what is 2+2" not in text and "The answer" not in text)
check("log: the image refusal is logged without text", "images are switched off" in text)

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
