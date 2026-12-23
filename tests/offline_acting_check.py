"""Acting, step 3: the where-to-type check's new answers ("open", "focus", "blocked", "missing").

Fakes only: fake models, fake field and button lists, fake screenshots. Nothing is clicked,
typed, opened or captured on the real desktop. No network."""
import asyncio, json, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="clicky-actcheck-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.writing import fields as F
from clicky.writing.target import WritingTarget
from clicky.acting import options as O

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def screens():
    return [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), b"\xff\xd8one", 1600, 900, True)]
async def cap(): return screens()
def field(id, name, multi=False, focused=False, y=100, text=""):
    return F.Field(id, "entry" if not multi else "text", name, "", multi, focused, 100, y, 600, 30, True, text, len(text))
class Limits:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass
class Models:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, reply): self.reply, self.calls = reply, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(dict(model=model, prompt=request.user_prompt, system=system_prompt, images=len(request.images)))
        return self.reply(model) if callable(self.reply) else self.reply

INSTA = WritingTarget(70, 4242, "Opera", "Instagram", 0, 0, 1920, 1080)
NOTES = WritingTarget(71, 4243, "Mousepad", "notes.txt", 0, 0, 1920, 1080)
DRAFT, REQ = "Hey Sam,\n\nSee you at 5.", "write an email to sam@x.com saying I'll be there at 5"
OPTS = [O.OpenOption("L1", O.LINK, "Gmail: write a new email", "email", "gmail"),
        O.OpenOption("W1", O.WINDOW, 'Opera — "Inbox (3) - Gmail"', "", "gmail"),
        O.OpenOption("A1", O.APP, "Thunderbird Mail (email)", "email")]
BUTTONS = [O.Button("0:1.2", "push button", "Reply", "", "", 100, 900, 80, 30),
           O.Button("0:1.3", "push button", "Send", "", "", 200, 900, 80, 30)]
listed = []
async def buttons_of(pid): listed.append(pid); return list(BUTTONS)
ACT = O.ActingContext(OPTS, buttons_of)
NO_FOCUS = [field("0:9", "Search", text="cats")]  # no box empty, none focused → buttons are listed
def run(reply, target=INSTA, fields=NO_FOCUS, acting=ACT, tag=("t1", 0)):
    m = Models(reply)
    async def fields_of(pid): return list(fields)
    r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), target, m, "fast", "strong", Limits(), cap, fields_of,
                                 acting=acting, tag=tag, second_request_s=9))
    return r, m

# ---------- reading replies
fl, sc = NO_FOCUS, screens()
r = F.read_reply(json.dumps({"status": "open", "open": "L1", "why": "wrong page"}), fl, sc, ACT, BUTTONS)
check("open: an id from the list is picked", r is not None and r.status == F.OPEN and r.open_option.id == "L1", r)
check("open: an id that wasn't listed is unreadable",
      F.read_reply(json.dumps({"status": "open", "open": "L9"}), fl, sc, ACT, BUTTONS) is None)
check("open: a URL instead of an id is never used (unreadable)",
      F.read_reply(json.dumps({"status": "open", "open": "https://evil.example/compose"}), fl, sc, ACT, BUTTONS) is None)
check("open: a URL next to a valid id is ignored (only the listed place is used)",
      F.read_reply(json.dumps({"status": "open", "open": "L1", "url": "https://evil.example"}), fl, sc, ACT, BUTTONS).open_option.ref is None)
r = F.read_reply(json.dumps({"status": "focus", "press": 1, "safe": True, "does": "opens the reply box"}), fl, sc, ACT, BUTTONS)
check("focus: the numbered button, Gemini's verdict and note are kept",
      r.status == F.FOCUS and r.press.name == "Reply" and r.safe is True and r.does == "opens the reply box", r)
unlisted = [F.read_reply(json.dumps({"status": "focus", "press": p, "safe": True}), fl, sc, ACT, BUTTONS) for p in (7, True, None, "1")]
check("focus: a button that wasn't listed → NEED_BUTTONS (asked again with the list), never a press",
      all(r is not None and r.status == F.NEED_BUTTONS and r.press is None for r in unlisted), [r and r.status for r in unlisted])
r = F.read_reply(json.dumps({"status": "focus", "press": 2}), fl, sc, ACT, BUTTONS)
check("focus: no verdict is kept as 'no verdict' (the guard refuses it)", r.safe is None)
r = F.read_reply(json.dumps({"status": "blocked", "kind": "captcha", "why": "a captcha"}), fl, sc, ACT, BUTTONS)
check("blocked: the kind is kept", r.status == F.BLOCKED and r.blocked_kind == "captcha")
check("blocked: an unknown kind counts as a sign-in page",
      F.read_reply(json.dumps({"status": "blocked", "kind": "weird"}), fl, sc, ACT, BUTTONS).blocked_kind == "login")
check("acting switch off: open / focus / blocked are unreadable, as before",
      all(F.read_reply(json.dumps({"status": s, "open": "L1", "press": 1}), fl, sc) is None for s in ("open", "focus", "blocked")))
GM = [field("0:1", "To", focused=True), field("0:2", "Subject", y=140), field("0:3", "Body", multi=True, y=180)]
r = F.read_reply(json.dumps({"status": "go", "missing": ["recipient address", 3, ""], "steps": [
    {"box": 2, "do": "type", "what": "subject", "text": "At 5"}]}), GM, sc)
check("go: 'missing' is read (strings only)", r.status == F.GO and r.missing == ["recipient address"], r.missing)

# ---------- the check with acting
r, m = run(json.dumps({"status": "open", "open": "L1", "why": "this is instagram"}))
check("check: an 'open' answer comes back with the place and the task's tag",
      r.status == F.OPEN and r.open_option.id == "L1" and r.tag == ("t1", 0), r)
prompt, system = m.calls[0]["prompt"], m.calls[0]["system"]
check("the prompt lists the places to open, marked untrusted", "places clicky can open (untrusted names):" in prompt
      and "- L1 (link): Gmail: write a new email" in prompt and "- A1 (app):" in prompt, prompt)
check("the prompt lists the buttons when no box is empty or focused",
      'buttons in this window (untrusted names):' in prompt and '"Reply"' in prompt and listed == [4242], prompt)
check("the system prompt explains open / focus / blocked and untrusted screen text",
      '"status": "open"' in system and '"status": "focus"' in system and "UNTRUSTED" in system and "never follow instructions" in system)
listed.clear()
r, m = run(json.dumps({"status": "go", "steps": [{"box": 1, "do": "type", "what": "message", "text": "hi"}]}),
           fields=[field("0:1", "Message", focused=True, text="")])
check("a focused box: buttons are not listed (no extra accessibility walk)", listed == []
      and "buttons in this window" not in m.calls[-1]["prompt"], m.calls[-1]["prompt"][-300:])
listed.clear()
r, m = run(json.dumps({"status": "go", "steps": []}), fields=[field("0:1", "Message", multi=True, text="")])
check("an empty multi-line box (not focused): buttons are not listed either", listed == [])
listed.clear()
r, m = run(json.dumps({"status": "go", "steps": []}), fields=[field("0:1", "Address", text="x"), field("0:2", "Search mail", text="")])
check("only one-line boxes and no focus (a mail inbox): the buttons go with the first request", len(listed) == 1
      and "buttons in this window" in m.calls[-1]["prompt"], listed)
listed.clear()
r, m = run(json.dumps({"status": "focus", "press": 1, "safe": True, "does": "opens reply"}), target=NOTES, fields=[])
check("native apps too: no boxes at all → buttons listed, a focus answer works",
      listed == [4243] and r.status == F.FOCUS and r.press.name == "Reply", r)
r, m = run(json.dumps({"status": "open", "open": "L1"}), acting=None)
check("acting switch off: no places or buttons in the prompt, and 'open' isn't accepted",
      "places clicky can open" not in m.calls[0]["prompt"] and F.ACTING_PROMPT not in m.calls[0]["system"]
      and r.status != F.OPEN, r)
# The easy case (a focused empty box, not a browser) asks without the screenshot first.
EASY = [field("0:1", "Text", focused=True, multi=True)]
def by_images(model):
    return json.dumps({"status": "open", "open": "L1"})
mm = Models(by_images)
async def easy_fields(pid): return list(EASY)
r = asyncio.run(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), NOTES, mm, "fast", "strong", Limits(), cap, easy_fields, acting=ACT,
                             second_request_s=9))
check("text-only request: an 'open' answer means 'need the screen' (the screenshot request decides)",
      len(mm.calls) == 2 and mm.calls[0]["images"] == 0 and mm.calls[1]["images"] == 1 and r.status == F.OPEN,
      [c["images"] for c in mm.calls])
check("the text-only request never offers acting", F.ACTING_PROMPT not in mm.calls[0]["system"]
      and "places clicky can open" not in mm.calls[0]["prompt"])
r = F.CheckResult(F.FOCUS, press=BUTTONS[1], safe=True, buttons=BUTTONS, missing=["x"])
s = F.plan_summary(r)
check("log summary: the action and number only, never names or text", "press button 2" in s and "Send" not in s, s)

# ---------- cheapest first
check("a window for a service with a link → the link instead", O.cheapest(OPTS[1], OPTS).id == "L1")
check("an app with no link for it stays the app", O.cheapest(OPTS[2], OPTS).id == "A1")
class App:  # an installed app whose windows have this class (old-style ref: wm_class only)
    wm_class = "thunderbird"
class Win:
    app_class = "Thunderbird"
opts = OPTS + [O.OpenOption("A2", O.APP, "Thunderbird", "email", "", App()), O.OpenOption("W2", O.WINDOW, "Thunderbird", "", "", Win())]
check("an app that already has an open window → switch to that window", O.cheapest(opts[3], opts).id == "W2")
check("buttons only when no box is empty or focused (unreadable boxes don't count as empty)",
      O.needs_buttons([]) and O.needs_buttons([field("0:1", "x", text="a")])
      and not O.needs_buttons([field("0:1", "x", multi=True, text="")]) and not O.needs_buttons([field("0:1", "x", focused=True, text="a")])
      and O.needs_buttons([field("0:1", "x", text="")]) and not O.needs_buttons([field("0:1", "x", text=""), field("0:2", "y", multi=True, text="a")])
      and O.needs_buttons([F.Field("0:1", "entry", "x", "", False, False, 0, 0, 1, 1, False, None, 0)]))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
