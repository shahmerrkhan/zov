"""Groq image support (plan-providers step 8; on since commit 4b).

The real door and the real Groq client over a fake HTTP transport: no key, no network, no screen. Shows that
- as shipped, a streamed answer takes the sealed pictures, but the one-shot small call (generate_text) still
  refuses an image, at the door's client and the client alone, nothing sent,
- each sealed JPEG goes as a base64 data URL with its label, the reply cap is 2048, qwen is told not to think,
  and the door's redaction still applies,
- an unsealed request is refused."""
import asyncio, base64, json, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
import httpx
from PIL import Image
from clicky.config import settings
from clicky.llm import door as D
from clicky.llm.gemini import GeminiRequest, LabeledImage, UnsealedRequest
from clicky.llm.providers import errors as E, groq as GQ
from clicky.privacy import gate as G

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def run(coro): return asyncio.run(coro)

KEY = "gsk_" + "Q" * 40
CARD = "4111 1111 1111 1111"
SPD = G.plain_system_prompt("you are clicky.")
PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)
JPEGS = [G.encode(PX), G.encode(G.from_mask(Image.new("RGB", (32, 32), (200, 0, 0)), (0, 0), True))]
MODEL = "qwen/qwen3.8-27b"

def request(images=2):
    req = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words(f"what is this {CARD}")))
    req.images = [LabeledImage(JPEGS[n], G.fixed(f"screen{n + 1}")) for n in range(images)]
    req.search_context = G.search_text("search says 4")
    return req

SENT = []
def handler(r):
    SENT.append(json.loads(r.content))
    if SENT[-1]["stream"]:
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"seen"},"finish_reason":"stop"}]}\n\n')
    return httpx.Response(200, json={"choices": [{"message": {"content": "seen"}}]})

class Seeing(GQ.GroqClient):
    TAKES_IMAGES = True  # only in this test

def client(cls=GQ.GroqClient):
    return cls(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

def door(c): return D.Door(provider=lambda: None, providers=lambda: [("groq", c)])

async def stream(d, req, model=MODEL):
    return [r.text async for r in d.stream_response(req, SPD, model, "low", provider="groq")]

def refused(coro):
    try:
        run(coro)
    except (E.ImagesNotAllowed, UnsealedRequest):
        return True
    return False

def sealed(images=1):
    checked, system = G.check_request(request(images), SPD)
    G.seal(checked, system)
    return checked, system

# ============ as shipped: pictures on for streamed answers, off for the small one-shot call
check("config: the screenshot model setting", settings.groq_vision_model == MODEL)
check("images are on (4b): the class declares it and the door lets a picture through to Groq",
      GQ.GroqClient.TAKES_IMAGES is True and door(client()).takes_images("groq"))
SENT.clear()
shipped = run(stream(door(client()), request(1)))
check("door: a streamed image request reaches Groq with the picture (the shipped class, no subclass)",
      set(shipped) == {"seen"} and len(SENT) == 1 and any(p["type"] == "image_url" for p in SENT[0]["messages"][-1]["content"]))
SENT.clear()
check("door: a non-streamed one (a small check) is refused", refused(door(client()).generate_text(request(), SPD, MODEL, "low", provider="groq")) and not SENT)
check("client alone: a sealed image request to the one-shot call is refused",
      refused(client().generate_text(*sealed(), MODEL, "low")) and not SENT)

# ============ the picture format (the test subclass is kept from before the switch went on)
SENT.clear()
out = run(stream(door(client(Seeing)), request()))
body = SENT[0]
content = body["messages"][-1]["content"]
check("on: the answer comes back", set(out) == {"seen"}, out)
check("on: image, label, image, label, search, prompt, in that order",
      [p["type"] for p in content] == ["image_url", "text", "image_url", "text", "text", "text"]
      and [content[1]["text"], content[3]["text"], content[4]["text"]] == ["screen1", "screen2", "search says 4"])
urls = [content[0]["image_url"]["url"], content[2]["image_url"]["url"]]
check("on: each image is exactly the sealed JPEG, as a base64 data URL",
      all(u.startswith("data:image/jpeg;base64,") for u in urls)
      and [base64.b64decode(u.split(",", 1)[1]) for u in urls] == [bytes(j) for j in JPEGS])
check("on: the door's redaction still hides the card number", CARD not in json.dumps(body) and "[hidden]" in content[-1]["text"])
check("on: reply cap 2048", body["max_completion_tokens"] == GQ.IMAGE_MAX_TOKENS == 2048)
check("on: qwen is told not to think", body["reasoning_effort"] == "none")
SENT.clear()
run(door(client(Seeing)).generate_text(request(0), SPD, MODEL, "low", max_output_tokens=100, provider="groq"))
check("on: a smaller cap stays smaller", SENT[0]["max_completion_tokens"] == 100)
SENT.clear()
run(stream(door(client(Seeing)), request(0), "openai/gpt-oss-20b"))
check("on: a text request stays a plain string with the usual cap",
      isinstance(SENT[0]["messages"][-1]["content"], str) and SENT[0]["max_completion_tokens"] == GQ.DEFAULT_MAX_TOKENS)
SENT.clear()
unsealed = request()
check("on: an unsealed request is still refused", refused(client(Seeing).generate_text(unsealed, SPD, MODEL, "low")) and not SENT)

print(f"{sum(PASS)}/{len(PASS)} passed")
