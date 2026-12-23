"""Speed work on the where-to-type check: image detail, reply cap, window crop, stage timeouts,
the 1.8 s second request (the race), the warm connection.

Fakes only: fake Gemini, fake screenshots, fake field lists, a fake typer that counts typing calls.
Nothing is clicked, typed or captured on the real desktop. No network."""
import asyncio, json, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from google.genai import errors, types
from clicky.llm import gemini as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.writing import fields as F
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# --- fakes
def screens():
    return [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(1), 1600, 900, True)]
async def capture_ok(): return screens()
def field(id, name, multi=False, focused=False, x=100, y=100, w=600, h=30, text=""):
    return F.Field(id, "entry" if not multi else "text", name, "", multi, focused, x, y, w, h, True, text, len(text))
GMAIL = [field("0:1", "To recipients", focused=True, y=200), field("0:2", "Subject", y=240),
         field("0:3", "Message Body", multi=True, y=290, h=400)]
async def fields_ok(pid): return list(GMAIL)
class Limits:
    def __init__(self, limited=()): self.limited = set(limited)
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)
def api_error(code, details=None):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "S", "details": details or []}})
class Models:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Each model gets a list of scripted behaviours, one per call: a reply string, an exception,
    or (delay_s, reply-or-exception)."""
    def __init__(self, **by): self.by, self.calls = {k: list(v) if isinstance(v, list) else [v] for k, v in by.items()}, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(dict(model=model, t=time.monotonic(), cap=max_output_tokens, detail=request.image_detail,
                               images=len(request.images)))
        script = self.by.get(model, [""])
        b = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(b, tuple):
            await asyncio.sleep(b[0]); b = b[1]
        if isinstance(b, BaseException): raise b
        return b

WIN = WritingTarget(77, 4242, "Google-chrome", "Inbox - Gmail", 0, 0, 1920, 1080)
DRAFT, REQ = "I'll be there by 5.", "tell sam I'll be there by 5"
def go(*steps):
    return json.dumps(dict(status="go", why="", name_on_screen=None, steps=list(steps)))
BODY = {"box": 3, "do": "type", "what": "message", "main": True, "text": "Hey Sam,\n\nI'll be there by 5."}

# ============ step 2: medium image detail
r = G.GeminiRequest("q", images=[G.LabeledImage(b"x", "l")], image_detail="medium")
check("detail: medium maps to MEDIA_RESOLUTION_MEDIUM", G._media_resolution(r) == types.MediaResolution.MEDIA_RESOLUTION_MEDIUM)
check("detail: no images → no setting sent", G._media_resolution(G.GeminiRequest("q", image_detail="medium")) is None)
check("detail: not asked → Gemini's default", G._media_resolution(G.GeminiRequest("q", images=[G.LabeledImage(b"x", "l")])) is None)
check("detail: the check's setting is medium", F.IMAGE_DETAIL == "medium")
m = Models(fast=go(BODY))
res = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, m, "fast", "strong", Limits(), capture_ok, fields_ok))
check("detail: the check asks for medium detail", res.status == F.GO and m.calls[0]["detail"] == "medium", m.calls)
m2 = Models(fast='{"piece": 2}')
asyncio.run(F.match_piece([F.Step("a", "subject"), F.Step("b", "message")], GMAIL[1], WIN, m2, "fast", Limits(), res.images))
check("detail: the click-wait match asks for medium detail too", m2.calls and m2.calls[0]["detail"] == "medium", m2.calls)

# a real GenerateContentConfig carries it (the SDK accepts the field)
cfg = types.GenerateContentConfig(media_resolution=G._media_resolution(r))
check("detail: the SDK config takes it", cfg.media_resolution == types.MediaResolution.MEDIA_RESOLUTION_MEDIUM)

# ============ step 5: the reply cap
m = Models(fast=go(BODY))
asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, m, "fast", "strong", Limits(), capture_ok, fields_ok, max_output_tokens=8192))
check("cap: the check passes MAX_TOKENS to Gemini", m.calls[0]["cap"] == 8192, m.calls)
m = Models(fast=go(BODY))
asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, m, "fast", "strong", Limits(), capture_ok, fields_ok))
check("cap: default is high (8192), not the short 1024", m.calls[0]["cap"] == 8192, m.calls)
import inspect
from clicky import state as ST
src = inspect.getsource(ST.CompanionStateMachine._place_and_type) + inspect.getsource(ST.CompanionStateMachine._place_and_type_in)
check("cap: Clicky passes settings.max_tokens", "max_output_tokens=settings.max_tokens" in src)

# ============ step 1: crop to the target window
from clicky.screen import capture as C
mons = [MonitorInfo(1, 0, 0, 1920, 1080), MonitorInfo(2, 1920, 0, 1920, 1080)]
check("clip: window fully on screen → unchanged", C.clip_to_desktop(100, 50, 800, 600, mons) == (100, 50, 800, 600))
check("clip: window hanging off the left/top → only the visible part", C.clip_to_desktop(-200, -30, 800, 600, mons) == (0, 0, 600, 570))
check("clip: window across two monitors → both parts", C.clip_to_desktop(1500, 100, 1000, 500, mons) == (1500, 100, 1000, 500))
check("clip: window hanging off the right edge", C.clip_to_desktop(3500, 100, 800, 500, mons) == (3500, 100, 340, 500))
check("clip: window fully off screen → None", C.clip_to_desktop(5000, 100, 800, 500, mons) is None)
check("clip: zero size → None", C.clip_to_desktop(10, 10, 0, 500, mons) is None)
check("clip: no monitors → None", C.clip_to_desktop(10, 10, 100, 100, []) is None)

from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
from clicky.ui.overlay import Overlay
ov = Overlay(); sm = st.CompanionStateMachine(ov)
regions, whole = [], []
def fake_region(x, y, w, h, *a, **k):
    regions.append((x, y, w, h))
    return CapturedScreen(MonitorInfo(1, x, y, w, h), __import__("gate_fakes").jpeg(2), 1600, 900, True, is_user_region=True)
st.cleared_region = fake_region
st.cleared_screens = lambda i: whole.append(i) or screens()
st.enumerate_monitors = lambda: mons
moved = WritingTarget(77, 4242, "Google-chrome", "Inbox - Gmail", 300, 200, 1200, 700)
st.refresh_target = lambda t: moved
loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
shots = loop.run_until_complete(sm._capture_target_window(WIN))
check("crop: Clicky grabs the window's current place (refreshed), not the whole screen",
      regions == [(300, 200, 1200, 700)] and whole == [], (regions, whole))
check("crop: one image, labelled as screen 1 (not as a user-picked area)",
      len(shots) == 1 and shots[0].label_for_model() == "screen1 — primary focus", shots[0].label_for_model() if shots else None)
regions.clear()
st.refresh_target = lambda t: WritingTarget(77, 4242, "Google-chrome", "x", 6000, 0, 800, 600)
shots = loop.run_until_complete(sm._capture_target_window(WIN))
check("crop: window off screen → the whole screen, as before", regions == [] and len(whole) == 1 and len(shots) == 1)
whole.clear()
shots = loop.run_until_complete(sm._capture_target_window(None))
check("crop: no window → the whole screen", regions == [] and len(whole) == 1)
whole.clear()
st.refresh_target = lambda t: moved

# positions on the crop: box centres and model points are measured against the window, not the screen
crop = [CapturedScreen(MonitorInfo(1, 300, 200, 1200, 700), __import__("gate_fakes").jpeg(2), 1600, 933, True)]
async def capture_crop(): return crop
boxes = [field("0:1", "To recipients", focused=True, x=400, y=250, w=600, h=30),
         field("0:3", "Message Body", multi=True, x=400, y=400, w=1000, h=400)]
async def fields_crop(pid): return list(boxes)
class Seen(Models):
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def generate_text(self, request, *a, **k):
        self.prompt = request.user_prompt
        return await super().generate_text(request, *a, **k)
POINT = {"point": [500, 950], "screen": 1, "do": "type", "what": "message", "main": True, "text": "hi"}
m = Seen(fast=go(POINT))
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), moved, m, "fast", "strong", Limits(), capture_crop, fields_crop))
# To box centre (700, 265) → ((700-300)/1199*1000, (265-200)/699*1000) = (334, 93)
check("crop: a box's centre is described on the crop", "screen1 at (334, 93)" in m.prompt, m.prompt.splitlines()[3:5])
gx, gy = crop[0].global_point_from_normalized(500, 950)
check("crop: a model point maps back inside the window", r.status == F.GO and r.steps[0].place.point == (gx, gy) and 300 <= gx < 1500 and 200 <= gy < 900, (r.status, r.steps and r.steps[0].place))
POINT2 = dict(POINT, point=[334, 93])
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), moved, Models(fast=go(POINT2)), "fast", "strong", Limits(), capture_crop, fields_crop))
check("crop: a point on a listed box is reached through accessibility", r.status == F.GO and r.steps[0].place.field is not None and r.steps[0].place.field.name == "To recipients")
check("crop: the click wait gets the crop", r.images and r.images[0].data == __import__("gate_fakes").jpeg(2))
import inspect
check("crop: the check is wired to the window capture", "_capture_target_window(target, look)" in inspect.getsource(st.CompanionStateMachine._place_and_type_in))

# ============ step 3: the bubble line when the click wait starts
from clicky.writing import fill as FL
seen_lines = []
async def fake_click_wait(steps, poll, replies, match, type_into, on_status, wait_s):
    seen_lines.append(sm._overlay._bubble._explain.text())
    return FL.WaitOutcome(rest=list(steps), ended="done")
async def fake_clip(text): return True
real_click_wait, real_clip = st.click_wait, st.set_clipboard_text
st.click_wait, st.set_clipboard_text = fake_click_wait, fake_clip
one = [F.Step(DRAFT, "the text", main=True)]
loop.run_until_complete(sm._click_wait(one, F.CheckResult(F.UNSURE, steps=one, no_plan=True)))
check("too slow: the bubble says Gemini was too slow (its own constant)",
      seen_lines[-1] == F.TOO_SLOW_TEXT == "Gemini was too slow to place the text. Click the box you want and reply done.", seen_lines)
loop.run_until_complete(sm._click_wait(one, F.CheckResult(F.UNSURE, steps=one)))
check("unsure (one box): the old wording stays",
      seen_lines[-1] == 'Not sure which box this goes in. Click the box, then reply "done" in the input box.', seen_lines[-1])
two = [F.Step("Hi", "subject"), F.Step(DRAFT, "message", main=True)]
loop.run_until_complete(sm._click_wait(two, F.CheckResult(F.UNSURE, steps=two)))
check("unsure (several boxes): the old wording stays", seen_lines[-1].startswith("Not sure which boxes these go in."), seen_lines[-1])
st.click_wait, st.set_clipboard_text = real_click_wait, real_clip
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, Models(fast=RuntimeError("a"), strong=RuntimeError("b")), "fast", "strong",
                             Limits(), capture_ok, fields_ok, 0.1, 0.1, retry_timeout_s=0.1))
check("too slow: a check with no plan is marked no_plan", r.status == F.UNSURE and r.no_plan and r.why)
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, Models(fast='{"status": "unsure", "why": "", "steps": []}'), "fast", "strong",
                             Limits(), capture_ok, fields_ok, 0.1, 0.1, retry_timeout_s=0.1))
check("unsure from the model is not marked no_plan", r.status == F.UNSURE and not r.no_plan)
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, Models(fast="x"), "fast", "strong", Limits({"fast", "strong"}),
                             capture_ok, fields_ok, 0.1, 0.1, retry_timeout_s=0.1))
check("both daily-limited: still failed (nothing typed, clipboard)", r.status == F.FAILED)

# ============ step 4: the second request at 1.8 s (the race), scaled: fast 0.6 s, second at 0.36 s
FT, SEC, STT, RT = 0.6, 0.36, 0.3, 0.2
class Race:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Per call: (delay_s or an asyncio.Event to wait for, reply or exception). Records each call."""
    def __init__(self, **scripts): self.scripts, self.calls = {k: list(v) for k, v in scripts.items()}, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        rec = dict(model=model, start=time.monotonic(), cancelled=False, finished=False)
        self.calls.append(rec)
        script = self.scripts.get(model, [])
        wait, out = script.pop(0) if script else (0.0, "")
        try:
            if isinstance(wait, asyncio.Event): await wait.wait()
            else: await asyncio.sleep(wait)
        except asyncio.CancelledError:
            rec["cancelled"] = True; raise
        rec["finished"] = True
        if isinstance(out, BaseException): raise out
        return out
def plan_text(text): return go({"box": 3, "do": "type", "what": "message", "main": True, "text": text})
P1, P2, PS = plan_text("from request one"), plan_text("from request two"), plan_text("from strong")
async def race_check(m, limits=None, setup=None):
    if setup: setup()
    t0 = time.monotonic()
    r = await F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, m, "fast", "strong", limits or Limits(), capture_ok, fields_ok,
                           FT, STT, retry_timeout_s=RT, second_request_s=SEC)
    return r, time.monotonic() - t0
def race(m, limits=None):
    return asyncio.run(race_check(m, limits))
def fast_calls(m): return [c for c in m.calls if c["model"] == "fast"]
def text_of(r): return r.steps[0].text if r.steps else None
def starts(m): return [round(c["start"] - m.calls[0]["start"], 2) for c in m.calls]

# 1. request 1 answers quickly: no second request
m = Race(fast=[(0.1, P1)])
r, dt = race(m)
check("race: request 1 answers before 1.8 s → no second request", r.status == F.GO and text_of(r) == "from request one" and len(m.calls) == 1 and dt < 0.3, (len(m.calls), dt))

# 2. request 1 finishes late (after request 2 was sent): request 1 wins, request 2 cancelled
m = Race(fast=[(0.5, P1), (0.5, P2)])
r, dt = race(m)
fc = fast_calls(m)
check("race: request 2 sent at the second-request time", len(fc) == 2 and abs((fc[1]["start"] - fc[0]["start"]) - SEC) < 0.05, starts(m))
check("race: request 1 late but first → it wins", r.status == F.GO and text_of(r) == "from request one" and r.decided_by == "fast")
check("race: ...request 2 cancelled, never finished", fc[1]["cancelled"] and not fc[1]["finished"])
check("race: ...no strong call, done at ~0.5 s", [c["model"] for c in m.calls] == ["fast", "fast"] and 0.45 < dt < 0.6, f"{dt:.2f}")

# 3. request 1 hangs, request 2 answers: request 2 wins, request 1 cancelled
m = Race(fast=[(5, P1), (0.1, P2)])
r, dt = race(m)
fc = fast_calls(m)
check("race: request 1 hangs, request 2 answers → request 2 wins", text_of(r) == "from request two" and fc[0]["cancelled"] and 0.4 < dt < 0.6, f"{dt:.2f}")

# 4. both answer at the same moment: exactly one plan (request 1's), the other never used
async def together():
    ev = asyncio.Event()
    asyncio.get_running_loop().call_later(0.45, ev.set)
    m = Race(fast=[(ev, P1), (ev, P2)])
    r, dt = await race_check(m)
    return m, r
m, r = asyncio.run(together())
check("race: both answer together → one plan, request 1's", r.status == F.GO and len(r.steps) == 1 and text_of(r) == "from request one" and len(fast_calls(m)) == 2, text_of(r))

# 5. request 1 fails after request 2 was sent, request 2 succeeds
m = Race(fast=[(0.4, api_error(503)), (0.15, P2)])
r, dt = race(m)
check("race: request 1 fails, request 2 succeeds → request 2's plan", text_of(r) == "from request two" and not any(c["model"] == "strong" for c in m.calls), (text_of(r), dt))

# 6. request 1 unreadable, request 2 readable later (still within the fast stage)
m = Race(fast=[(0.4, "not json at all"), (0.2, P2)])
r, dt = race(m)
check("race: request 1 unreadable → request 2 still waited for, and used", text_of(r) == "from request two" and 0.5 < dt < 0.65, f"{dt:.2f}")

# 7. both fail: the fast stage ends at once (not at its timer), strong decides
m = Race(fast=[(0.4, RuntimeError("a")), (0.08, RuntimeError("b"))], strong=[(0.05, PS)])
r, dt = race(m)
strong_start = next(c["start"] for c in m.calls if c["model"] == "strong") - m.calls[0]["start"]
check("race: both requests fail → strong asked right away", text_of(r) == "from strong" and 0.4 < strong_start < 0.5, f"{strong_start:.2f}")

# 8. both too slow: both cancelled at the fast timer, then strong
m = Race(fast=[(5, P1), (5, P2)], strong=[(0.05, PS)])
r, dt = race(m)
fc = fast_calls(m)
strong_start = next(c["start"] for c in m.calls if c["model"] == "strong") - m.calls[0]["start"]
check("race: both too slow → both cancelled at the fast timer, strong decides",
      text_of(r) == "from strong" and fc[0]["cancelled"] and fc[1]["cancelled"] and 0.58 < strong_start < 0.7, f"{strong_start:.2f}")

# 9. a 429 on one request must not cancel the other
m = Race(fast=[(0.4, api_error(429)), (0.2, P2)])
r, dt = race(m)
fc = fast_calls(m)
check("race: request 1 rate-limited (429) → request 2 not cancelled, its plan used",
      text_of(r) == "from request two" and not fc[1]["cancelled"] and fc[1]["finished"], fc)
m = Race(fast=[(0.5, P1), (0.05, api_error(429))])
r, dt = race(m)
fc = fast_calls(m)
check("race: request 2 rate-limited (429) → request 1 not cancelled, its plan used",
      text_of(r) == "from request one" and not fc[0]["cancelled"] and fc[0]["finished"], fc)
lim = Limits()
DAILY = api_error(429, [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}])
m = Race(fast=[(0.4, DAILY), (0.2, P2)])
r, dt = race(m, lim)
fc = fast_calls(m)
check("race: request 1 hits the daily limit → remembered, request 2 still runs and is used",
      lim.is_daily_limited("fast") and text_of(r) == "from request two" and fc[1]["finished"], fc)

# 11. a daily-limited fast model: neither request is sent
m = Race(fast=[(0.1, P1), (0.1, P2)], strong=[(0.05, PS)])
r, dt = race(m, Limits({"fast"}))
check("race: fast model daily-limited → neither request sent", fast_calls(m) == [] and text_of(r) == "from strong")
# the limit noticed by another check between request 1 and the second-request time: no request 2
lim = Limits()
async def limited_midway():
    asyncio.get_running_loop().call_later(0.2, lim.mark_daily_limited, "fast")
    m = Race(fast=[(0.5, P1), (0.1, P2)])
    r, dt = await race_check(m, lim)
    return m, r
m, r = asyncio.run(limited_midway())
check("race: fast model limited before the second-request time → no request 2, request 1 still used",
      len(fast_calls(m)) == 1 and text_of(r) == "from request one")

# 12. Esc mid-race: both cancelled, nothing comes out, no later stage
async def esc_mid_race():
    m = Race(fast=[(5, P1), (5, P2)], strong=[(0.05, PS)])
    t = asyncio.ensure_future(race_check(m))
    await asyncio.sleep(0.45); t.cancel()
    try: await t; out = "returned"
    except asyncio.CancelledError: out = "cancelled"
    await asyncio.sleep(0.1)
    return m, out
m, out = asyncio.run(esc_mid_race())
fc = fast_calls(m)
check("race: Esc mid-race → the check stops, both requests cancelled, no strong call",
      out == "cancelled" and len(fc) == 2 and all(c["cancelled"] for c in fc) and not any(c["model"] == "strong" for c in m.calls), (out, m.calls))

# 13. only the fast stage races: strong and the retry send one request each
m = Race(fast=[(5, ""), (5, ""), (5, "")], strong=[(5, "")])
r, dt = race(m)
check("race: strong and the retry never get a second request",
      [c["model"] for c in m.calls] == ["fast", "fast", "strong", "fast"] and r.no_plan, [c["model"] for c in m.calls])
check("race: real second-request time is 1.8 s, inside the 3 s fast stage", F.SECOND_REQUEST_S == 1.8 and F.SECOND_REQUEST_S < F.FAST_TIMEOUT_S)
m = Race(fast=[(0.5, P1), (0.1, P2)])
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), WIN, m, "fast", "strong", Limits(), capture_ok, fields_ok, 0.6, 0.3,
                             retry_timeout_s=0.2, second_request_s=0.6))
check("race: second-request time at or after the fast timer → never sent", len(fast_calls(m)) == 1 and text_of(r) == "from request one")

# ============ Q8: request 1 ends early (before the second-request time)
import httpx
def gap(m):  # when request 2 started, after request 1
    fc = fast_calls(m); return fc[1]["start"] - fc[0]["start"] if len(fc) > 1 else None
for name, err in (("503 busy", api_error(503)), ("network error", httpx.ConnectError("down")),
                  ("per-minute 429", api_error(429)), ("timeout error", TimeoutError())):
    m = Race(fast=[(0.1, err), (0.1, P2)], strong=[(0.05, PS)])
    r, dt = race(m)
    g = gap(m)
    check(f"Q8: request 1 fails early ({name}) → request 2 sent right away, its plan used, 2 requests in all",
          len(fast_calls(m)) == 2 and g is not None and 0.08 < g < 0.2 and text_of(r) == "from request two"
          and not any(c["model"] == "strong" for c in m.calls), (starts(m), text_of(r)))
m = Race(fast=[(0.1, api_error(503)), (5, P2)], strong=[(0.05, PS)])
r, dt = race(m)
strong_start = next(c["start"] for c in m.calls if c["model"] == "strong") - m.calls[0]["start"]
check("Q8: early request 2 shares the fast timer (strong starts at 0.6 s, not later)",
      fast_calls(m)[1]["cancelled"] and 0.58 < strong_start < 0.7 and text_of(r) == "from strong", f"{strong_start:.2f}")
m = Race(fast=[(0.1, api_error(503)), (0.1, api_error(503)), (5, "")], strong=[(0.05, "garbage")])
r, dt = race(m)
check("Q8: both early requests fail → strong, then the quick fast retry (no third fast request in the fast stage)",
      [c["model"] for c in m.calls] == ["fast", "fast", "strong", "fast"] and r.no_plan, [c["model"] for c in m.calls])
for name, err in (("daily limit", DAILY), ("bad key", api_error(401)), ("model not found", api_error(404)),
                  ("bad request", api_error(400))):
    lim = Limits()
    m = Race(fast=[(0.1, err), (0.1, P2)], strong=[(0.05, PS)])
    r, dt = race(m, lim)
    check(f"Q8: request 1 fails early ({name}) → no request 2, strong decides at once",
          len(fast_calls(m)) == 1 and text_of(r) == "from strong" and dt < 0.3, (starts(m), dt))
lim = Limits()
m = Race(fast=[(0.1, DAILY), (0.1, P2)], strong=[(5, "")])
r, dt = race(m, lim)
check("Q8: early daily limit → remembered, so the quick retry is skipped too",
      lim.is_daily_limited("fast") and [c["model"] for c in m.calls] == ["fast", "strong"] and r.no_plan, [c["model"] for c in m.calls])
m = Race(fast=[(0.1, "not json"), (0.1, P2)], strong=[(0.05, PS)])
r, dt = race(m)
g = gap(m)
check("Q8: request 1 unreadable early → request 2 sent right away, its plan used",
      len(fast_calls(m)) == 2 and g is not None and 0.08 < g < 0.2 and text_of(r) == "from request two", (starts(m), text_of(r)))
m = Race(fast=[(0.1, "not json"), (0.1, "{still not"), (5, "")], strong=[(0.05, PS)])
r, dt = race(m)
check("Q8: both unreadable → strong decides (2 fast requests)", len(fast_calls(m)) == 2 and text_of(r) == "from strong")
lim = Limits()
async def limited_before_early_retry():
    m = Race(fast=[(0.1, api_error(503)), (0.1, P2)], strong=[(0.05, PS)])
    asyncio.get_running_loop().call_later(0.05, lim.mark_daily_limited, "fast")
    r, dt = await race_check(m, lim)
    return m, r
m, r = asyncio.run(limited_before_early_retry())
check("Q8: model remembered as daily-limited by the time request 1 failed → no request 2", len(fast_calls(m)) == 1 and text_of(r) == "from strong")

# ============ step 4 through Clicky: real check, real fill, a fake typer that counts typing calls
asyncio.set_event_loop(loop)  # asyncio.run above clears the current loop
import functools
from clicky.config import settings
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.writing import typer as TY
FAST, STRONG = settings.gemini_fast_model, settings.gemini_model
def fast_of(m): return [c for c in m.calls if c["model"] == FAST]
settings.my_name = "Sam Tester"
class Router:
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        on_text(DRAFT)
        return RoutedAnswer(GeminiReply(text=DRAFT, finish_reason=types.FinishReason.STOP), ModelChoice("strong", STRONG, "low", 20), 1, None)
class FakeEsc:
    def __init__(self, on_escape, deadline_s, what="typing"): self.expired = False
    def acquire(self): return True
    def extend(self, s): pass
    def release(self): pass
st.EscGrab = FakeEsc
clip = []
async def fake_clip2(text): clip.append(text); return True
st.set_clipboard_text = fake_clip2
async def fake_atspi(cmd, pid, *args, **k):
    if cmd == "fields":
        return {"ok": True, "fields": [dict(id=f.id, role=f.role, name=f.name, description="", multi_line=f.multi_line,
                focused=f.focused, x=f.x, y=f.y, w=f.w, h=f.h, readable=True, text="", length=0) for f in GMAIL]}
    return {"ok": False, "why": "not faked"}
F.atspi = fake_atspi
async def fake_move(target, place): return True, "", place.field
st.move_to = fake_move
class CountingTyper:
    def __init__(self): self.calls = []
    async def activate(self, target): return True
    async def type_draft(self, target, draft, cancel, where="caret"):
        self.calls.append(draft); return TY.TypeResult(True, TY.Method.INSERT, draft, len(draft))
    async def replace_previous(self, previous, new, cancel):
        self.calls.append(new); return TY.TypeResult(True, TY.Method.REPLACE, new, len(new))
    async def rewrite_part(self, target, old, new, cancel):
        self.calls.append(new); return TY.TypeResult(True, TY.Method.REWRITE, new, len(new))
    async def aclose(self): pass
real_check_plan = F.check_plan
st.check_plan = functools.partial(real_check_plan, fast_timeout_s=FT, strong_timeout_s=STT,
                                  retry_timeout_s=RT, second_request_s=SEC)
class TestLimits:
    """Clicky's usage tracker for this block: daily limits kept in memory only, nothing saved."""
    def __init__(self, real): self.real, self.limited = real, set()
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)
    def __getattr__(self, name): return getattr(self.real, name)
real_usage = sm._usage
sm._usage = TestLimits(real_usage)
def start_write(gem):
    sm._usage.limited.clear()
    sm._typer = CountingTyper(); sm._gemini = gem; clip.clear()
    sm._writing_target = WIN; sm._last_draft = None; sm._last_fill = None
    sm._persisted.agent_mode = "writing"; sm._router = Router(); sm._web_search = None
    ov.prompt_submitted.emit(REQ, None, AskOptions()); app.processEvents()
    return sm._current_task
def finish(task, extra=0.0):
    loop.run_until_complete(asyncio.gather(task, return_exceptions=True)); app.processEvents()
    loop.run_until_complete(asyncio.sleep(extra)); app.processEvents()
def write_with(gem, extra=0.0):
    task = start_write(gem); finish(task, extra); return sm._typer.calls
TWO = lambda tag: go({"box": 2, "do": "type", "what": "subject", "text": f"subject {tag}"},
                     {"box": 3, "do": "type", "what": "message", "main": True, "text": f"body {tag}"})

# both requests answer at the same moment, each with a two-box plan: only one plan is typed
async def make_event(at):
    ev = asyncio.Event(); asyncio.get_running_loop().call_later(at, ev.set); return ev
ev = loop.run_until_complete(make_event(0.45))
gem = Race(**{FAST: [(ev, TWO("one")), (ev, TWO("two"))]})
typed = write_with(gem, extra=0.3)
check("Clicky: both answer together → exactly two typing calls (one plan's two boxes), all from request 1",
      typed == ["subject one", "body one"], typed)
# request 1 late but first; request 2 answers just after it (its reply would arrive while typing)
gem = Race(**{FAST: [(0.45, TWO("one")), (0.12, TWO("two"))]})
typed = write_with(gem, extra=0.4)
check("Clicky: request 1 first, request 2 a moment later → only request 1's plan typed, nothing typed after",
      typed == ["subject one", "body one"] and fast_of(gem)[1]["cancelled"], typed)
# request 1 hangs, request 2 answers: only request 2's plan typed, and request 1 never types later
gem = Race(**{FAST: [(0.8, TWO("one")), (0.1, TWO("two"))]})
typed = write_with(gem, extra=0.6)
check("Clicky: request 2 wins → only its plan typed, request 1's late reply never typed",
      typed == ["subject two", "body two"] and fast_of(gem)[0]["cancelled"], typed)
# request 1 rate-limited, request 2 answers
gem = Race(**{FAST: [(0.4, api_error(429)), (0.15, TWO("two"))]})
typed = write_with(gem)
check("Clicky: a 429 on request 1 → request 2's plan typed, once", typed == ["subject two", "body two"], typed)
# both fail and strong answers: strong's plan only
gem = Race(**{FAST: [(0.4, RuntimeError("a")), (0.05, RuntimeError("b"))], STRONG: [(0.05, TWO("strong"))]})
typed = write_with(gem)
check("Clicky: both requests fail → strong's plan typed, once", typed == ["subject strong", "body strong"], typed)
# Esc mid-race: nothing typed, now or when the replies would have come
gem = Race(**{FAST: [(0.7, TWO("one")), (0.2, TWO("two"))], STRONG: [(0.05, TWO("strong"))]})
task = start_write(gem)
for _ in range(100):  # until both requests are out (the draft and the screenshot come first)
    loop.run_until_complete(asyncio.sleep(0.02)); app.processEvents()
    if len(fast_of(gem)) == 2: break
loop.run_until_complete(asyncio.sleep(0.05)); app.processEvents()
both_running = len(fast_of(gem)) == 2 and not any(c["finished"] for c in fast_of(gem))
sm.escape_pressed(); finish(task, extra=0.8)
check("Clicky: Esc mid-race (both requests running) → nothing typed, even after the replies were due",
      both_running and sm._typer.calls == [] and all(c["cancelled"] for c in fast_of(gem)) and not any(c["model"] == STRONG for c in gem.calls),
      (both_running, sm._typer.calls, gem.calls))
check("Clicky: ...the bubble says it stopped before typing", "Stopped before typing" in ov._bubble._explain.text(), ov._bubble._explain.text())
# Q8 through Clicky: exactly one plan typed in each early case
gem = Race(**{FAST: [(0.1, api_error(503)), (0.1, TWO("two"))], STRONG: [(0.05, TWO("strong"))]})
typed = write_with(gem, extra=0.3)
check("Clicky Q8: early 503 → 2 fast requests, only request 2's plan typed (2 boxes, once)",
      len(fast_of(gem)) == 2 and typed == ["subject two", "body two"] and not any(c["model"] == STRONG for c in gem.calls), (typed, len(gem.calls)))
gem = Race(**{FAST: [(0.1, DAILY), (0.1, TWO("two"))], STRONG: [(0.05, TWO("strong"))]})
typed = write_with(gem, extra=0.3)
check("Clicky Q8: early daily limit → 1 fast request, strong's plan typed once",
      len(fast_of(gem)) == 1 and typed == ["subject strong", "body strong"], (typed, [c["model"] for c in gem.calls]))
gem = Race(**{FAST: [(0.1, "garbage"), (0.1, TWO("two"))], STRONG: [(0.05, TWO("strong"))]})
typed = write_with(gem, extra=0.3)
check("Clicky Q8: early unreadable → 2 fast requests, only request 2's plan typed once",
      len(fast_of(gem)) == 2 and typed == ["subject two", "body two"], typed)

st.check_plan = real_check_plan
sm._usage = real_usage

# ============ step 6: the warm Gemini connection
class FakeModelsApi:
    def __init__(self, fail=None): self.calls, self.fail = [], fail
    async def get(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail: raise self.fail
        return object()
class FakeAio:
    def __init__(self, api): self.models = api
    async def aclose(self): pass
class FakeSdk:
    def __init__(self, api): self.aio = FakeAio(api)
gc = G.GeminiClient(api_key="fake")
api = FakeModelsApi(); gc._client = FakeSdk(api)
ok = loop.run_until_complete(gc.warm_up("gemini-fast"))
check("warm: one metadata call, naming only the model (no prompt, no image, no text)", ok and api.calls == [{"model": "gemini-fast"}], api.calls)
api = FakeModelsApi(fail=api_error(503)); gc._client = FakeSdk(api)
check("warm: a failure never raises, returns False", loop.run_until_complete(gc.warm_up("m")) is False)
api = FakeModelsApi(fail=httpx.ConnectError("down")); gc._client = FakeSdk(api)
check("warm: no network → False, no raise", loop.run_until_complete(gc.warm_up("m")) is False)

class WarmGem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, delay=0.0, fail=False): self.calls, self.delay, self.fail, self.cancelled = [], delay, fail, False
    async def warm_up(self, model):
        self.calls.append(model)
        try: await asyncio.sleep(self.delay)
        except asyncio.CancelledError: self.cancelled = True; raise
        return not self.fail
    async def generate_text(self, *a, **k): raise AssertionError("warm-up must not ask anything")
    async def aclose(self): pass
real_warm = st.CompanionStateMachine._warm_up
sm._note_writing_target = lambda: None
def fresh(gem):
    sm._gemini, sm._router = gem, object()  # clients already set up: nothing new is created
    sm._warm_task = None; sm._warmed_at = -st.WARM_AGAIN_S
def settle(s=0.05):
    loop.run_until_complete(asyncio.sleep(s)); app.processEvents()
wg = WarmGem(); fresh(wg)
sm.trigger_open_input(); settle()
check("warm: opening the input bar warms the fast model once", wg.calls == [settings.gemini_fast_model], wg.calls)
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
check("warm: opened again within 30 s → no second warm-up", len(wg.calls) == 1)
sm._warmed_at -= st.WARM_AGAIN_S
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
check("warm: after 30 s → warmed again", len(wg.calls) == 2)
check("warm: real spacing is 30 s", st.WARM_AGAIN_S == 30.0)
wg = WarmGem(delay=5); fresh(wg)
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
sm._warmed_at = -st.WARM_AGAIN_S
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
check("warm: one in flight → no second one", len(wg.calls) == 1)
t = sm._warm_task; t.cancel(); loop.run_until_complete(asyncio.gather(t, return_exceptions=True))
wg = WarmGem(fail=True); fresh(wg)
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
check("warm: a failed warm-up changes nothing (bar still opens)", wg.calls and ov.input_visible())
real_key = settings.gemini_api_key
settings.gemini_api_key = "  "
wg = WarmGem(); fresh(wg)
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
check("warm: no API key → no warm-up", wg.calls == [])
settings.gemini_api_key = real_key
# talk key: voice off → nothing at all; voice on → warmed (fake listener: no microphone)
wg = WarmGem(); fresh(wg)
sm._overlay.hide_input()
sm._persisted.voice_on = False
sm.talk_pressed(); settle()
check("warm: talk key with voice off → no warm-up", wg.calls == [])
class FakeListener:
    def __init__(self, **k): pass
    async def start(self): pass
real_listener, real_whisper, real_missing = st.VoiceListener, st.WhisperTranscriber, sm._voice_files
st.VoiceListener = FakeListener
st.WhisperTranscriber = lambda *a, **k: type("W", (), {"transcribe": None})()
sm._voice_files = type("VF", (), {"missing_for_listening": lambda self: [], "whisper_cli": "x", "whisper_model": "x"})()
sm._persisted.voice_on = True
sm.talk_pressed(); settle()
check("warm: talk key down → warmed", wg.calls == [settings.gemini_fast_model], wg.calls)
sm._listen_timer.stop(); sm._listener = sm._listen_start = None; ov.hide_listening(); sm._voice_busy = False
st.VoiceListener, st.WhisperTranscriber, sm._voice_files = real_listener, real_whisper, real_missing
# quitting cancels a warm-up in flight
wg = WarmGem(delay=5); fresh(wg)
sm._overlay.hide_input(); sm.trigger_open_input(); settle()
loop.run_until_complete(sm.aclose())
check("warm: quitting cancels a warm-up in flight", wg.cancelled)

print(f"{sum(PASS)}/{len(PASS)} passed")
