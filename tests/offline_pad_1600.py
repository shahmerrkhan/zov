"""Commit 4a's 1600x900 Groq pointing check (tests/live/groq_pad_1600.py), over a fake HTTP transport: no key, no
network, no screen.

Shows: the preview makes no call; at most 6 requests, Groq's chat endpoint only, no retry; the client is handed the
UNPADDED 1600x900 picture and sends 1600x1600; the point maps back with the reply's own scale; a missing scale, a
missing point or an error is a miss (5 of 5 with one missing is a fail); a 7th request and an unpadded picture are
refused before anything is sent; TRUSTED_SIZES is put back; neither the key nor the reply is printed or saved."""
import asyncio, base64, contextlib, io, json, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.join(sys.argv[1], "tests", "live"))
os.environ["GEMINI_API_KEY"] = "fake"
import httpx
from PIL import Image
import groq_pad_1600 as Q
from clicky.llm import door as D
from clicky.llm.providers import groq as GQ

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

KEY = "gsk_" + "Z" * 40
SECRET = "words-only-in-the-reply"
SENT, URLS = [], []
STATUS = [200]
MODE = ["right"]  # right | none (no tag on call 3) | high (a point on the wrong spot)
TMP = tempfile.mkdtemp(prefix="pad1600-")
Q.RESULT = os.path.join(TMP, "result.txt")

def answer_for(index):
    x, y = Q.CASES[index]
    w, h = Q.SIZE
    cx, cy = (round(x * w) + 90) * 1000 / w, (round(y * h) + 35) * 1000 / w  # y on the square (height = width)
    if MODE[0] == "none" and index == 2:
        return SECRET
    if MODE[0] == "high":
        return f"{SECRET} [POINT:50,50:save button]"
    return f"{SECRET} [POINT:{cx:.0f},{cy:.0f}:save button]"

def handler(request):
    SENT.append(json.loads(request.content))
    URLS.append(str(request.url))
    if STATUS[0] != 200:
        return httpx.Response(STATUS[0], json={"error": {"message": SECRET, "code": "nope"}})
    chunk = {"choices": [{"delta": {"content": answer_for(len(SENT) - 1)}, "finish_reason": "stop"}]}
    return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n")

def rig(max_calls=Q.MAX_CALLS):
    SENT.clear(); URLS.clear()
    return Q.CappedGroq(KEY, max_calls=max_calls, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

def probe(max_calls=Q.MAX_CALLS):
    c = rig(max_calls)
    lines = []
    rows = asyncio.run(Q.probe(D.Door(provider=lambda: None, providers=lambda: [("groq", c)]), c, apart_s=0,
                               out=lines.append))
    return rows, "\n".join(lines), c

def picture(body):
    url = body["messages"][-1]["content"][0]["image_url"]["url"]
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")

# the client's input: spy on the padding call
handed = []
real_padded = GQ._padded
def spy(request, model):
    handed.append((request.images[0].data.width, request.images[0].data.height, model))
    return real_padded(request, model)
GQ._padded = spy

out = io.StringIO()
with contextlib.redirect_stdout(out):
    codes = [Q.main([]), Q.main(["--run", "x"])]
text = out.getvalue()
check("without --run: nothing is called", codes == [0, 2] and not SENT and "No call was made" in text)
check("the preview shows the padding path",
      text.count("in 1600x900 -> out 1600x1600") == 6 and "scale 1.7778" in text, text.count("1600x1600"))
check("the preview put TRUSTED_SIZES back", GQ.TRUSTED_SIZES == frozenset())
check("the caps are 6 and the cases are 6", Q.MAX_CALLS == 6 and len(Q.CASES) == 6 and Q.SIZE == (1600, 900))

handed.clear()
rows, text, c = probe()
check("six calls, all to Groq's chat endpoint, none to anyone else",
      len(SENT) == 6 and c.calls == 6 and set(URLS) == {GQ.BASE_URL + "/chat/completions"}, len(SENT))
check("the client was handed the unpadded 1600x900, for the pointing model",
      handed == [(1600, 900, GQ.POINT_MODEL)] * 6 or handed == [(1600, 900, Q.settings.groq_vision_model)] * 6, handed[:1])
check("every picture sent is the 1600x1600 square", all(picture(b).size == (1600, 1600) for b in SENT))
check("black below the picture, the picture on top",
      all(max(picture(b).crop((0, 910, 1600, 1600)).getextrema()[i][1] for i in range(3)) < 10
          and min(picture(b).getpixel((5, 5))) > 200 for b in SENT))
check("the button is where it is on the wide picture",
      all(picture(b).getpixel((round(p[0] * 1600) + 5, round(p[1] * 900) + 5))[2] > 180
          for b, p in zip(SENT, Q.CASES)))
check("today's question, thinking off, one picture",
      all(b["messages"][-1]["content"][-1]["text"] == Q.P.QUESTION and b["reasoning_effort"] == "none"
          and sum(p["type"] == "image_url" for p in b["messages"][-1]["content"]) == 1 for b in SENT))
check("6 of 6 on the button, code read counted", len(rows) == 6 and all(r["inside"] for r in rows)
      and "on the button 6/6" in text, text.splitlines()[-2:])
check("the verdict is PASS only when the code was read too", Q.verdict(rows)[0] is (all(r["read"] for r in rows)))
check("the run says 6 Groq requests and 0 Gemini", "Groq requests sent: 6 (cap 6); Gemini calls: 0" in text)
check("TRUSTED_SIZES is put back", GQ.TRUSTED_SIZES == frozenset())
with open(Q.RESULT, encoding="utf-8") as f:
    saved = f.read()
check("a small result file with no key and no reply words",
      0 < len(saved) < 3000 and KEY not in saved and SECRET not in saved, len(saved))
check("never the key or the reply's words on screen", KEY not in text and SECRET not in text)

# the pass bar
good = [{"read": True, "inside": True, "error": ""}] * 6
check("verdict: 6 of 6 on the button and the code read is a pass", Q.verdict(good)[0])
check("verdict: 5 of 6 is a fail", not Q.verdict(good[:5] + [{"read": True, "inside": False, "error": ""}])[0])
check("verdict: 5 of 5 with one call missing is a fail", not Q.verdict(good[:5])[0])
check("verdict: on the button but the code not read is a fail",
      not Q.verdict(good[:5] + [{"read": False, "inside": True, "error": ""}])[0])

# the mapping and the misses
box = (160, 675, 340, 745)  # 1600x900: middle (250,710) -> 0-1000 (156, 789)
line, ok = Q.report("[POINT:156,444:save]", 1.7778, box)
check("a right answer on the square is on the button", ok and "mapped (156,789)" in line, line)
line, ok = Q.report("[POINT:156,444:save]", None, box)
check("a missing scale is a miss", ok is False and "no usable point_y_scale" in line, line)
for bad in (0, -1, "1.7", True):
    check(f"scale {bad!r} is a miss", Q.report("[POINT:156,444:save]", bad, box)[1] is False)
line, ok = Q.report("[POINT:156,789:save]", 1.7778, box)
check("a point in the black is a miss and said to be", ok is False and "in the black" in line, line)
line, ok = Q.report(SECRET, 1.7778, box)
check("no tag is a miss and the reply is not echoed", ok is False and "no tag" in line and SECRET not in line)

MODE[0] = "none"
rows, text, c = probe()
check("one missing point: 5 of 6 on the button is a FAIL",
      sum(r["inside"] for r in rows) == 5 and "on the button 5/6" in text and text.count("FAIL") >= 1
      and not Q.verdict(rows)[0], text.splitlines()[-2:])
MODE[0] = "high"
rows, text, c = probe()
check("wrong spots: 0 of 6, FAIL", sum(r["inside"] for r in rows) == 0 and "FAIL" in text)
MODE[0] = "right"

# an error is a miss, a stop is a stop
for status in (429, 401):
    STATUS[0] = status
    rows, text, c = probe()
    check(f"HTTP {status}: one call, then stop", len(SENT) == 1 and "stopped after 1" in text)
    check(f"HTTP {status}: a miss, no error body or key printed",
          rows[0]["inside"] is False and SECRET not in text and KEY not in text)
STATUS[0] = 503
rows, text, c = probe()
check("a busy server: each case tried once, never again, all misses",
      len(SENT) == 6 and all(r["error"] and not r["inside"] for r in rows) and not Q.verdict(rows)[0], len(SENT))
STATUS[0] = 200

# the cap and the picture check
rows, text, c = probe(max_calls=2)
check("the 3rd request is refused before it is sent", len(SENT) == 2 and c.calls == 2
      and all(r["error"] for r in rows[2:]), (len(SENT), c.calls))
c = rig()
async def seven():
    d = D.Door(provider=lambda: None, providers=lambda: [("groq", c)])
    try:
        with Q.trusted():
            for _ in range(7):
                req, _, _ = Q.request_for(Q.CASES[0])
                await Q.live.one_call(d, "groq", Q.settings.groq_vision_model, "none", req,
                                      Q.G.system_prompt(Q.G.fixed(Q.P.COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT)))
    finally:
        await d.aclose()
asyncio.run(seven())
check("seven tries in a row: only 6 leave", len(SENT) == 6 and c.calls == 6, len(SENT))

c = rig()
async def unpadded():
    d = D.Door(provider=lambda: None, providers=lambda: [("groq", c)])
    try:
        req, _, _ = Q.request_for(Q.CASES[0])  # TRUSTED_SIZES is empty here: the client does not pad
        return await Q.live.one_call(d, "groq", Q.settings.groq_vision_model, "none", req,
                                     Q.G.system_prompt(Q.G.fixed(Q.P.COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT)))
    finally:
        await d.aclose()
r = asyncio.run(unpadded())
check("an unpadded picture is refused before it is sent", not SENT and c.calls == 0 and r["error"], r["error"])
check("TRUSTED_SIZES is still empty", GQ.TRUSTED_SIZES == frozenset())

# a wrong model or a missing key: no call
Q.settings.groq_api_key, Q.settings.groq_vision_model, real = KEY, "some/other-model", Q.settings.groq_vision_model
SENT.clear()
with contextlib.redirect_stdout(io.StringIO()) as o:
    code = asyncio.run(Q.run())
check("a model the client does not pad for: refused, no call", code == 1 and not SENT and "No call was made" in o.getvalue())
Q.settings.groq_vision_model = real

print(f"{sum(PASS)}/{len(PASS)} passed")
