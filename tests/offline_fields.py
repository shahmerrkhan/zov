"""Where-to-type check: the plan Gemini sends back, the check chain, unsure/stop/failure, the click-wait match, the backup click.

Fakes only: fake models, fake field lists, fake screenshots, fake xdotool and accessibility calls.
Nothing is clicked, typed or captured on the real desktop. No network."""
import asyncio, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from google.genai import errors
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.writing import fields as F
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# --- fakes
def screens(two=False):
    s = [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), b"\xff\xd8one", 1600, 900, True)]
    if two:
        s.append(CapturedScreen(MonitorInfo(2, 1920, 0, 1920, 1080), b"\xff\xd8two", 1600, 900, False))
    return s
def capture_ok(two=False):
    async def cap(): return screens(two)
    return cap
async def capture_fails(): raise RuntimeError("no display")
async def capture_empty(): return []

def field(id, name, multi=False, focused=False, x=100, y=100, w=600, h=30, text=""):
    return F.Field(id, "entry" if not multi else "text", name, "", multi, focused, x, y, w, h, True, text, len(text))
GMAIL = [field("0:1", "To recipients", focused=True, y=200), field("0:2", "Subject", y=240),
         field("0:3", "Message Body", multi=True, y=290, h=400)]
def fields_ok(fields=GMAIL):
    async def f(pid): return list(fields)
    return f
async def fields_none(pid): return None

class Limits:
    def __init__(self, limited=()): self.limited = set(limited)
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)
def api_error(code, details=None):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "S", "details": details or []}})
class Models:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, **by): self.by, self.calls = by, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(dict(model=model, thinking=thinking_level, prompt=request.user_prompt, system=system_prompt,
                               images=[i.label for i in request.images]))
        b = self.by.get(model, "")
        if isinstance(b, tuple): await asyncio.sleep(b[1]); return b[2] if len(b) > 2 else ""
        if isinstance(b, BaseException): raise b
        return b

WIN = WritingTarget(77, 4242, "Google-chrome", "Inbox - Gmail", 0, 0, 1920, 1080)
REQ = "write a reply saying I'll be there by 5"
DRAFT = "I'll be there by 5."
def run(models, capture=None, fields_of=None, limits=None, target=WIN, ft=0.3, st=0.5, draft=DRAFT, rt=0.2):
    return asyncio.run(F.check_plan(draft, __import__("gate_fakes").words(REQ), target, models, "fast", "strong",
                                    limits or Limits(), capture or capture_ok(), fields_of or fields_ok(), ft, st,
                                    retry_timeout_s=rt))
import json as _json
def go(*steps, status="go", **extra):
    return _json.dumps(dict(status=status, why=extra.pop("why", ""), name_on_screen=extra.pop("name", None), steps=list(steps), **extra))
BODY = {"box": 3, "do": "type", "what": "message", "main": True, "text": "Hey Sam,\n\nI'll be there by 5.\n\nBest regards,\n{MY_NAME}"}

# ============ 1. the plan: Gemini picks boxes, writes the text, picks the order
m = Models(fast=go(BODY))
r = run(m)
check("focus in To, the model picks the body: go, one step into Message Body",
      r.status == F.GO and len(r.steps) == 1 and r.steps[0].place.field.name == "Message Body", r)
check("...the text is the model's final text, {MY_NAME} left for Clicky", r.steps[0].text.endswith("Best regards,\n{MY_NAME}"))
check("...where focus was is reported (To)", r.focused is not None and r.focused.name == "To recipients")
check("...decided by the fast model, one call, thinking low", r.decided_by == "fast" and [c["model"] for c in m.calls] == ["fast"] and m.calls[0]["thinking"] == "low")
c = m.calls[0]
check("the request carries the whole-screen screenshot, labelled", c["images"] == ["screen1 — primary focus"], c["images"])
check("the prompt lists every box, numbered, with focus, kind and text",
      '1. "To recipients" (entry, one line, HAS FOCUS)' in c["prompt"] and '3. "Message Body" (text, multi-line)' in c["prompt"]
      and "text: empty" in c["prompt"], c["prompt"][:400])
check("box positions are given on the screenshot's 0-1000 scale", "screen1 at (208, 199)" in c["prompt"], c["prompt"][:500])
check("the prompt carries the request and the draft", REQ in c["prompt"] and "clicky's draft: \"I'll be there by 5.\"" in c["prompt"])
check("the rules: per-app style, email format, {MY_NAME}, never remove unasked, stop",
      all(k in c["system"] for k in ("Hey <their name>,", "Thanks,", "Best regards,", "{MY_NAME}", '"replace"', '"quote"', '"stop"', "notepad", "messaging")))
GM = [field("0:1", "To recipients", focused=True, y=200), field("0:2", "Subject", y=240),
      field("0:3", "Message Body", multi=True, y=290, h=400, text="\n\n--\nSam's signature")]
m = Models(fast=go({"box": 1, "do": "type", "what": "recipient address", "text": "sam@x.com"},
                   {"box": 2, "do": "type", "what": "subject", "text": "Running late"},
                   {"box": 3, "do": "add_start", "what": "message", "main": True, "text": "Hey Sam,\n\nBy 5."}, name="Shahmeer Khan"))
r = run(m, fields_of=fields_ok(GM))
check("several boxes: kept in the model's order", [s.place.field.id for s in r.steps] == ["0:1", "0:2", "0:3"])
check("...each with its action and what it is", [s.do for s in r.steps] == ["type", "type", "add_start"] and r.steps[1].what == "subject")
check("...the main text is the one marked", [s.main for s in r.steps] == [False, False, True])
check("...the text already in a box (a signature) went to the model", "Sam's signature" in m.calls[0]["prompt"])
check("name read from the screen is passed on", r.name_on_screen == "Shahmeer Khan")
r = run(Models(fast=go({"box": 3, "text": "hi"})))
check("one step, nothing marked: it is the main text; no 'do' means type", r.steps[0].main and r.steps[0].do == F.TYPE)
r = run(Models(fast=go({"box": 1, "text": "a", "main": True}, {"box": 3, "text": "b", "main": True})))
check("two marked main: only the first counts", [s.main for s in r.steps] == [True, False])
r = run(Models(fast=go({"box": 3, "do": "replace", "quote": "change the body", "text": "x"})))
check("replace keeps the quoted words for the code check", r.steps[0].do == F.REPLACE and r.steps[0].quote == "change the body")

m = Models(fast=go(BODY))
run(m, capture=capture_ok(two=True))
check("all monitors go to the model", m.calls[0]["images"] == ["screen1 — primary focus", "screen2"])

# ============ 2. points: the backup
r = run(Models(fast=go({"point": [500, 500], "screen": 1, "text": "hi"})), fields_of=fields_ok([field("0:1", "To recipients", focused=True, y=200)]))
pt = r.steps[0].place.point
check("box not in the list: a point, turned into screen pixels", r.status == F.GO and r.steps[0].place.field is None and pt == (960, 540), pt)
r = run(Models(fast=go({"point": [52, 190], "screen": 1, "text": "hi"})))
check("a point that lands on a listed field: that field, reached through accessibility",
      r.steps[0].place.field is not None and r.steps[0].place.field.name == "To recipients")
r = run(Models(fast=go({"point": [500, 500], "screen": 2, "text": "hi"})), capture=capture_ok(two=True), fields_of=fields_ok([]))
check("a point on screen 2 uses that monitor's position", r.steps[0].place.point == (1920 + 960, 540), r.steps[0].place.point)

# ============ 3. unsure, stop and failures
r = run(Models(fast=go({"what": "recipient address", "text": "sam@x.com"}, {"what": "message", "main": True, "text": "hi"}, status="unsure")))
check("unsure → unsure, the pieces kept without boxes", r.status == F.UNSURE and [s.place for s in r.steps] == [None, None] and r.steps[1].main)
r = run(Models(fast=go(status="unsure")))
check("unsure with no pieces → the draft is the one piece", r.status == F.UNSURE and [s.text for s in r.steps] == [DRAFT] and r.why)
r = run(Models(fast=go(status="stop", why="the subject already says something else")))
check("stop → stop with the model's reason", r.status == F.STOP and r.why == "the subject already says something else")
r = run(Models(fast="x"), capture=capture_fails)
check("screenshot fails → failed, no model call", r.status == F.FAILED and r.why == "couldn't take a screenshot")
m = Models(fast="x"); r = run(m, capture=capture_empty)
check("empty screenshot → failed", r.status == F.FAILED and m.calls == [])
m = Models(fast="x"); r = run(m, fields_of=fields_none)
check("no field list → failed, no model call", r.status == F.FAILED and "couldn't list the text boxes" in r.why and m.calls == [])
r = run(Models(fast="x"), target=None)
check("no remembered window → failed", r.status == F.FAILED and r.why == "there was no window to type into")
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words("q"), WIN, None, "fast", "strong", Limits(), capture_ok(), fields_ok()))
check("Gemini not set up → failed", r.status == F.FAILED)
check("the failure text", F.FAILED_TEXT == "Couldn't find a suitable place to type or paste the text in. Here is what you can type in it:")

# ============ 4. the chain: fast 4 s, then strong 6 s
OK = go(BODY)
for name, err in (("busy", api_error(503)), ("rate-limited", api_error(429)), ("network", RuntimeError("down"))):
    m = Models(fast=err, strong=OK)
    r = run(m)
    check(f"fast {name} → strong decides", r.status == F.GO and r.decided_by == "strong" and [c["model"] for c in m.calls] == ["fast", "strong"])
for name, reply in (("not json", "the body, obviously"), ("box out of range", go({"box": 9, "text": "x"})),
                    ("no status", '{"steps": []}'), ("go with no steps", go()),
                    ("go step with no box", go({"text": "x"})), ("point off the scale", go({"point": [1500, 3], "text": "x"})),
                    ("empty text", go({"box": 3, "text": "  "})), ("unknown action", go({"box": 3, "do": "delete", "text": "x"})),
                    ("two pieces for one box", go({"box": 3, "text": "a"}, {"box": 3, "text": "b"})),
                    ("steps not a list", '{"status": "go", "steps": 3}')):
    m = Models(fast=reply, strong=OK)
    r = run(m)
    check(f"fast reply unreadable ({name}) → strong decides", r.decided_by == "strong", r)
m = Models(fast=RuntimeError("a"), strong=RuntimeError("b"))
r = run(m)
check("both models fail → fast, strong, fast retry, then unsure (click wait) with the draft as one piece",
      r.status == F.UNSURE and r.no_plan and [c["model"] for c in m.calls] == ["fast", "strong", "fast"]
      and len(r.steps) == 1 and r.steps[0].text == DRAFT and r.steps[0].place is None, (r.status, m.calls))
lim = Limits()
m = Models(fast=api_error(429, [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]), strong=OK)
r = run(m, limits=lim)
check("fast daily limit → remembered, strong decides", r.decided_by == "strong" and lim.is_daily_limited("fast"))
m = Models(fast=OK, strong=OK)
t0 = time.monotonic(); r = run(m, limits=Limits({"fast"}))
check("a daily-limited fast model is skipped with no delay", [c["model"] for c in m.calls] == ["strong"] and time.monotonic() - t0 < 0.2)
m = Models(fast="x", strong="x")
r = run(m, limits=Limits({"fast", "strong"}))
check("both daily-limited → failed, no calls", r.status == F.FAILED and m.calls == [])
m = Models(fast=("sleep", 2, OK), strong=OK)
t0 = time.monotonic(); r = run(m); dt = time.monotonic() - t0
check("fast too slow → stopped at its timeout, strong decides", r.decided_by == "strong" and 0.28 < dt < 0.5, f"{dt:.2f}s")
m = Models(fast=("sleep", 2), strong=("sleep", 2))
t0 = time.monotonic(); r = run(m); dt = time.monotonic() - t0
check("both too slow → unsure (click wait) after fast + strong + retry timeouts", r.status == F.UNSURE and r.no_plan and 0.98 < dt < 1.2, f"{dt:.2f}s")
check("real timeouts are 3 s, 3 s and a 2 s retry (click-wait match: 4 s)",
      F.FAST_TIMEOUT_S == 3.0 and F.STRONG_TIMEOUT_S == 3.0 and F.RETRY_TIMEOUT_S == 2.0 and F.MATCH_TIMEOUT_S == 4.0)
async def cancelled():
    t = asyncio.ensure_future(F.check_plan(DRAFT, __import__("gate_fakes").words("q"), WIN, Models(fast=("sleep", 5)), "fast", "strong", Limits(), capture_ok(), fields_ok()))
    await asyncio.sleep(0.05); t.cancel()
    try: await t; return False
    except asyncio.CancelledError: return True
check("cancelling the check (Esc) stops it cleanly", asyncio.run(cancelled()))

# ============ 4b. the click wait: which piece fits the clicked box (fast model only, 4 s)
PIECES = [F.Step("sam@x.com", "recipient address"), F.Step("Running late", "subject"), F.Step("Hey Sam,", "message", main=True)]
SUBJ = field("", "Subject", y=240)
def match(models, pieces=PIECES, limits=None, t=0.3):
    return asyncio.run(F.match_piece(pieces, SUBJ, WIN, models, "fast", limits or Limits(), [], t))
m = Models(fast='{"piece": 2}')
check("clicked Subject → the subject piece", match(m) == (1, ""))
check("...one fast call, describing the box and the pieces",
      [c["model"] for c in m.calls] == ["fast"] and '"Subject"' in m.calls[0]["prompt"] and "2. subject:" in m.calls[0]["prompt"])
m = Models(fast="x")
check("one piece left: no call, it goes in the clicked box", asyncio.run(F.match_piece(PIECES[:1], SUBJ, WIN, m, "fast", Limits(), [])) == (0, "") and m.calls == [])
check("no piece fits → none, with the model's reason", match(Models(fast='{"piece": null, "why": "that is the search box"}')) == (None, "that is the search box"))
idx, why = match(Models(fast=RuntimeError("down")))
check("model fails → none, with a reason (the wait goes on)", idx is None and why)
idx, why = match(Models(fast='{"piece": 7}'))
check("piece out of range → none", idx is None and why)
t0 = time.monotonic(); idx, why = match(Models(fast=("sleep", 2))); dt = time.monotonic() - t0
check("too slow → stopped at its timeout, none", idx is None and dt < 0.5, f"{dt:.2f}s")
m = Models(fast='{"piece": 1}')
check("daily-limited fast model → no call, none", match(m, limits=Limits({"fast"}))[0] is None and m.calls == [])

# ============ 5. reaching the box: accessibility first, the backup click with the pointer put back
calls = []
ACTIVE = {"id": 77}
F.active_window_target = lambda: WritingTarget(ACTIVE["id"], 4242, "Google-chrome", "Gmail", 0, 0, 1920, 1080)
def fdict(f): return dict(id="", role=f.role, name=f.name, description="", multi_line=f.multi_line, focused=True,
                          x=f.x, y=f.y, w=f.w, h=f.h, readable=True, text=f.text, length=f.length)
FOCUSED = {"box": GMAIL[2]}
async def fake_atspi(cmd, pid, *args, text=""):
    calls.append(("atspi", cmd, pid, *args))
    if cmd == "focus":
        ok = args[0] != "0:bad"
        if ok: FOCUSED["box"] = next((f for f in GMAIL if f.id == args[0]), FOCUSED["box"])
        return {"ok": ok, "why": "focus didn't move to that field"}
    if cmd == "focused":
        return {"ok": True, "field": fdict(FOCUSED["box"])} if FOCUSED["box"] is not None else {"ok": False}
    if cmd == "at":  # what is at the click point: a text box (the refusals are in offline_closeup)
        return {"ok": True, "found": True, "kind": "text", "role": "entry", "name": "", "description": "", "extra": ""}
    return {"ok": False}
async def fake_run(*cmd, stdin=None, timeout=5.0):
    calls.append(("run",) + cmd)
    if cmd[:2] == ("xdotool", "getmouselocation"): return 0, "X=33\nY=44\nSCREEN=0\nWINDOW=1\n"
    return 0, ""
F.atspi, F._run = fake_atspi, fake_run
UNDER = {"id": 77}  # the window X finds under the pointer
F.window_under_pointer = lambda: UNDER["id"]
F.asyncio.sleep = (lambda real: (lambda s: real(0)))(asyncio.sleep)

calls.clear()
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(field=GMAIL[2])))
check("listed field: focus moved through accessibility, no click, then confirmed",
      ok and calls == [("atspi", "focus", 4242, "0:3"), ("atspi", "focused", 4242)], calls)
check("...the focused box comes back, read again (its text as it is now)", box is not None and box.name == "Message Body")
calls.clear()
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(field=field("0:bad", "x"))))
check("focus won't move → not ok, with the reason", not ok and why == "focus didn't move to that field")
FOCUSED["box"] = GMAIL[0]
async def focus_but_stays(cmd, pid, *args, text=""):
    if cmd == "focus": return {"ok": True}
    return await fake_atspi(cmd, pid, *args, text=text)
F.atspi = focus_but_stays
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(field=GMAIL[2])))
check("focus reported moved, but another box has it → not ok", not ok and why == "focus didn't stay in that box")
F.atspi = fake_atspi

BODY_AT = field("", "Message Body", multi=True, x=0, y=290, w=1920, h=400)
FOCUSED["box"] = BODY_AT; calls.clear()
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(point=(960, 540))))
runs = [c[1:] for c in calls if c[0] == "run"]
check("backup click: pointer read, click at the point, pointer put back",
      ok and runs == [("xdotool", "getmouselocation", "--shell"), ("xdotool", "mousemove", "--sync", "960", "540"), ("xdotool", "click", "1"),
                      ("xdotool", "mousemove", "--sync", "33", "44")], runs)
check("...then it confirms the box under the point has focus", ("atspi", "focused", 4242) in calls and box.name == "Message Body")
for under in (9, None):
    UNDER["id"] = under; calls.clear()
    ok, why, box = asyncio.run(F.move_to(WIN, F.Place(point=(960, 540))))
    check(f"{'another window is over that spot' if under else 'what is under the pointer cannot be told'} → no click, pointer put back",
          not ok and "another window" in why and not any("click" in c for c in calls if c[0] == "run")
          and calls[-1] == ("run", "xdotool", "mousemove", "--sync", "33", "44"), calls)
UNDER["id"] = 77
FOCUSED["box"] = None; calls.clear()
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(point=(960, 540))))
check("click didn't land in a text box → not ok (nothing will be typed), pointer still put back",
      not ok and why == "focus didn't move to a text box" and ("run", "xdotool", "mousemove", "--sync", "33", "44") in calls)
FOCUSED["box"] = GMAIL[0]
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(point=(960, 540))))
check("click landed, but focus is in a different box → not ok", not ok and why == "focus went to a different box than the one clicked")
FOCUSED["box"] = BODY_AT
ACTIVE["id"] = 5; calls.clear()
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(point=(960, 540))))
check("remembered window not active → no click at all", not ok and not any(c[0] == "run" and "click" in c for c in calls), calls)
ACTIVE["id"] = 77
ok, why, box = asyncio.run(F.move_to(WritingTarget(77, 4242, "Firefox", "y", 0, 0, 800, 600), F.Place(point=(960, 540))))
check("a point outside the remembered window → no click", not ok and why == "that spot isn't inside the window")
switch = {"n": 0}
def active_then_other():
    switch["n"] += 1
    return WritingTarget(77 if switch["n"] == 1 else 9, 4242, "Google-chrome", "Gmail", 0, 0, 1920, 1080)
F.active_window_target = active_then_other; calls.clear()
ok, why, box = asyncio.run(F.move_to(WIN, F.Place(point=(960, 540))))
check("the click moved to another window (a link) → not ok", not ok and why == "the click moved away from that window")
check("same box: a rich-text part inside the listed box counts", GMAIL[2].same_box(field("", "", multi=True, y=300, h=20))
      and not GMAIL[2].same_box(GMAIL[0]))

# ============ logging: box names, kinds, empty or not, and the plan as actions and box numbers; never text
import logging as _logging
class _Grab(_logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, rec): self.lines.append(rec.getMessage())
grab = _Grab(); F.logger.addHandler(grab); F.logger.setLevel(_logging.INFO)
SECRET = [field("0:1", "To recipients", y=200, text="sam.secret@example.com"), field("0:2", "Subject", y=240),
          field("0:3", "Message Body", multi=True, y=290, h=400, text="\n\n-- \nSecret Signature")]
subj = {"box": 2, "do": "type", "what": "subject", "text": "Secret subject words"}
r = run(Models(fast=go(subj, dict(BODY, do="add_start"))), fields_of=fields_ok(SECRET))
log = "\n".join(grab.lines)
check("log: the box count, names, kinds and empty-or-not", '3 text boxes in Google-chrome' in log
      and '1 "To recipients" (entry, one line, has text)' in log and '2 "Subject" (entry, one line, empty)' in log
      and '3 "Message Body" (text, multi-line, has text)' in log, log)
check("log: the plan as actions and box numbers", "plan by fast: go: type box 2, add_start box 3 (main)" in log, log)
check("log: never any text (box text, the plan's text, the draft, the request)",
      not any(w in log for w in ("secret", "Secret", "Hey Sam", "there by 5", "I'll be")), log)
grab.lines.clear()
run(Models(fast=go(dict(BODY, box=None, point=[500, 500], screen=1))), fields_of=fields_ok([]))
log = "\n".join(grab.lines)
check("log: no boxes listed is said, and a click point is logged as 'a point'",
      "no text boxes listed in Google-chrome" in log and "go: type a point (main)" in log, log)
F.logger.removeHandler(grab)

# ============ follow-ups: the check gets what Clicky typed last time, and where
BODY_NOW = field("0:3", "Message Body", multi=True, y=290, h=400, text="Hey Sam,\n\nThere by 5.\n\n-- \nsig")
EARLIER = [F.Earlier("Hey Sam,\n\nThere by 5.", "message", "Message Body", field("", "Message Body", multi=True, y=300, h=380))]
m = Models(fast=go({"box": 3, "do": "rewrite", "what": "message", "main": True, "text": "Hey Sam, by 5."}))
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words("make it shorter"), WIN, m, "fast", "strong", Limits(), capture_ok(),
                             fields_ok([GMAIL[0], GMAIL[1], BODY_NOW]), 0.3, 0.5, earlier=EARLIER))
p = m.calls[0]["prompt"]
check("follow-up prompt: says what Clicky typed last time and into which box",
      'what clicky typed last time in this window' in p and '- into "Message Body" (message): "Hey Sam,\\n\\nThere by 5."' in p, p)
check("...and marks that box in the list", '3. "Message Body" (text, multi-line, clicky typed into it last time)' in p, p)
check("...'rewrite' is read as a step for that box", r.status == F.GO and r.steps[0].do == F.REWRITE and r.steps[0].place.field.name == "Message Body")
p0 = F._prompt(DRAFT, __import__("gate_fakes").words(REQ), WIN, GMAIL, screens())
check("no follow-up: no 'last time' section, no mark", "last time" not in p0)
check("the instructions explain rewrite and follow-ups (each piece in its own box, no 'Subject:' in the message)",
      '"rewrite"' in F.PLAN_SYSTEM_PROMPT and 'never put a label like "Subject:" into the message' in F.PLAN_SYSTEM_PROMPT)

check("the instructions: an empty box where something clearly belongs (an email subject) is written from the message",
      "if the window has an empty box where something clearly belongs (like an email subject), write it from the message" in F.PLAN_SYSTEM_PROMPT
      and "never make one up" in F.PLAN_SYSTEM_PROMPT)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
