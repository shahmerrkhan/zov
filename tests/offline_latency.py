"""The latency changes: the Gemini connection is kept open between questions, Write drafts use
low thinking on the fast model, the placement screenshot is smaller, common desktop apps never
cost a browser question, and each stage leaves a timing line (numbers only).
Fakes only; no network (the Gemini client is built but never used)."""
import asyncio, inspect, io, logging, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from google.genai import types
from clicky.llm import gemini as G, model_router as R
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage
from clicky.writing import browsers as B, fields as F
from clicky.writing.target import WritingTarget
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
RECORDS = []
class Keep(logging.Handler):
    def emit(self, record): RECORDS.append(record.getMessage())
logging.getLogger().addHandler(Keep(level=logging.DEBUG)); logging.getLogger().setLevel(logging.DEBUG)
M = "zqxmarker"

# ---------- 1. the connection stays open
client = G.GeminiClient("fake")
pool = client._client._api_client._async_httpx_client._transport._pool
check("an idle Gemini connection is kept for 120 s (httpx alone drops it after 5 s)",
      G.KEEPALIVE_S == 120.0 and pool._keepalive_expiry == 120.0, pool._keepalive_expiry)
asyncio.run(client.aclose())

# ---------- 2. the router: thinking per mode, timing
class Limits:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass
class Stream:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """A fake client: records the thinking level per call; answers after `first_s`, in two chunks."""
    def __init__(self, first_s=0.05, fail=()): self.calls, self.first_s, self.fail = [], first_s, list(fail)
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.calls.append((model, thinking_level))
        if self.fail and self.fail.pop(0):
            await asyncio.sleep(10)
        await asyncio.sleep(self.first_s)
        yield GeminiReply(text=f"Hello {M}")
        await asyncio.sleep(0.05)
        yield GeminiReply(text=f"Hello {M} there", finish_reason=types.FinishReason.STOP)
def router(client, fast_timer=0.2):
    return R.ModelRouter(client=client, fast=R.ModelChoice("fast", "fast-m", "medium", fast_timer),
                         strong=R.ModelChoice("strong", "strong-m", "high", 1.0), strong_on_request_timeout_s=1.0,
                         limits=Limits())
def ask(client, **kw):
    req = GeminiRequest(user_prompt=f"secret {M}", images=[LabeledImage(b"x", "s")])
    return asyncio.run(router(client).answer(req, "sys", lambda t: None, lambda s: None, **kw))
c = Stream(); a = ask(c, fast_tries=2)
check("Write drafts: the fast model thinks at 'low'", c.calls == [("fast-m", "low")] and R.DRAFT_THINKING_LEVEL == "low", c.calls)
c = Stream(); ask(c)
check("Vision: the fast model keeps its configured thinking level", c.calls == [("fast-m", "medium")], c.calls)
c = Stream(fail=[True, True]); a = ask(c, fast_tries=2)
check("Write drafts: fast (low) twice, then the strong model at its own level",
      c.calls == [("fast-m", "low"), ("fast-m", "low"), ("strong-m", "high")], c.calls)
c = Stream(); ask(c, prefer_strong=True, fast_tries=2)
check("the strong button: the strong model first, at its own level", c.calls == [("strong-m", "high")], c.calls)
RECORDS.clear()
c = Stream(first_s=0.1); a = ask(c)
check("the answer carries its timing: first word and total", a.first_word_s is not None and 0.08 < a.first_word_s < 0.3
      and a.total_s >= a.first_word_s + 0.04, (a.first_word_s, a.total_s))
line = next((r for r in RECORDS if "answered: first word after" in r), "")
check("one timing line per answer: model, thinking, first word, total, sizes", "fast-m (fast, thinking medium)" in line
      and "1 image(s)" in line and "characters" in line, line)
check("the timing line has no answer or question text", M not in "".join(RECORDS))

# ---------- 3. the placement screenshot is smaller
from clicky import state as S
import gate_fakes; gate_fakes.install(S)  # B3: the working window checked clear (fake)
src = inspect.getsource(S.CompanionStateMachine._capture_target_window)
check("the where-to-type screenshot is taken at 1280 px, quality 75", (S.PLACE_SHOT_LONG_SIDE, S.PLACE_SHOT_QUALITY) == (1280, 75)
      and "max_long_side=PLACE_SHOT_LONG_SIDE" in src and "jpeg_quality=PLACE_SHOT_QUALITY" in src)
vsrc = inspect.getsource(S.CompanionStateMachine._capture_without_clicky)
check("a Vision screenshot keeps its full size (answers and pointing unchanged)", "max_long_side" not in vsrc and "jpeg_quality" not in vsrc)
from PIL import Image, ImageDraw
import random
random.seed(3)
im = Image.new("RGB", (1920, 1080), (250, 250, 250)); d = ImageDraw.Draw(im)
for y in range(0, 1080, 18):
    for x in range(20, 1800, 90): d.text((x, y), "".join(random.choice("abcdefgh ijkl") for _ in range(11)), fill=(40, 40, 40))
def enc(side, q):
    s = side / max(im.size); i = im.resize((int(im.size[0] * s), int(im.size[1] * s)), Image.Resampling.LANCZOS)
    b = io.BytesIO(); i.save(b, format="JPEG", quality=q); return len(b.getvalue())
old, new = enc(1600, 80), enc(S.PLACE_SHOT_LONG_SIDE, S.PLACE_SHOT_QUALITY)
check("that upload is at least a quarter lighter on a text-heavy screen", new < old * 0.75, f"{old // 1024} KB → {new // 1024} KB")

# ---------- 4. common desktop apps never cost a browser question
class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self): self.calls = 0
    async def generate_text(self, *a, **k): self.calls += 1; return '{"browser": true}'
gem = Gem(); bc = B.BrowserCheck(lambda: gem, "fast", Limits())
for cls in ("Mousepad", "Slack", "discord", "Xfce4-terminal", "Thunar", "libreoffice-writer", "Code", "thunderbird", "jetbrains-pycharm-ce"):
    r = asyncio.run(bc(cls, "t"))
    check(f"{cls!r}: not a browser, and Gemini isn't asked", r is False and bc.known(cls) is False and gem.calls == 0)
check("an unknown class is still asked (once)", asyncio.run(bc("Mystery", "t")) is True and gem.calls == 1)
check("no browser is on the not-a-browser list", not any(B.listed(c) for c in B.NOT_BROWSER_CLASSES),
      [c for c in B.NOT_BROWSER_CLASSES if B.listed(c)])

# ---------- 5. the check's timing lines
def screens(): return [CapturedScreen(MonitorInfo(1, 0, 0, 1200, 800), b"\xff\xd8" + b"x" * 4096, 1200, 800, True)]
async def capture(): return screens()
box = F.Field("0:1", "text", "editor", "", True, True, 20, 60, 600, 400, True, f"old {M}", 4 + len(M))
async def fields_of(pid): return [box]
class Plan:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        return '{"status": "go", "why": "", "steps": [{"box": 1, "do": "add_end", "what": "message", "main": true, "text": "hi"}]}'
RECORDS.clear()
t = WritingTarget(51, 5151, "Mousepad", f"notes {M}", 0, 0, 1200, 800)
r = asyncio.run(F.check_plan(f"draft {M}", __import__("gate_fakes").words(f"req {M}"), t, Plan(), "fast", "strong", Limits(), capture, fields_of))
check("the check logs how long the boxes took", any("the boxes were listed in" in x for x in RECORDS))
check("the check logs the screenshot's size and time", any("screenshot (4 KB) and buttons ready in" in x for x in RECORDS), [x for x in RECORDS if "screenshot" in x])
check("the check logs its total time and outcome", any("the check took" in x and "(go)" in x for x in RECORDS))
check("none of the timing lines carries text from the draft, request, title or box", M not in "".join(RECORDS))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
