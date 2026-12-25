"""Step B: the general safety rules, typing the plan in order, the click wait, the user's name.

Fakes only: fake models, fake focus moves, fake typer, fake focus polling. Nothing is clicked,
typed or captured on the real desktop. No network."""
import asyncio, json, os, sys, time, tempfile, shutil
sys.path.insert(0, sys.argv[1])
TMPROOT = tempfile.mkdtemp(prefix="clicky-fill-")
os.environ["XDG_STATE_HOME"] = TMPROOT
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from clicky.writing import fields as F
from clicky.writing import fill as FL
from clicky.writing import my_name as N
from clicky.writing.target import WritingTarget
from clicky.writing.typer import TypeResult
from clicky import state_store as SS
from clicky.config import Settings

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def field(id, name, multi=False, focused=False, x=100, y=100, w=600, h=30, text=""):
    return F.Field(id, "entry" if not multi else "text", name, "", multi, focused, x, y, w, h, True, text, len(text))
TO, SUBJ = field("0:1", "To recipients", focused=True, y=200), field("0:2", "Subject", y=240)
BODY = field("0:3", "Message Body", multi=True, y=290, h=400)
SIGBODY = field("0:3", "Message Body", multi=True, y=290, h=400, text="\n\n--\nSam Signature")
REQ = "email sam@x.com that I'll be there by 5, call me on 555 123 4567"
DRAFT = "I'll be there by 5."
def step(f, text, do="type", what="", main=False, quote=""):
    return F.Step(text, what, do, F.Place(field=f), main, quote)
WIN = WritingTarget(77, 4242, "Google-chrome", "Gmail", 0, 0, 1920, 1080)

# ============ 1. rule 1: nothing removed unasked; the contact check
check("plain plan into empty boxes: allowed", FL.vet([step(TO, "sam@x.com"), step(SUBJ, "Running late"), step(BODY, "Hey Sam,")], REQ, DRAFT, [TO, SUBJ, BODY]) is None)
why = FL.vet([step(field("0:2", "Subject", text="Re: lunch"), "Running late")], REQ, DRAFT, [])
check("'type' into a box that has text → stop, says which box", why == "Subject already has text in it", why)
check("adding at the start of a box with text (a signature): allowed", FL.vet([step(SIGBODY, "Hey", do="add_start")], REQ, DRAFT, [SIGBODY]) is None)
why = FL.vet([step(field("0:2", "Subject", text="Re: lunch"), "Lunch moved", do="replace", quote="")], REQ, DRAFT, [])
check("replace with no quote → stop", why and "doesn't clearly ask" in why, why)
why = FL.vet([step(SUBJ, "x", do="replace", quote="change the subject")], REQ, DRAFT, [])
check("replace quoting words that aren't in the request → stop", why and "doesn't clearly ask" in why)
R2 = "Change the  Subject to lunch moved"
check("replace quoting the request's own words: allowed (case and spacing aside)",
      FL.vet([step(SUBJ, "Lunch moved", do="replace", quote="change the subject")], R2, DRAFT, []) is None)
check("a one-word quote isn't enough", not FL.quote_in_request("change", R2))
why = FL.vet([step(TO, "sammy@x.com")], REQ, DRAFT, [TO])
check("an address not in the words, draft or boxes → stop, names it", why and "sammy@x.com" in why, why)
check("an address in the request: allowed", FL.vet([step(TO, "SAM@x.com")], REQ, DRAFT, [TO]) is None)
check("an address already in a box (a reply thread box): allowed",
      FL.vet([step(BODY, "write to ann@y.org")], "reply", DRAFT, [field("0:9", "From", text="ann@y.org")]) is None)
check("a phone number from the request, written differently: allowed", FL.vet([step(BODY, "Call me on (555) 123-4567.")], REQ, DRAFT, []) is None)
why = FL.vet([step(BODY, "Call me on 555 999 0000.")], REQ, DRAFT, [])
check("a phone number that isn't anywhere → stop", why is not None, why)
why = FL.vet([step(BODY, "see https://evil.example/x")], REQ, DRAFT, [])
check("a made-up link → stop", why and "https://evil.example/x" in why, why)
check("a link from the draft: allowed", FL.vet([step(BODY, "see www.site.com/a.")], "x", "notes at www.site.com/a", []) is None)
check("dates and times aren't phone numbers", FL.vet([step(BODY, "on 2026-10-31 at 10:30")], "x", "y", []) is None)
check("{MY_NAME} isn't a contact", FL.vet([step(BODY, "Best regards,\n{MY_NAME}")], "x", "y", []) is None)

# ============ 2. adding next to existing text; what the bubble shows
check("add at the start of a body with a signature: a blank line kept between",
      FL.with_gap(step(SIGBODY, "Hey Sam,", do="add_start"), field("", "b", multi=True, text="--\nSig")) == "Hey Sam,\n\n")
check("...no extra gap when the body already starts with a blank line", FL.with_gap(step(SIGBODY, "Hey", do="add_start"), SIGBODY) == "Hey")
check("add at the end: a blank line before", FL.with_gap(step(BODY, "P.S.", do="add_end"), field("", "b", multi=True, text="Hi")) == "\n\nP.S.")
check("one-line box: a space instead", FL.with_gap(step(SUBJ, "(late)", do="add_end"), field("", "s", text="Lunch")) == " (late)")
check("'type' into an empty box: the text as it is", FL.with_gap(step(BODY, "Hi"), BODY) == "Hi")
st = FL.shown_text([step(TO, "sam@x.com", what="recipient address"), step(SUBJ, "Late", what="subject"), step(BODY, "Hey Sam,\n\nBy 5.", main=True)])
check("bubble, several boxes: labelled lines, then the main text", st == "Recipient address: sam@x.com\nSubject: Late\n\nHey Sam,\n\nBy 5.", st)
check("bubble, one box: just the text", FL.shown_text([step(BODY, "Hi")]) == "Hi")

# ============ 3. typing the plan in order
class FakeDesk:
    def __init__(self, boxes, fail_move=None, fail_type=None, grow=None, stop_at=None):
        self.boxes = {b.id: b for b in boxes}; self.log = []
        self.fail_move, self.fail_type, self.grow, self.stop_at = fail_move, fail_type, grow, stop_at
    async def activate(self, target): self.log.append(("activate",)); return True
    async def move(self, target, place):
        self.log.append(("move", place.field.id))
        if place.field.id == self.fail_move: return False, "focus didn't move to that field", None
        box = self.boxes[place.field.id]
        if place.field.id == self.grow: box = field(box.id, box.name, text="typed by the user meanwhile")
        self.focus = box.id
        return True, "", box
    async def type_text(self, target, text, cancel, where):
        self.log.append(("type", self.focus, where, text))
        if self.focus == self.stop_at: cancel.set(); return TypeResult(True, "keys", text[:3], 3, "stopped", stopped=True)
        if self.focus == self.fail_type: return TypeResult(False, why_not="focus moved away while typing")
        return TypeResult(True, "inserted directly", text, len(text))
PLAN = [step(TO, "sam@x.com", what="recipient address"), step(SUBJ, "Late", what="subject"),
        step(SIGBODY, "Hey Sam,", do="add_start", what="message", main=True)]
def go(desk, plan=PLAN):
    return asyncio.run(FL.run_steps(WIN, plan, desk.type_text, asyncio.Event(), desk.activate, desk.move))
d = FakeDesk([TO, SUBJ, SIGBODY]); o = go(d)
check("all three typed, in the plan's order, each after its own focus move",
      o.complete and [e for e in d.log if e[0] != "activate"] == [("move", "0:1"), ("type", "0:1", "caret", "sam@x.com"), ("move", "0:2"),
      ("type", "0:2", "caret", "Late"), ("move", "0:3"), ("type", "0:3", "start", "Hey Sam,")], d.log)
check("the window is brought back before each focus move", [e[0] for e in d.log][:2] == ["activate", "move"])
line = FL.outcome_line(o, TO, False)
check("bubble line: where it all went", line == "Typed into To recipients, Subject and Message Body.", line)
o1 = go(FakeDesk([BODY]), [step(BODY, "hi", main=True)])
check("bubble line notes where focus was when it moved elsewhere", FL.outcome_line(o1, TO, False) == "Typed into Message Body (focus was in To recipients).", FL.outcome_line(o1, TO, False))
d = FakeDesk([TO, SUBJ, SIGBODY], fail_move="0:2"); o = go(d)
check("a later box fails: stops there, the first stays typed, the rest kept",
      not o.complete and [t.label for t in o.typed] == ["To recipients"] and [s.what for s in o.rest] == ["subject", "message"]
      and not any(e[0] == "type" and e[1] == "0:3" for e in d.log), o.why)
line = FL.outcome_line(o, TO, True)
check("...the bubble says what went where and why it stopped; copied", line.startswith("Typed into To recipients. Stopped: couldn't reach Subject (focus didn't move to that field)")
      and line.endswith("It's copied to your clipboard."), line)
d = FakeDesk([TO, SUBJ, SIGBODY], grow="0:2"); o = go(d)
check("rule 3: a box that gained text since the check → nothing typed there, stop",
      [t.label for t in o.typed] == ["To recipients"] and "has text in it now" in o.why and not any(e[0] == "type" and e[1] == "0:2" for e in d.log), o.why)
d = FakeDesk([TO, SUBJ, SIGBODY], fail_type="0:3"); o = go(d)
check("typing fails in the last box → stop, that piece kept in the rest", [s.what for s in o.rest] == ["message"] and o.why == "focus moved away while typing (in Message Body)", o.why)
d = FakeDesk([TO, SUBJ, SIGBODY], stop_at="0:2"); o = go(d)
check("Esc mid-piece: stops, nothing after; the half-typed piece stays in the rest (shown in full)",
      o.stopped and [s.what for s in o.rest] == ["subject", "message"] and not any(e[0] == "move" and e[1] == "0:3" for e in d.log))
line = FL.outcome_line(o, TO, True)
check("...the bubble says how far it got", line == "Typed into To recipients. Typed 3 characters into Subject. Stopped; the rest is above, in full. It's copied to your clipboard.", line)
c = asyncio.Event(); c.set(); d = FakeDesk([TO])
o = asyncio.run(FL.run_steps(WIN, PLAN, d.type_text, c, d.activate, d.move))
check("Esc before anything: nothing moved or typed", o.stopped and d.log == [])
o = go(FakeDesk([TO]), [F.Step("hi", "message")])
check("a piece with no box can't be typed by the plan", "no box was chosen" in o.why)

# ============ 4. the click wait
class Clicks:
    """A scripted user: what has focus over time, and replies sent at given times."""
    def __init__(self, script, replies=()):
        self.script, self.t0, self.q = script, time.monotonic(), asyncio.Queue()
        self.replies = list(replies); self.typed = []; self.status = []; self.matches = []
    async def poll(self):
        t = time.monotonic() - self.t0
        for at, text in list(self.replies):
            if t >= at: self.q.put_nowait(text); self.replies.remove((at, text))
        now = None
        for at, box in self.script:
            if t >= at: now = box
        if now == FL.ELSEWHERE: return now
        return (WIN, now) if now is not None else None
    async def match(self, pieces, box, target):
        self.matches.append(box.name)
        if box.name == "Search": return None, "that's the search box"
        return next((i for i, p in enumerate(pieces) if p.what == {"To recipients": "recipient address", "Subject": "subject", "Message Body": "message"}[box.name]), None), "?"
    async def type_into(self, target, box, text):
        self.typed.append((box.name, text)); return TypeResult(True, "pasted", text, len(text))
def wait(c, pieces, wait_s=0.6):
    return asyncio.run(FL.click_wait(pieces, c.poll, c.q, c.match, c.type_into, c.status.append, wait_s, 0.02))
PIECES = [F.Step("sam@x.com", "recipient address"), F.Step("Late", "subject"), F.Step("Hey Sam,", "message", main=True)]
SEARCH = field("0:7", "Search", y=50)
c = Clicks([(0, TO), (0.05, BODY), (0.1, SEARCH), (0.15, SUBJ), (0.2, TO)])
o = wait(c, PIECES)
check("several pieces: each box clicked gets the piece that fits it, no 'done' needed",
      o.ended == "all" and c.typed == [("Message Body", "Hey Sam,"), ("Subject", "Late"), ("To recipients", "sam@x.com")], (o.ended, c.typed))
check("...focus already in To at the start isn't a click (To typed only once clicked again)", c.matches[0] == "Message Body")
check("...a box no piece fits: nothing typed there, the reason shown, still waiting",
      any("Nothing typed in Search: that's the search box" in s for s in c.status))
check("...after each piece the bubble says what's left", any("Now click the box for: recipient address and subject" in s for s in c.status), c.status)
c = Clicks([(0, BODY)], replies=[(0.1, "done")])
o = wait(c, PIECES)
check("several pieces, 'done' early: ends, nothing more typed, the rest kept", o.ended == "done" and c.typed == [] and len(o.rest) == 3)
c = Clicks([(0.05, SUBJ)])
t0 = time.monotonic(); o = wait(c, PIECES[:2] + [PIECES[2]], wait_s=0.3); dt = time.monotonic() - t0
check("no more clicks: times out, the rest kept", o.ended == "timeout" and [s.what for s in o.rest] == ["recipient address", "message"])
c = Clicks([(0, TO)], replies=[(0.05, "what's the weather")])
o = wait(c, PIECES)
check("any other message ends the wait, nothing typed; the message comes back to run", o.ended == "message" and o.message == "what's the weather" and c.typed == [])
ONE = [F.Step("I'll be there by 5.", "message", main=True)]
c = Clicks([(0, TO), (0.05, BODY)], replies=[(0.15, "Done.")])
o = wait(c, ONE)
check("one piece: nothing typed on the click, then 'done' types it into the box clicked last",
      o.ended == "all" and c.typed == [("Message Body", "I'll be there by 5.")] and c.matches == [])
c = Clicks([(0, BODY), (0.05, FL.ELSEWHERE)], replies=[(0.15, "done")])
o = wait(c, ONE, wait_s=0.4)
check("one piece: a box clicked, then an app that isn't a browser, then 'done' → nothing typed in the box left behind, and it says why",
      c.typed == [] and o.ended == "timeout" and any("only in a web browser" in s for s in c.status)
      and any("Click the box first" in s for s in c.status), (o.ended, c.typed, c.status))
c = Clicks([(0, FL.ELSEWHERE), (0.05, BODY)], replies=[(0.15, "done")])
o = wait(c, ONE)
check("...starting in another app, then clicking a box in a browser: 'done' types there", o.ended == "all" and [t[0] for t in c.typed] == ["Message Body"])
c = Clicks([(0, BODY), (0.05, None)], replies=[(0.1, "done")])
o = wait(c, ONE)
check("one piece: while the user types 'done' in Clicky (no box has focus) the clicked box is kept", c.typed == [("Message Body", "I'll be there by 5.")])
c = Clicks([], replies=[(0.05, "done")])
o = wait(c, ONE, wait_s=0.3)
check("one piece, 'done' before any box was clicked: asks to click first, keeps waiting", o.ended == "timeout" and any("Click the box first" in s for s in c.status))
c = Clicks([(0.02, BODY)])
o = wait(c, ONE, wait_s=0.2)
check("one piece, no 'done': times out, nothing typed", o.ended == "timeout" and c.typed == [])
check("the real wait is 30 s", FL.WAIT_S == 30.0)
check("'done' is read loosely, other words aren't", FL.is_done(" Done! ") and FL.is_done("done.") and not FL.is_done("done with it"))
class FailType(Clicks):
    async def type_into(self, target, box, text): return TypeResult(False, why_not="focus isn't in the box you clicked any more")
c = FailType([(0.02, SUBJ)])
o = wait(c, PIECES)
check("typing into the clicked box fails → the wait ends as failed, with why", o.ended == "failed" and "focus isn't in the box" in o.why)

# type_into_clicked: focus must still be in that very box
async def act(t): return True
typed = []
async def tt(target, text, cancel, where): typed.append((text, where)); return TypeResult(True, "pasted", text, len(text))
FL.focused_field = lambda pid: asyncio.sleep(0, BODY)
r = asyncio.run(FL.type_into_clicked(WIN, BODY, "hi", act, tt, asyncio.Event()))
check("clicked box still has focus: typed at the caret", r.typed and typed == [("hi", "caret")])
FL.focused_field = lambda pid: asyncio.sleep(0, TO); typed.clear()
r = asyncio.run(FL.type_into_clicked(WIN, BODY, "hi", act, tt, asyncio.Event()))
check("focus moved to another box: nothing typed", not r.typed and typed == [] and "isn't in the box you clicked" in r.why_not)

# ============ 5. the user's name
check("order: MY_NAME first", N.pick_name("Shahmeer Khan", "Screen Name", "Saved") == ("Shahmeer Khan", "setting"))
check("...then the screen", N.pick_name("", "Screen Name", "Saved") == ("Screen Name", "screen"))
check("...then the saved name", N.pick_name(" ", None, "Saved") == ("Saved", "saved"))
check("...else ask", N.pick_name("", None, None) == (None, ""))
check("name filled in", N.fill_name("Thanks,\n{MY_NAME}", "Sam") == "Thanks,\nSam")
check("no name: the slot and its now-empty line go, the closing stays", N.fill_name("Hey,\n\nBy 5.\n\nBest regards,\n{MY_NAME}", None) == "Hey,\n\nBy 5.\n\nBest regards,")
check("no name, slot inside a line: only the slot goes", N.fill_name("Cheers {MY_NAME}!", None) == "Cheers !")
check("needs a name only when a slot is there", N.needs_name(["a", "b {MY_NAME}"]) and not N.needs_name(["a"]))

class Limits:
    def __init__(self, limited=()): self.limited = set(limited)
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)
class Models:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, **by): self.by, self.calls = by, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append(dict(model=model, prompt=request.user_prompt, history=list(request.history)))
        b = self.by.get(model, "")
        if isinstance(b, tuple): await asyncio.sleep(b[1]); return b[2] if len(b) > 2 else ""
        if isinstance(b, BaseException): raise b
        return b
def read(reply, models, limits=None, ft=0.2, st=0.3):
    return asyncio.run(N.read_name_reply(__import__("gate_fakes").words(reply), ["turn"], models, "fast", "strong", limits or Limits(), ft, st))
m = Models(fast='{"kind": "name", "name": "Shahmeer Khan"}')
r = read("sign it as Shahmeer Khan", m)
check("a name in the reply, read by meaning (fast model, with the recent chat)", r == N.NameReply("name", "Shahmeer Khan") and m.calls[0]["history"] == ["turn"])
check("'no name' → no_name", read("leave it out", Models(fast='{"kind": "no_name"}')).kind == "no_name")
check("a new question → question", read("what's the weather", Models(fast='{"kind": "question"}')).kind == "question")
m = Models(fast=RuntimeError("busy"), strong='{"kind": "name", "name": "Sam"}')
check("fast fails → the strong model reads it", read("Sam", m).name == "Sam" and [c["model"] for c in m.calls] == ["fast", "strong"])
m = Models(fast="nonsense", strong='{"kind": "name", "name": "Sam"}')
check("fast unreadable → strong", read("Sam", m).name == "Sam")
m = Models(fast='{"kind": "name", "name": "' + "x" * 80 + '"}', strong='{"kind": "no_name"}')
check("an over-long 'name' counts as unreadable", read("x", m).kind == "no_name")
t0 = time.monotonic(); r = read("Sam", Models(fast=("s", 2), strong=("s", 2))); dt = time.monotonic() - t0
check("both too slow → unknown, after both timeouts", r.kind == "unknown" and 0.45 < dt < 0.7, f"{dt:.2f}s")
check("real timeouts are 4 s and 6 s", N.FAST_TIMEOUT_S == 4.0 and N.STRONG_TIMEOUT_S == 6.0)
m = Models(fast='{"kind": "name", "name": "A"}', strong='{"kind": "name", "name": "B"}')
check("a daily-limited fast model is skipped", read("x", m, Limits({"fast"})).name == "B")
check("no Gemini → unknown", asyncio.run(N.read_name_reply("Sam", [], None, "f", "s", Limits())).kind == "unknown")

# saved name and the setting
s = SS.load_state(); s.my_name = "Shahmeer Khan"; SS.save_state(s)
check("the name is saved in state.json as my_name", json.load(open(os.path.join(TMPROOT, "clicky", "state.json")))["my_name"] == "Shahmeer Khan")
check("...and read back", SS.load_state().my_name == "Shahmeer Khan")
json.dump({"my_name": "  "}, open(os.path.join(TMPROOT, "clicky", "state.json"), "w"))
check("a blank saved name counts as none", SS.load_state().my_name is None)
check("MY_NAME setting: empty by default", Settings(_env_file=None).my_name == "")
os.environ["MY_NAME"] = "Env Name"
check("MY_NAME setting is read", Settings(_env_file=None).my_name == "Env Name")
del os.environ["MY_NAME"]

shutil.rmtree(TMPROOT, ignore_errors=True)
# ============ follow-ups: rewriting Clicky's own text (and nothing else)
from clicky.writing import typer as TY
SIGNED = "Hey Sam,\n\nI'll be there by 5.\n\nThanks,\nShahmeer"
check("find_span: found once, whitespace aside (a browser drops line breaks)",
      TY.find_span("Hey Sam,I'll be there by 5.Thanks,Shahmeer\n\n-- \nsig", SIGNED) == (0, 42))
txt = "> quoted\n\n" + SIGNED + "\n\n-- \nsig"
a, b = TY.find_span(txt, SIGNED)
check("find_span: the span is exactly Clicky's text inside the box", txt[a:b] == SIGNED)
check("find_span: not there, or there twice → None", TY.find_span("Hey Sam, by 6", SIGNED) is None
      and TY.find_span(SIGNED + " " + SIGNED, SIGNED) is None and TY.find_span("x", "  ") is None)
BODY_NOW = field("0:3", "Message Body", multi=True, y=290, h=400, text=SIGNED + "\n\n--\nSam Signature")
MINE = [F.Earlier(SIGNED, "message", "Message Body", BODY), F.Earlier("sam@x.com", "recipient address", "To recipients", TO)]
check("rewrite of Clicky's own untouched text: allowed with no quote", FL.vet([step(BODY_NOW, "Hey Sam,\n\nBy 5.", do="rewrite")], "make it shorter", "x", [], MINE) is None)
why = FL.vet([step(field("0:3", "Message Body", multi=True, y=290, h=400, text="Hey Sam, by 6 actually"), "x", do="rewrite")], "shorter", "x", [], MINE)
check("rewrite when Clicky's text was edited → can't tell, nothing typed", why == "Zov can't tell which part of Message Body is the text it typed last time", why)
why = FL.vet([step(SUBJ, "x", do="rewrite")], "shorter", "x", [], MINE)
check("rewrite of a box Clicky never typed into → can't tell", why and "part of Subject" in why, why)
check("rewrite with nothing from before → can't tell", FL.vet([step(BODY_NOW, "x", do="rewrite")], "shorter", "x", []) is not None)
unread = F.Field("0:3", "text", "Message Body", "", True, False, 100, 290, 600, 400, False, None, 0)
check("rewrite of a box that can't be read → can't tell", FL.vet([step(unread, "x", do="rewrite")], "shorter", "x", [], MINE) is not None)
check("rewrite with no box (unsure) → can't tell", FL.vet([F.Step("x", "message", "rewrite", None, True)], "shorter", "x", [], MINE) is not None)
check("replacing other text still needs the user's words, even in a follow-up",
      "doesn't clearly ask" in FL.vet([step(field("0:2", "Subject", text="Re: x"), "y", do="replace")], "shorter", "x", [], MINE))

rw = []
async def rewrite(target, old, new, cancel): rw.append((old, new)); return TypeResult(True, "replaced the text it typed last time", new, len(new))
tt = []
async def type_text(target, text, cancel, where): tt.append((text, where)); return TypeResult(True, "pasted", text, len(text))
async def act(t): return True
async def mv(target, place): return True, "", place.field
out = asyncio.run(FL.run_steps(WIN, [step(SUBJ, "Running late"), step(BODY_NOW, "Hey Sam,\n\nBy 5.", do="rewrite", main=True)],
                               type_text, asyncio.Event(), act, mv, MINE, rewrite))
check("run_steps: a rewrite swaps Clicky's old text for the new (the typer finds it); other steps typed as usual",
      out.complete and rw == [(SIGNED, "Hey Sam,\n\nBy 5.")] and tt == [("Running late", "caret")], (rw, tt))
line = FL.outcome_line(out, TO, False)
check("outcome line says only Clicky's earlier text was replaced",
      line == "Typed into Subject and Message Body. In Message Body, only Zov's earlier text was replaced; the rest was left alone.", line)
rw.clear()
out = asyncio.run(FL.run_steps(WIN, [step(SUBJ, "x", do="rewrite")], type_text, asyncio.Event(), act, mv, MINE, rewrite))
check("run_steps: a rewrite for a box with no earlier text → stopped, nothing typed", not out.typed and "can't tell" in out.why and rw == [])
mem = FL.remember_typed(MINE, out.typed + [FL.Typed(step(BODY_NOW, "New", do="rewrite"), "Message Body", BODY_NOW, TypeResult(True, "x", "New", 3)),
                                           FL.Typed(step(SUBJ, "Sub"), "Subject", SUBJ, TypeResult(True, "x", "Sub", 3))])
check("remember_typed: the rewritten box holds the new text, untouched boxes stay, new boxes join",
      [(e.label, e.text) for e in mem] == [("To recipients", "sam@x.com"), ("Message Body", "New"), ("Subject", "Sub")], mem)
mem = FL.remember_typed(MINE, [FL.Typed(step(BODY_NOW, "New"), "Message Body", BODY_NOW, TypeResult(True, "keys", "Ne", 2, "focus moved away"))])
check("remember_typed: a box typed only partly is forgotten (its text isn't as typed any more)",
      [e.label for e in mem] == ["To recipients"], mem)

# the typer's rewrite_part, with fake accessibility and xdotool (nothing real)
class FakeBox:
    def __init__(self, text, editable): self.text, self.editable, self.sel, self.calls, self.select_ok = text, editable, None, [], True
box = FakeBox("", True)
async def fake_atspi(cmd, pid, *args, text=""):
    box.calls.append((cmd,) + args)
    if cmd == "read": return {"ok": True, "text": box.text, "editable": box.editable}
    if cmd == "replace":
        o, n = int(args[0]), int(args[1]); box.text = box.text[:o] + text + box.text[o + n:]; return {"ok": True}
    if cmd == "select":
        if not box.select_ok: return {"ok": False, "why": "selection refused"}
        box.sel = (int(args[0]), int(args[1])); return {"ok": True, "text": box.text[box.sel[0]:box.sel[1]]}
    return {"ok": False, "why": "no"}
keys = []
async def fake_run(*cmd, stdin=None, timeout=5.0):
    keys.append(cmd[-1])
    if cmd[-1] == "BackSpace" and box.sel: a, b = box.sel; box.text = box.text[:a] + box.text[b:]; box.sel = None
    return 0, ""
TY.atspi, TY._run = fake_atspi, fake_run
async def no_sleep(s): pass
real_sleep = asyncio.sleep
TY._is_active = lambda t: True  # the pretend browser window stays the active one
typer = TY.DraftTyper()
async def fake_type_draft(target, draft, cancel, where="caret"):
    keys.append(("typed", draft)); box.text = box.text[:cut] + draft + box.text[cut:]; return TypeResult(True, "typed key by key", draft, len(draft))
typer.type_draft = fake_type_draft
NEW = "Hey Sam,\n\nBy 5."
box.text = "> quoted\n\n" + SIGNED + "\n\n-- \nsig"
r = asyncio.run(typer.rewrite_part(WIN, SIGNED, NEW, asyncio.Event()))
check("rewrite_part, native app: only Clicky's part replaced in place; quoted text and signature kept",
      r.typed and not r.why_not and box.text == "> quoted\n\n" + NEW + "\n\n-- \nsig" and ("replace", "10", str(len(SIGNED))) in box.calls, (r, box.text))
box = FakeBox("> quoted\n\nHey Sam,I'll be there by 5.Thanks,Shahmeer\n\n-- \nsig", False)
cut = 10; keys.clear()
r = asyncio.run(typer.rewrite_part(WIN, SIGNED, NEW, asyncio.Event()))
check("rewrite_part, browser (read-only): select Clicky's part, check the selection, BackSpace, type the new text",
      r.typed and not r.why_not and keys == ["BackSpace", ("typed", NEW)] and box.text == "> quoted\n\n" + NEW + "\n\n-- \nsig", (r, keys, box.text))
box = FakeBox("Hey Sam, by 6 actually\n\n-- \nsig", True); keys.clear()
r = asyncio.run(typer.rewrite_part(WIN, SIGNED, NEW, asyncio.Event()))
check("rewrite_part: Clicky's text not found → nothing touched", not r.typed and "can't tell" in r.why_not and box.calls == [("read",)] and keys == [])
box = FakeBox(SIGNED, False); box.select_ok = False; keys.clear()
r = asyncio.run(typer.rewrite_part(WIN, SIGNED, NEW, asyncio.Event()))
check("rewrite_part: selection refused → nothing deleted", not r.typed and "couldn't select" in r.why_not and keys == [] and box.text == SIGNED)
box = FakeBox("ab " + SIGNED, False); keys.clear()
async def bad_run(*cmd, stdin=None, timeout=5.0):
    keys.append(cmd[-1])
    if cmd[-1] == "BackSpace": box.text = ""  # more than the selection went
    return 0, ""
TY._run = bad_run
r = asyncio.run(typer.rewrite_part(WIN, SIGNED, NEW, asyncio.Event()))
check("rewrite_part: the box changed more than expected → undone (ctrl+z), nothing typed",
      not r.typed and "undone" in r.why_not and keys == ["BackSpace", "ctrl+z"], (r, keys))
TY._run = fake_run
term = WritingTarget(5, 4243, "Xfce4-terminal", "bash", 0, 0, 800, 600)
check("rewrite_part: never outside a browser", not asyncio.run(typer.rewrite_part(term, SIGNED, NEW, asyncio.Event())).typed)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
