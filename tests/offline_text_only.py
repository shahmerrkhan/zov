"""The text-only easy case of the where-to-type check (step 7).

Easy case: not a follow-up, the focused box is the only empty box, not a browser (and a plan that needs
the user's name only when the name is known). Then the fast model is asked first without the screenshot;
"need the screen", "unsure", unreadable or failed → the normal screenshot request.

Fakes only: fake Gemini, fake screenshots, fake field lists, a fake typer that counts typing calls.
Nothing is clicked, typed or captured on the real desktop. No network."""
import asyncio, json, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

from google.genai import errors, types
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.writing import fields as F
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

RECORDS = []
class Keep(logging.Handler):
    def emit(self, record): RECORDS.append(self.format(record))
keep = Keep(level=logging.DEBUG); keep.setFormatter(logging.Formatter("%(name)s: %(message)s"))
logging.getLogger().addHandler(keep); logging.getLogger().setLevel(logging.DEBUG)

M = "zqxmarker"  # only ever in user text
def leaks(): return [r for r in RECORDS if M in r.lower()]

# --- fakes
SHOTS = []
def screens():
    return [CapturedScreen(MonitorInfo(1, 0, 0, 1200, 800), __import__("gate_fakes").jpeg(1), 1200, 800, True)]
async def capture_ok():
    SHOTS.append(time.monotonic()); return screens()
def field(id, name, multi=False, focused=False, y=100, text=""):
    return F.Field(id, "text" if multi else "entry", name, "", multi, focused, 20, y, 600, 30 if not multi else 400,
                   text is not None, text, len(text or ""))
def fields_of(boxes):
    async def f(pid): return list(boxes)
    return f
class Limits:
    def __init__(self, limited=()): self.limited = set(limited)
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)
def api_error(code, details=None):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "S", "details": details or []}})
DAILY = api_error(429, [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                         "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}])
class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Per model, a list of scripted calls: a reply, an exception, or (delay_s, reply-or-exception).
    Records each call: model, images, system prompt, prompt, start, cancelled."""
    def __init__(self, **by): self.by, self.calls = {k: list(v) for k, v in by.items()}, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        if "belongs to a web browser" in system_prompt:  # the browser question (browsers.py): not part of the script
            self.browser_asks = getattr(self, "browser_asks", 0) + 1
            return '{"browser": false}'
        rec = dict(model=model, images=len(request.images), detail=request.image_detail, system=system_prompt,
                   prompt=request.user_prompt, start=time.monotonic(), cancelled=False)
        self.calls.append(rec)
        script = self.by.get(model, [])
        b = script.pop(0) if script else ""
        if isinstance(b, tuple):
            try:
                await asyncio.sleep(b[0])
            except asyncio.CancelledError:
                rec["cancelled"] = True; raise
            b = b[1]
        if isinstance(b, BaseException): raise b
        return b

NOTES = WritingTarget(51, 5151, "Mousepad", "notes.txt - Mousepad", 0, 0, 1200, 800)
CHROME = WritingTarget(52, 5252, "Google-chrome", "Notes - Chrome", 0, 0, 1200, 800)
EMPTY_FOCUSED = field("0:1", "editor", multi=True, focused=True, y=60)
SEARCH_FULL = field("0:2", "search", y=20, text="find me")
EASY = [SEARCH_FULL, EMPTY_FOCUSED]  # the focused box is the only empty one
DRAFT, REQ = f"Lunch {M} moved to Thursday.", f"note that lunch {M} moved to thursday"
def go(text, box=2, name=None):
    return json.dumps(dict(status="go", why="", name_on_screen=name,
                           steps=[{"box": box, "do": "type", "what": "message", "main": True, "text": text}]))
TEXT_PLAN, SHOT_PLAN = go(f"from text only {M}"), go(f"from the screenshot {M}")
FT, STT, RT, TT = 0.6, 0.3, 0.2, 0.3  # scaled timers: fast, strong, retry, text only (budget 1.1 s)

def run(gem, target=NOTES, boxes=EASY, limits=None, earlier=(), name_known=True, tt=TT, capture=None):
    SHOTS.clear(); RECORDS.clear()
    t0 = time.monotonic()
    r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), target, gem, "fast", "strong", limits or Limits(), capture or capture_ok,
                                 fields_of(boxes), FT, STT, earlier=list(earlier), retry_timeout_s=RT,
                                 second_request_s=0.36, name_known=name_known, text_only_timeout_s=tt))
    return r, time.monotonic() - t0
def text_of(r): return r.steps[0].text if r.steps else None
def kinds(gem): return [("text" if c["images"] == 0 else "shot", c["model"]) for c in gem.calls]

# ============ the easy case: answered without the screenshot
gem = Gem(fast=[TEXT_PLAN])
r, dt = run(gem)
check("easy: one request, no screenshot sent, none taken", kinds(gem) == [("text", "fast")] and SHOTS == [], (kinds(gem), SHOTS))
check("easy: its plan is used", r.status == F.GO and text_of(r) == f"from text only {M}" and r.text_only, (r.status, text_of(r)))
check("easy: decided by the fast model, text only", r.decided_by == "fast, text only", r.decided_by)
check("easy: no image detail on the text-only request", gem.calls[0]["detail"] is None)
check("easy: the text-only prompt allows 'need the screen'", '"need_screen"' in gem.calls[0]["system"])
check("easy: box positions aren't given as screen places", "not shown" in gem.calls[0]["prompt"] and "screen1 at" not in gem.calls[0]["prompt"])
check("easy: the normal request never offers 'need the screen'", '"need_screen"' not in F.PLAN_SYSTEM_PROMPT)
check("easy: the box focus and result are kept", r.focused == EMPTY_FOCUSED and r.fields == EASY)
gem = Gem(fast=[json.dumps(dict(status="go", why="", name_on_screen="Someone Else",
                                steps=[{"box": 2, "do": "type", "what": "m", "main": True, "text": "x"}]))])
r, _ = run(gem)
check("easy: a name 'on screen' from a text-only answer is ignored (there was no screen)", r.text_only and r.name_on_screen is None)
gem = Gem(fast=[json.dumps(dict(status="stop", why="not here", name_on_screen=None, steps=[]))])
r, _ = run(gem)
check("easy: a 'stop' answer is used as it is", r.status == F.STOP and r.text_only and len(gem.calls) == 1)
gem = Gem(fast=[go("a", box=1)])
r, _ = run(gem, boxes=[EMPTY_FOCUSED])
check("easy: one box only (focused, empty) is the easy case too", kinds(gem) == [("text", "fast")])

# ============ each condition failing: the normal screenshot request first, no text-only request
def normal_first(name, model="fast", **kw):
    gem = Gem(**{model: [SHOT_PLAN]})
    r, _ = run(gem, **kw)
    check(f"not easy ({name}): the screenshot request goes first, no text-only request",
          kinds(gem) == [("shot", model)] and len(SHOTS) == 1 and text_of(r) == f"from the screenshot {M}" and not r.text_only,
          (kinds(gem), len(SHOTS)))
    check(f"not easy ({name}): the log says why, in plain words, no text",
          any("text only: not used" in x for x in RECORDS) and leaks() == [], [x for x in RECORDS if "text only" in x])
normal_first("a follow-up", earlier=[F.Earlier("typed before", "message", "editor", EMPTY_FOCUSED)])
normal_first("no focused box in the list", boxes=[SEARCH_FULL, field("0:1", "editor", multi=True, y=60)])
normal_first("the focused box has text", boxes=[SEARCH_FULL, field("0:1", "editor", multi=True, focused=True, y=60, text="hi")])
normal_first("another empty box", boxes=[field("0:2", "title", y=20), EMPTY_FOCUSED])
normal_first("another box can't be read", boxes=[field("0:2", "title", y=20, text=None), EMPTY_FOCUSED])
normal_first("the focused box can't be read", boxes=[SEARCH_FULL, field("0:1", "editor", multi=True, focused=True, y=60, text=None)])
normal_first("a browser", target=CHROME)
normal_first("a browser, other spelling", target=WritingTarget(53, 5353, "firefox", "x", 0, 0, 1200, 800))
normal_first("the fast model is daily-limited (strong, with the screenshot)", model="strong", limits=Limits({"fast"}))
check("browser: Opera, Chromium, Firefox and Brave count as browsers",
      all(F.is_browser(WritingTarget(1, 1, c, "", 0, 0, 1, 1)) for c in ("Opera", "Chromium", "Firefox", "Brave-browser")))
check("browser: Mousepad, Slack and a terminal don't", not any(F.is_browser(WritingTarget(1, 1, c, "", 0, 0, 1, 1))
                                                               for c in ("Mousepad", "Slack", "Xfce4-terminal")))
# the daily-limited case above: strong was the one asked
gem = Gem(strong=[SHOT_PLAN])
r, _ = run(gem, limits=Limits({"fast"}))
check("not easy (fast daily-limited): strong asked with the screenshot", kinds(gem) == [("shot", "strong")] and r.decided_by == "strong")

# the name condition: a plan that signs with {MY_NAME} while the name isn't known needs the screen
gem = Gem(fast=[go("Hi,\n\nsee you\n\n{MY_NAME}"), go("Hi,\n\nfrom the screenshot\n\n{MY_NAME}", name="Sam Screen")])
r, _ = run(gem, name_known=False)
check("name unknown, plan needs it: the screenshot request follows, and its plan (with the name on screen) is used",
      kinds(gem) == [("text", "fast"), ("shot", "fast")] and "from the screenshot" in text_of(r) and r.name_on_screen == "Sam Screen"
      and not r.text_only, (kinds(gem), text_of(r)))
check("name unknown: logged as needing the name, no text", any("needs your name" in x for x in RECORDS) and leaks() == [])
gem = Gem(fast=[go("Hi,\n\nsee you\n\n{MY_NAME}")])
r, _ = run(gem, name_known=True)
check("name known, plan needs it: the text-only plan is used", kinds(gem) == [("text", "fast")] and r.text_only)
gem = Gem(fast=[go("no name needed")])
r, _ = run(gem, name_known=False)
check("name unknown, plan doesn't need it: the text-only plan is used", kinds(gem) == [("text", "fast")] and r.text_only)

# ============ falling back to the screenshot request
def falls_back(name, first, expect_log):
    gem = Gem(fast=[first, SHOT_PLAN])
    r, _ = run(gem)
    check(f"{name}: the screenshot request follows, and only its plan is used",
          kinds(gem) == [("text", "fast"), ("shot", "fast")] and len(SHOTS) == 1 and text_of(r) == f"from the screenshot {M}"
          and r.decided_by == "fast" and not r.text_only, (kinds(gem), text_of(r)))
    check(f"{name}: the log says so, with no text", any(expect_log in x for x in RECORDS) and leaks() == [],
          [x for x in RECORDS if "text only" in x])
falls_back("need the screen", '{"status": "need_screen"}', "text only: need the screen")
falls_back("need the screen, wrapped in words", f'ok {M} {{"status": "need_screen"}}', "text only: need the screen")
falls_back("unsure", json.dumps(dict(status="unsure", why="", steps=[{"text": f"x {M}"}])), "text only: unsure")
falls_back("unreadable", f"sure! {M} {{not json", "text only: unreadable")
falls_back("a point instead of a box (no screen to point at)",
           json.dumps(dict(status="go", steps=[{"point": [10, 10], "screen": 1, "text": "x", "main": True}])), "text only: unreadable")
falls_back("a 503", api_error(503), "text only: failed")
falls_back("a per-minute 429", api_error(429), "text only: failed")
falls_back("too slow", (1.0, TEXT_PLAN), "text only: failed")
# a daily limit on the text-only request: marked, so the fast stage is skipped and strong goes next
lim = Limits()
gem = Gem(fast=[DAILY, SHOT_PLAN], strong=[go(f"strong {M}")])
r, _ = run(gem, limits=lim)
check("daily limit on the text-only request: marked, strong next with the screenshot",
      kinds(gem) == [("text", "fast"), ("shot", "strong")] and "fast" in lim.limited and text_of(r) == f"strong {M}", kinds(gem))
# the fallback still runs the race: request 2 at the second-request time when request 1 is slow
gem = Gem(fast=['{"status": "need_screen"}', (0.55, go("late one")), (0.05, go(f"request two {M}"))])
r, _ = run(gem)
check("fallback keeps the race: a second screenshot request, the faster one used",
      kinds(gem) == [("text", "fast"), ("shot", "fast"), ("shot", "fast")] and text_of(r) == f"request two {M}"
      and gem.calls[1]["cancelled"], (kinds(gem), text_of(r)))
# the fallback keeps the stages: fast fails → strong → retry
gem = Gem(fast=['{"status": "need_screen"}', "junk", "junk", go(f"retry {M}")], strong=["junk"])
r, _ = run(gem)
check("fallback keeps the stages: fast (2 requests), strong, fast retry",
      kinds(gem) == [("text", "fast"), ("shot", "fast"), ("shot", "fast"), ("shot", "strong"), ("shot", "fast")]
      and text_of(r) == f"retry {M}", kinds(gem))

# ============ the time budget: never longer than the three stage timers together
BUDGET = FT + STT + RT
SLOW = (5.0, "never")
for tt in (TT, 0.5, 0.9):
    gem = Gem(fast=[(5.0, TEXT_PLAN), SLOW, SLOW, SLOW], strong=[SLOW])
    r, dt = run(gem, tt=tt)
    check(f"budget: everything hangs, text-only timer {tt} s → done within {BUDGET:g} s (took {dt:.2f} s), click wait",
          dt <= BUDGET + 0.08 and r.no_plan and r.status == F.UNSURE, (dt, kinds(gem)))
    ends = [c["start"] for c in gem.calls]
check("budget: the retry got what was left, not its full timer (or was skipped)",
      any("no time left" in x for x in RECORDS) or len(gem.calls) >= 4, RECORDS[-5:])
# a slow screenshot after the text-only request counts too
async def slow_capture():
    await asyncio.sleep(0.2); SHOTS.append(1); return screens()
gem = Gem(fast=['{"status": "need_screen"}', SLOW, SLOW, SLOW], strong=[SLOW])
r, dt = run(gem, capture=slow_capture)
check(f"budget: a slow screenshot after the text-only request is inside the budget too (took {dt:.2f} s)", dt <= BUDGET + 0.08, dt)
# the normal path is unchanged: all three stages get their full timers
gem = Gem(fast=[SLOW, SLOW, SLOW], strong=[SLOW])
r, dt = run(gem, target=CHROME)
check(f"budget: the normal path still takes the three timers ({dt:.2f} s, budget {BUDGET:g} s)",
      BUDGET - 0.05 <= dt <= BUDGET + 0.08 and kinds(gem) == [("shot", "fast")] * 2 + [("shot", "strong"), ("shot", "fast")], (dt, kinds(gem)))
# real timers: the budget is 8 s and the text-only timer is shorter than the fast one
check("budget: real timers are 3 + 3 + 2 = 8 s, text only 1.5 s", F.TOTAL_S == 8.0 and F.TEXT_ONLY_TIMEOUT_S == 1.5)
# both models daily-limited: as before, nothing asked, FAILED
gem = Gem()
r, _ = run(gem, limits=Limits({"fast", "strong"}))
check("both daily-limited: no request at all, FAILED as before", r.status == F.FAILED and gem.calls == [])

# Esc (the check cancelled) during the text-only request: no screenshot, no other request
async def cancel_mid():
    gem = Gem(fast=[(2.0, TEXT_PLAN), SHOT_PLAN])
    SHOTS.clear()
    task = asyncio.ensure_future(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), NOTES, gem, "fast", "strong", Limits(), capture_ok, fields_of(EASY),
                                              FT, STT, retry_timeout_s=RT, name_known=True, text_only_timeout_s=1.0))
    await asyncio.sleep(0.1); task.cancel()
    try: await task
    except asyncio.CancelledError: pass
    await asyncio.sleep(0.1)
    return gem
gem = asyncio.run(cancel_mid())
check("Esc during the text-only request: it's cancelled, no screenshot, no other request",
      len(gem.calls) == 1 and gem.calls[0]["cancelled"] and SHOTS == [], (kinds(gem), SHOTS))

# ============ through Clicky: real check, real fill, a fake typer that counts typing calls
from PyQt6.QtWidgets import QApplication
app = QApplication([])
import functools
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
st.windows.list_windows = lambda limit=20: []  # B3: no real window titles in the fake prompts (and a steady prompt size)
st.CompanionStateMachine._warm_up = lambda self: None  # no network here
from clicky.config import settings
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.ui.overlay import Overlay
from clicky.writing import typer as TY
FAST, STRONG = settings.gemini_fast_model, settings.gemini_model
loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
ov = Overlay(); sm = st.CompanionStateMachine(ov)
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
async def fake_clip(text): clip.append(text); return True
st.set_clipboard_text = fake_clip
WIN_BOXES = list(EASY)
async def fake_atspi(cmd, pid, *args, **k):
    if cmd == "fields":
        return {"ok": True, "fields": [dict(id=f.id, role=f.role, name=f.name, description="", multi_line=f.multi_line,
                focused=f.focused, x=f.x, y=f.y, w=f.w, h=f.h, readable=f.text is not None, text=f.text, length=f.length)
                for f in WIN_BOXES]}
    return {"ok": False, "why": "not faked"}
F.atspi = fake_atspi
async def fake_move(target, place): return True, "", place.field
st.move_to = fake_move
regions = []
def fake_region(x, y, w, h, *a, **k):
    regions.append((x, y, w, h))
    return CapturedScreen(MonitorInfo(1, x, y, w, h), __import__("gate_fakes").jpeg(2), w, h, True, is_user_region=True)
st.cleared_region = fake_region
st.cleared_screens = lambda i: regions.append("all") or screens()
st.enumerate_monitors = lambda: [MonitorInfo(1, 0, 0, 1920, 1080)]
CURRENT = [NOTES]
st.refresh_target = lambda t: CURRENT[0]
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
st.check_plan = functools.partial(real_check_plan, fast_timeout_s=FT, strong_timeout_s=STT, retry_timeout_s=RT,
                                  second_request_s=0.36, text_only_timeout_s=TT)
class TestLimits:
    def __init__(self, real): self.real, self.limited = real, set()
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)
    def __getattr__(self, name): return getattr(self.real, name)
sm._usage = TestLimits(sm._usage)
settings.my_name = "Sam Tester"

def write(gem, target=NOTES, boxes=EASY, last_fill=None, my_name="Sam Tester", saved=None, extra=0.3):
    WIN_BOXES[:] = boxes; CURRENT[0] = target; regions.clear(); RECORDS.clear()
    settings.my_name = my_name; sm._persisted.my_name = saved
    sm._usage.limited.clear(); sm._typer = CountingTyper(); sm._gemini = gem; clip.clear()
    sm._writing_target = target; sm._last_draft = None; sm._last_fill = last_fill
    sm._persisted.agent_mode = "writing"; sm._router = Router(); sm._web_search = None
    ov.prompt_submitted.emit(REQ, None, AskOptions()); app.processEvents()
    task = sm._current_task
    loop.run_until_complete(asyncio.gather(task, return_exceptions=True)); app.processEvents()
    loop.run_until_complete(asyncio.sleep(extra)); app.processEvents()
    return sm._typer.calls
def kinds2(gem): return [("text" if c["images"] == 0 else "shot", "fast" if c["model"] == FAST else "strong") for c in gem.calls]
T1, S1 = go(f"text only typed {M}"), go(f"screenshot typed {M}")

gem = Gem(**{FAST: [T1]})
typed = write(gem)
check("Clicky easy: typed once, from the text-only plan, no screenshot taken",
      typed == [f"text only typed {M}"] and kinds2(gem) == [("text", "fast")] and regions == [], (typed, kinds2(gem), regions))
check("Clicky easy: the log has the text-only line and no user text",
      any("text only: go" in x for x in RECORDS) and leaks() == [], leaks())

gem = Gem(**{FAST: ['{"status": "need_screen"}', S1]})
typed = write(gem)
check("Clicky need the screen: typed once, from the screenshot plan",
      typed == [f"screenshot typed {M}"] and kinds2(gem) == [("text", "fast"), ("shot", "fast")] and len(regions) == 1, (typed, kinds2(gem)))
gem = Gem(**{FAST: [f"{M} not json", S1]})
typed = write(gem)
check("Clicky unreadable: typed once, from the screenshot plan",
      typed == [f"screenshot typed {M}"] and kinds2(gem) == [("text", "fast"), ("shot", "fast")], (typed, kinds2(gem)))
gem = Gem(**{FAST: [(1.0, T1), S1]})
typed = write(gem, extra=1.0)
check("Clicky text-only too slow: typed once from the screenshot plan; its late reply is never typed",
      typed == [f"screenshot typed {M}"] and gem.calls[0]["cancelled"], (typed, kinds2(gem)))
gem = Gem(**{FAST: [json.dumps(dict(status="unsure", steps=[{"text": "x"}])), S1]})
typed = write(gem)
check("Clicky unsure: no click wait from the text-only answer; typed once from the screenshot plan",
      typed == [f"screenshot typed {M}"], typed)
check("leaks: none of the Clicky runs logged user text", leaks() == [], leaks())

ADD = json.dumps(dict(status="go", why="", name_on_screen=None,
                      steps=[{"box": 2, "do": "add_end", "what": "message", "main": True, "text": f"screenshot typed {M}"}]))
def clicky_normal(name, plan=S1, **kw):
    gem = Gem(**{FAST: [plan, plan]})
    typed = write(gem, **kw)
    check(f"Clicky not easy ({name}): screenshot request first, typed once",
          len(typed) == 1 and typed[0].endswith(f"screenshot typed {M}") and kinds2(gem) == [("shot", "fast")], (typed, kinds2(gem)))
# a follow-up: what Clicky typed last time is still in its box (since Phase A commit c that is what makes it one)
clicky_normal("a follow-up", plan=ADD, boxes=[SEARCH_FULL, field("0:1", "editor", multi=True, focused=True, y=60, text="before")],
              last_fill=(NOTES.window_id, [F.Earlier("before", "message", "editor", EMPTY_FOCUSED)]))
clicky_normal("a browser", target=CHROME)
clicky_normal("the focused box has text", plan=ADD, boxes=[SEARCH_FULL, field("0:1", "editor", multi=True, focused=True, y=60, text="hi")])
clicky_normal("another empty box", boxes=[field("0:2", "title", y=20), EMPTY_FOCUSED])
clicky_normal("no focused box", boxes=[SEARCH_FULL, field("0:1", "editor", multi=True, y=60)])
# the name: unknown (no setting, nothing saved) and the text-only plan signs → screenshot plan with the name on screen
gem = Gem(**{FAST: [go("Hi\n\n{MY_NAME}"), go(f"Hi {M}\n\n{{MY_NAME}}", name="Sam Screen")]})
typed = write(gem, my_name="", saved=None)
check("Clicky name unknown, plan signs: the screenshot plan typed once, signed with the name on screen",
      typed == [f"Hi {M}\n\nSam Screen"] and kinds2(gem) == [("text", "fast"), ("shot", "fast")], (typed, kinds2(gem)))
gem = Gem(**{FAST: [go("Hi\n\n{MY_NAME}")]})
typed = write(gem, my_name="", saved="Sam Saved")
check("Clicky name saved earlier, plan signs: the text-only plan typed once, with the saved name",
      typed == ["Hi\n\nSam Saved"] and kinds2(gem) == [("text", "fast")], (typed, kinds2(gem)))
settings.my_name = "Sam Tester"; sm._persisted.my_name = None

st.check_plan = real_check_plan
print(f"{sum(PASS)}/{len(PASS)} passed")
