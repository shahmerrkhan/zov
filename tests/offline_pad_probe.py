"""The Groq padding probe (tests/live/groq_pad_probe.py), over a fake HTTP transport: no key, no network, no
screen.

Shows at most 6 calls, Groq only, one per case with no retry, that a bad key or a limit stops the run, that the
picture sent is the made-up wide one with black below it, that the returned point is mapped back to the original,
and that neither the key nor the reply is printed."""
import asyncio, base64, io, json, os, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.join(sys.argv[1], "tests", "live"))
os.environ["GEMINI_API_KEY"] = "fake"
import contextlib
import httpx
from PIL import Image
import groq_pad_probe as Q
from clicky.llm import door as D
from clicky.llm.providers import groq as GQ

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

KEY = "gsk_" + "Q" * 40
SECRET = "words-only-in-the-reply"
SENT, URLS = [], []
STATUS = [200]
ANSWER = [SECRET + " [POINT:170,449:save button]"]

def handler(request):
    SENT.append(json.loads(request.content))
    URLS.append(str(request.url))
    if STATUS[0] != 200:
        return httpx.Response(STATUS[0], json={"error": {"message": SECRET, "code": "nope"}})
    chunk = {"choices": [{"delta": {"content": ANSWER[0]}, "finish_reason": "stop"}]}
    return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n")

def probe():
    SENT.clear(); URLS.clear()
    c = Q.live.SeeingGroq(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    lines = []
    rows = asyncio.run(Q.probe(D.Door(provider=lambda: None, providers=lambda: [("groq", c)]), apart_s=0,
                               out=lines.append))
    return rows, "\n".join(lines)

def picture(body):
    url = body["messages"][-1]["content"][0]["image_url"]["url"]
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")

out = io.StringIO()
real_from_mask = Q.G.from_mask
with contextlib.redirect_stdout(out):
    codes = [Q.main([]), Q.main(["--run", "x"])]
check("without --run: nothing is called", codes == [0, 0] and not SENT and "No call was made" in out.getvalue())

rows, text = probe()
check("six calls, all to Groq's chat endpoint",
      len(SENT) == 6 and set(URLS) == {GQ.BASE_URL + "/chat/completions"}, len(SENT))
check("three places, each twice", Q.CASES == list(Q.P.PLACES) * 2)
check("every picture is the 1280x1280 square", all(picture(b).size == (1280, 1280) for b in SENT))
check("black below the picture, the picture itself on top",
      all(max(picture(b).crop((0, 728, 1280, 1280)).getextrema()[i][1] for i in range(3)) < 10
          and min(picture(b).getpixel((5, 5))) > 200 and min(picture(b).getpixel((1274, 712))) > 200 for b in SENT))
check("the button is where it is on the wide picture",
      all(picture(b).getpixel((round(p[0] * 1280) + 5, round(p[1] * 720) + 5))[2] > 180
          for b, p in zip(SENT, Q.CASES)))
check("today's question, thinking off, one picture",
      all(b["messages"][-1]["content"][-1]["text"] == Q.P.QUESTION and b["reasoning_effort"] == "none"
          and sum(p["type"] == "image_url" for p in b["messages"][-1]["content"]) == 1 for b in SENT))
check("the gate's function is put back", Q.G.from_mask is real_from_mask)
check("never the key or the reply's words", KEY not in text and SECRET not in text)

check("mapping: x kept, y scaled by 1280/720", Q.map_back(170, 450) == (170, 800), Q.map_back(170, 450))
box = (128, 540, 308, 610)  # middle (170,799) on the original = (170,449) on the square
line, inside = Q.report("[POINT:170,449:save]", box)
check("a right answer on the square is on the button", inside and "mapped (170,798)" in line, line)
line, inside = Q.report("[POINT:170,799:save]", box)
check("a point in the black is said to be", inside is False and "in the black" in line, line)
line, inside = Q.report(SECRET, box)
check("no tag: said so", inside is None and "returned no tag" in line and SECRET not in line)

for status in (429, 401):
    STATUS[0] = status
    rows, text = probe()
    check(f"HTTP {status}: one call, then stop", len(SENT) == 1 and "stopped after 1" in text)
    check(f"HTTP {status}: no error body or key printed", SECRET not in text and KEY not in text)
STATUS[0] = 503
rows, text = probe()
check("a busy server: each case tried once, never again", len(SENT) == 6 and all(r["error"] for r in rows), len(SENT))

print(f"{sum(PASS)}/{len(PASS)} passed")
