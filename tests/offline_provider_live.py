"""The live check's --groq-images switch (tests/live/provider_live.py), over a fake HTTP transport: no key, no
network, no screen.

Shows at most 5 calls, Groq pictures only, no Gemini client, the same pass rule and stop at the first failure,
no retry, and a saved file without the key or the reply."""
import io, json, os, re, sys, tempfile
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.join(sys.argv[1], "tests", "live"))
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["GROQ_API_KEY"] = KEY = "gsk_" + "Q" * 40
os.environ["GROQ_VISION_MODEL"] = "qwen/qwen3.8-27b"
import contextlib
from pathlib import Path
import httpx
import provider_live as L
from clicky.llm.providers import groq as GQ

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

L.settings.groq_api_key, L.settings.groq_vision_model = KEY, "qwen/qwen3.8-27b"
SECRET = "words-only-in-the-reply"
SENT, URLS, CODES = [], [], []
STATUS = [200]
WRONG_FROM = [99]  # the first call number that gets a wrong answer

def handler(request):
    SENT.append(json.loads(request.content))
    URLS.append(str(request.url))
    if STATUS[0] != 200:
        return httpx.Response(STATUS[0], json={"error": {"message": SECRET, "code": "nope"}})
    answer = SECRET + (" " + CODES[-1] if len(SENT) < WRONG_FROM[0] else "") + " [POINT:100,100:save]"
    chunk = {"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}
    return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n")

class Faked(L.SeeingGroq):
    def __init__(self, key):
        super().__init__(key, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

drawn = L.made_up_screen
def remember():
    out = drawn()
    CODES.append(out[1])
    return out

def no_gemini(*a, **k):
    raise AssertionError("a Gemini client was built")

L.SeeingGroq, L.made_up_screen, L.GeminiClient = Faked, remember, no_gemini
L.APART_S = {"groq": 0, "gemini": 0}
L.RESULT_FILE = Path(tempfile.mkdtemp()) / ".claude" / "result.txt"

def main(*args):
    SENT.clear(); URLS.clear()
    sys.argv = ["provider_live.py", *args]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = L.main()
    return code, out.getvalue()

code, text = main("--groq-images")
check("without --run: nothing is called or written",
      code == 0 and not SENT and "No call was made" in text and not L.RESULT_FILE.exists())

code, text = main("--run", "--groq-images")
saved = L.RESULT_FILE.read_text()
check("five calls, all to Groq's chat endpoint",
      code == 0 and len(SENT) == 5 and set(URLS) == {GQ.BASE_URL + "/chat/completions"}, len(SENT))
check("each is one picture with the vision model",
      all(b["model"] == "qwen/qwen3.8-27b"
          and sum(p["type"] == "image_url" for p in b["messages"][-1]["content"]) == 1 for b in SENT))
check("5 of 5 saved and shown", "groq images: PASSED 5 of 5" in saved and "groq images: PASSED 5 of 5" in text)
check("the file holds the five result lines", len(re.findall(r"^groq +image .* pass ", saved, re.M)) == 5)
check("nothing about Gemini or text tries", "gemini" not in saved and not re.search(r"^groq +text", saved, re.M))
check("no key or reply in the file or on screen", all(KEY not in t and SECRET not in t for t in (saved, text)))

WRONG_FROM[0] = 3
code, text = main("--run", "--groq-images")
check("a wrong answer stops the picture run, no retry", code == 1 and len(SENT) == 3, len(SENT))
check("the file says not passed", "NOT passed (2 of 5)" in L.RESULT_FILE.read_text())
WRONG_FROM[0] = 99

for status in (429, 401, 503):
    STATUS[0] = status
    code, text = main("--run", "--groq-images")
    saved = L.RESULT_FILE.read_text()
    check(f"HTTP {status}: one call, never again", code == 1 and len(SENT) == 1, len(SENT))
    check(f"HTTP {status}: no error body or key saved", SECRET not in saved and KEY not in saved)
STATUS[0] = 200

check("the full run's plan is unchanged: 3 text, 2 strong, 5 pictures",
      [t[0] for t in L.tries("groq")] == ["text"] * 3 + ["text strong"] * 2 + ["image"] * 5)

print(f"{sum(PASS)}/{len(PASS)} passed")
