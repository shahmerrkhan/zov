"""The Groq pointing probe (tests/live/groq_point_probe.py), over a fake HTTP transport: no key, no network, no
screen.

Shows that a round is at most 6 calls and the two rounds 12, Groq only, one call per case with no retry, that a
bad key or a limit stops the run, that only made-up pictures are sent through the door, that the printed lines
hold the returned x,y and the true middle on both scales and never the key or the reply, and that the three
readings of a coordinate are worked out right."""
import asyncio, base64, io, json, os, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.join(sys.argv[1], "tests", "live"))
os.environ["GEMINI_API_KEY"] = "fake"
import contextlib
import httpx
from PIL import Image
import groq_point_probe as P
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
ANSWER = [SECRET + " [POINT:190,785:save button]"]

def handler(request):
    SENT.append(json.loads(request.content))
    URLS.append(str(request.url))
    if STATUS[0] != 200:
        return httpx.Response(STATUS[0], json={"error": {"message": SECRET, "code": "nope"}})
    chunk = {"choices": [{"delta": {"content": ANSWER[0]}, "finish_reason": "stop"}]}
    return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n")

def door(cls):
    c = cls(KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return D.Door(provider=lambda: None, providers=lambda: [("groq", c)])

def probe(name):
    SENT.clear(); URLS.clear()
    lines = []
    rows = asyncio.run(P.probe(name, door(P.live.SeeingGroq), door(P.Thinking), apart_s=0, out=lines.append))
    return rows, "\n".join(lines)

def picture(body):
    url = body["messages"][-1]["content"][0]["image_url"]["url"]
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))

def question(body):
    return body["messages"][-1]["content"][-1]["text"]

# ============ the plan of calls
check("two rounds of six, twelve in all", [len(P.CASES[r]) for r in "ab"] == [6, 6] and set(P.CASES) == {"a", "b"})
out = io.StringIO()
with contextlib.redirect_stdout(out):
    codes = [P.main([]), P.main(["--run"]), P.main(["--run", "c"])]
check("without --run a or b: nothing is called", codes == [0, 0, 0] and not SENT and "No call was made" in out.getvalue())

# ============ round A
rows, text = probe("a")
check("round A: six calls, all to Groq's chat endpoint",
      len(SENT) == 6 and set(URLS) == {GQ.BASE_URL + "/chat/completions"}, len(SENT))
check("round A: three square pictures, then three wide",
      [picture(b).size for b in SENT] == [P.SQUARE] * 3 + [P.WIDE] * 3)
check("round A: one drawn picture each, thinking off, today's question",
      all(sum(p["type"] == "image_url" for p in b["messages"][-1]["content"]) == 1 and b["reasoning_effort"] == "none"
          and "reasoning_format" not in b and question(b) == P.QUESTION for b in SENT))
check("round A: the button is drawn where the script says",
      all(picture(b).getpixel((round(p[0] * s[0]) + 5, round(p[1] * s[1]) + 5))[2] > 180
          for b, (s, p, _) in zip(SENT, P.CASES["a"])))
check("prints returned x,y beside the true middle on both scales",
      "returned (190,785)  true middle 0-1000 (190,785) pixels (190,785)" in text, text.splitlines()[0])
check("wide picture: the two scales differ", "true middle 0-1000 (170,799) pixels (218,575)" in text)
check("never the key or the reply's words", KEY not in text and SECRET not in text)

# ============ round B
rows, text = probe("b")
check("round B: six calls, wide pictures", len(SENT) == 6 and {picture(b).size for b in SENT} == {P.WIDE})
check("round B: three ask for pixels", all("pixels of this picture" in question(b) and "1280x720" in question(b)
                                           and b["reasoning_effort"] == "none" for b in SENT[:3]))
check("round B: three with thinking on and hidden",
      all(b["reasoning_effort"] == "low" and b["reasoning_format"] == "hidden" and question(b) == P.QUESTION
          for b in SENT[3:]))

# ============ failures: no retry, a limit or bad key stops
for status in (429, 401):
    STATUS[0] = status
    rows, text = probe("a")
    check(f"HTTP {status}: one call, then stop", len(SENT) == 1 and len(rows) == 1 and "stopped after 1" in text)
    check(f"HTTP {status}: no error body or key printed", SECRET not in text and KEY not in text)
STATUS[0] = 503
rows, text = probe("a")
check("a busy server: each case tried once, never again", len(SENT) == 6 and all(r["error"] for r in rows), len(SENT))
STATUS[0] = 200

# ============ odd answers
ANSWER[0] = SECRET + " [POINT:0.17,0.8:save]"
rows, text = probe("a")
check("a tag the parser can't read is shown as written", "returned [POINT:0.17,0.8:save]" in text and SECRET not in text)
ANSWER[0] = SECRET
rows, text = probe("a")
check("no tag: said so", "returned no tag" in text and SECRET not in text)

# ============ the three readings
box = (128, 540, 308, 610)  # middle (218,575) pixels = (170.3,798.6) on 0-1000
as_pixels = P.readings(218, 575, P.WIDE, box)
check("a pixel answer is on the button only when read as pixels",
      as_pixels["pixels"][1] and as_pixels["pixels"][0] < 1 and not as_pixels["0-1000"][1])
scaled = P.readings(170, 799, P.WIDE, box)
check("a 0-1000 answer is on the button only when read that way", scaled["0-1000"][1] and not scaled["pixels"][1])
check("a swapped answer is on the button only when swapped",
      P.readings(799, 170, P.WIDE, box)["swapped"][1] and not P.readings(799, 170, P.WIDE, box)["0-1000"][1])

print(f"{sum(PASS)}/{len(PASS)} passed")
