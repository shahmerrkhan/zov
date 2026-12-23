"""Phase A, commit a: the four new log lines, the Gemini reason code (D1) and the fix 9 details.

Every line holds lengths, counts and codes only. The fake draft carries the marker
"SECRET-DRAFT-XYZ" and no captured log line may contain it.
Fakes only (fake Gemini, fake boxes, fake typer, fake windows); nothing on the desktop is touched."""
import asyncio, json, re, sys
sys.argv = [sys.argv[0], sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else __import__("tempfile").mkdtemp(prefix="clicky-tests-state.")]
from harness_bg import *  # noqa: F401,F403 - the state machine with fakes (sm, ns, check, LOG, setup, ask, ...)
from harness_bg import ns, sm, F, LOG, check, setup, ask, spin, until, finish, NOTES, EASY, field, T, NS, MARK
from clicky.acting import options as O
from clicky.writing import fill as FL
from clicky.writing import typer as TYP

SECRET = "SECRET-DRAFT-XYZ"
Gem, Limits, api_error, screens = ns["Gem"], ns["Limits"], ns["api_error"], ns["screens"]
CHROME = ns["CHROME"]
def arun(coro): return ns["loop"].run_until_complete(coro)
def leaks(): return [x for x in LOG if SECRET in x or MARK in x]
async def capture(): return screens()
def fields_of(boxes):
    async def f(pid): return list(boxes)
    return f
def go(text=f"typed {SECRET}", box=1, **more):
    return json.dumps(dict(status="go", why="", name_on_screen=None,
                           steps=[{"box": box, "do": "type", "what": "message", "main": True, "text": text}], **more))
BOX = field("0:1", "editor", multi=True, focused=True, y=60)
DRAFT, REQ = f"Lunch moved {SECRET}.", f"note that lunch moved {SECRET}"
def run(gem, target=CHROME, boxes=(BOX,), limits=None, acting=None, with_buttons=False, ft=0.3, stt=0.2, rt=0.15, second=0.15):
    LOG.clear()
    return arun(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), target, gem, "fast", "strong", limits or Limits(), capture,
                                    fields_of(boxes), ft, stt, retry_timeout_s=rt, second_request_s=second,
                                    text_only_timeout_s=0.2, acting=acting, with_buttons=with_buttons))
REQ_LINE = re.compile(r"^where-to-type: request (\d+) \(([^()]+), thinking (\w+)\) sent at (\d+\.\d) s: "
                      r"(won|lost \(cancelled\)|timed out|busy|rate-limited|error|unreadable|not used) "
                      r"after (\d+\.\d) s, (\d+) characters, reason (\w+)$")
def request_lines(): return [x for x in LOG if x.startswith("where-to-type: request ") and " sent at " in x]
def requests(): return [REQ_LINE.match(x).groups() for x in request_lines() if REQ_LINE.match(x)]

# ============ line 1: one line per check request, when it ends
reply = go()
r = run(Gem(fast=[reply]))
got = requests()
check("request line: one request that wins is logged with role, thinking level, times, length and reason",
      len(got) == 1 and got[0][0] == "1" and got[0][1] == "fast" and got[0][2] == "low" and got[0][4] == "won"
      and got[0][6] == str(len(reply)) and got[0][7] == "none", request_lines())
check("request line: every request line has exactly the planned shape", len(request_lines()) == len(got), request_lines())
check("request line: no draft text in the log", leaks() == [], leaks())

r = run(Gem(fast=[(5.0, go()), go()]))  # request 1 never answers in time, request 2 (sent at 0.15 s) wins
got = requests()
check("request line: the loser of the race is logged too (today it never was)",
      sorted((g[0], g[4]) for g in got) == [("1", "lost (cancelled)"), ("2", "won")], request_lines())
check("request line: the second request says when it was sent", [g[3] for g in got if g[0] == "2"] in (["0.1"], ["0.2"]), request_lines())

r = run(Gem(fast=[(5.0, go()), (5.0, go()), api_error(503)], strong=["this is not json"]))
got = requests()
check("request line: both fast requests timed out, strong unreadable, the fast retry busy",
      [(g[0], g[1], g[4]) for g in sorted(got)] == [("1", "fast", "timed out"), ("2", "fast", "timed out"),
                                                    ("3", "strong", "unreadable"), ("4", "fast retry", "busy")], request_lines())
check("request line: an unreadable reply is logged by its length only", [g[6] for g in got if g[4] == "unreadable"] == ["16"], request_lines())
check("request line: with no plan the user is still asked to click (unchanged)", r.status == F.UNSURE and r.no_plan)

r = run(Gem(fast=[api_error(429), api_error(400)], strong=[go()]), second=0.25)
got = requests()
check("request line: rate-limited, then error, then strong wins",
      [(g[0], g[4]) for g in sorted(got)] == [("1", "rate-limited"), ("2", "error"), ("3", "won")], request_lines())

r = run(Gem(fast=[(5.0, go()), (5.0, go())], strong=[(5.0, go())]), ft=0.2, stt=0.2, rt=0.1, second=5.0)
got = requests()
check("request line: a single request that is too slow is logged as timed out",
      [(g[1], g[4]) for g in sorted(got)] == [("fast", "timed out"), ("strong", "timed out"), ("fast retry", "timed out")], request_lines())

# the text-only request (the easy case) is request 1 of its check
r = run(Gem(fast=[json.dumps({"status": "need_screen"}), go(box=2)]), target=NOTES, boxes=EASY)
got = requests()
check("request line: a text-only request that needs the screen is logged as not used, the next one wins",
      [(g[0], g[1], g[4]) for g in sorted(got)] == [("1", "fast, text only", "not used"), ("2", "fast", "won")], request_lines())
r = run(Gem(fast=[go(box=2)]), target=NOTES, boxes=EASY)
check("request line: a text-only request that is used is logged as won",
      [(g[1], g[4]) for g in requests()] == [("fast, text only", "won")] and r.text_only, request_lines())
check("request line: no draft text in any of these logs", leaks() == [], leaks())

async def cancelled_check():
    LOG.clear()
    task = asyncio.ensure_future(F.check_plan(DRAFT, __import__("gate_fakes").words(REQ), CHROME, Gem(fast=[(5.0, go())]), "fast", "strong", Limits(), capture,
                                              fields_of([BOX]), 1.0, 1.0, retry_timeout_s=1.0, second_request_s=5.0))
    await asyncio.sleep(0.1); task.cancel()
    await asyncio.gather(task, return_exceptions=True)
arun(cancelled_check())
check("request line: a check stopped from outside (Esc) logs its request as cancelled",
      [(g[0], g[4]) for g in requests()] == [("1", "lost (cancelled)")], request_lines())

# ============ D1: the reason code
check("reason: the prompt asks for it with unsure and stop, from the fixed list",
      all(f'"{code}"' in F.PLAN_SYSTEM_PROMPT for code in F.REASONS) and '"reason"' in F.PLAN_SYSTEM_PROMPT)
check("reason: the fixed list is the approved one", F.REASONS == ("no_box", "box_hidden", "wrong_place", "needs_open",
      "page_blocked", "box_has_text", "draft_mismatch", "unsure_which", "other"), F.REASONS)
def unsure(**more): return json.dumps(dict(status="unsure", why="two boxes", steps=[{"do": "type", "what": "m", "text": f"x {SECRET}"}], **more))
def stop(**more): return json.dumps(dict(status="stop", why="can't", steps=[], **more))
plain = F.read_reply(unsure(), [BOX], [])
for code in F.REASONS:
    got_r = F.read_reply(unsure(reason=code), [BOX], [])
    if got_r is None or got_r.reason != code or got_r.status != plain.status or got_r.steps != plain.steps:
        check(f"reason: valid code {code} is kept and nothing else changes", False, got_r and got_r.reason); break
else:
    check("reason: every valid code is kept, and status and steps are unchanged", True)
for bad in (f"because {SECRET}", "NO_BOX", "", None, 7, ["no_box"], {"a": 1}):
    got_r = F.read_reply(unsure(reason=bad), [BOX], [])
    if got_r is None or got_r.reason != "none" or got_r.status != plain.status or got_r.steps != plain.steps or got_r.why != plain.why:
        check(f"reason: an invalid one ({bad!r}) becomes 'none' and the reply stays readable", False); break
else:
    check("reason: anything not on the list becomes 'none'; the reply stays readable, status and steps unchanged", True)
check("reason: a reply without one reads as 'none'", plain.reason == "none" and F.read_reply(go(), [BOX], []).reason == "none")
check("reason: kept on a stop answer too", F.read_reply(stop(reason="box_has_text"), [BOX], []).reason == "box_has_text")
r = run(Gem(fast=[unsure(reason="unsure_which")]))
check("reason: the request line carries the code", [g[7] for g in requests()] == ["unsure_which"] and r.status == F.UNSURE, request_lines())
r = run(Gem(fast=[unsure(reason=f"because {SECRET}")]))
check("reason: an invalid reason is logged as none, never as its text",
      [g[7] for g in requests()] == ["none"] and leaks() == [] and r.status == F.UNSURE, request_lines())

# ============ line 2 + fix 9a: the buttons
def acting(n):
    async def buttons_of(pid): return [O.Button(f"0:{i}", "push button", f"Button {SECRET} {i}", "", "", 10, 10 * i, 50, 20) for i in range(n)]
    return O.ActingContext([], buttons_of)
NO_FOCUS_FULL = [field("0:1", "search", y=20, text="find me")]  # no focus, nothing empty: buttons are needed
def button_lines(): return [x for x in LOG if "where-to-type: buttons" in x]
run(Gem(fast=[go()]), boxes=NO_FOCUS_FULL, acting=acting(5))
check("buttons: listed, with the reason, the count and 'cap 60 reached: no'",
      button_lines() == ["where-to-type: buttons listed (no box to write in): 5 buttons listed, cap 60 reached: no"], button_lines())
run(Gem(fast=[go()]), boxes=NO_FOCUS_FULL, acting=acting(60))
check("buttons: 60 buttons -> 'cap 60 reached: yes'",
      button_lines() == ["where-to-type: buttons listed (no box to write in): 60 buttons listed, cap 60 reached: yes"], button_lines())
run(Gem(fast=[go()]), boxes=NO_FOCUS_FULL, acting=acting(75))
check("buttons: more than 60 from the list are cut to 60 and the cap is reported",
      button_lines() == ["where-to-type: buttons listed (no box to write in): 60 buttons listed, cap 60 reached: yes"], button_lines())
run(Gem(fast=[go()]), boxes=[BOX], acting=acting(5), with_buttons=True)
check("buttons: the re-ask says 'asked again with the buttons'",
      button_lines() == ["where-to-type: buttons listed (asked again with the buttons): 5 buttons listed, cap 60 reached: no"], button_lines())
run(Gem(fast=[go()]), boxes=[BOX], acting=acting(5))
check("buttons: not listed when a box has focus", button_lines() == ["where-to-type: buttons not listed (a box has focus)"], button_lines())
run(Gem(fast=[go()]), boxes=[field("0:1", "editor", multi=True, y=60)], acting=acting(5))
check("buttons: not listed when an empty multi-line box exists",
      button_lines() == ["where-to-type: buttons not listed (an empty multi-line box exists)"], button_lines())
run(Gem(fast=[go()]), boxes=NO_FOCUS_FULL, acting=None)
check("buttons: not listed with acting off", button_lines() == ["where-to-type: buttons not listed (acting off)"], button_lines())
check("buttons: no button name and no draft text in the log", leaks() == [], leaks())

# ============ line 3 + fix 9c: the typed box
WIN = NOTES
async def type_text(target, text, cancel, where="caret"): return TYP.TypeResult(True, TYP.Method.INSERT, text, len(text))
async def activate(target): return True
async def move(target, place): return True, "", place.field
SUBJECT = field("0:2", "Subject", y=20)
BODY = field("0:1", "Message Body", multi=True, y=60)
TAB = field("0:3", f"Private tab {SECRET}", y=700)
def steps_for(*boxes): return [F.Step(f"text {SECRET} {i}", "message", F.TYPE, F.Place(field=b), i == 0) for i, b in enumerate(boxes)]
def typed_lines(): return [x for x in LOG if x.startswith("fill: typed into a ")]
LOG.clear()
out = arun(FL.run_steps(WIN, steps_for(BODY, SUBJECT), type_text, asyncio.Event(), activate, move))
chars = len(f"text {SECRET} 0")
check("typed box: one line per box with its kind, safe name, characters and method",
      typed_lines() == [f'fill: typed into a text named "Message Body", {chars} characters, by inserted directly',
                        f'fill: typed into a entry named "Subject", {chars} characters, by inserted directly'], typed_lines())
check("typed box: a foreground try has no 'focused when asked' part (it isn't recorded there)",
      out.complete and not any("focused when asked" in x for x in typed_lines()))
LOG.clear()
arun(FL.run_steps(WIN, steps_for(TAB), type_text, asyncio.Event(), activate, move))
check("typed box: a name that isn't plain interface words is logged as its length only",
      typed_lines() == [f"fill: typed into a entry named ({len(TAB.name)} characters), {chars} characters, by inserted directly"], typed_lines())
for asked, word in ((BODY, "same"), (SUBJECT, "other"), (None, "none")):
    LOG.clear()
    arun(FL.run_steps(WIN, steps_for(BODY), type_text, asyncio.Event(), activate, move, asked_box=asked))
    check(f"typed box: a background try adds 'the box focused when asked: {word}'",
          typed_lines() == [f'fill: typed into a text named "Message Body", {chars} characters, by inserted directly; '
                            f'the box focused when asked: {word}'], typed_lines())
check("typed box: no draft text in the log", leaks() == [], leaks())

# through Clicky: a foreground request and a background task
write = ns["write"]
LOG.clear(); ns["RECORDS"].clear()
calls = write(Gem(**{ns["FAST"]: [ns["go"](f"typed {SECRET}")]}))
fg = [x for x in LOG if x.startswith("fill: typed into a ")]
check("through Clicky, foreground: the typed-box line appears, without the 'focused when asked' part",
      len(calls) == 1 and len(fg) == 1 and "focused when asked" not in fg[0] and fg[0].startswith('fill: typed into a text named "editor"'), fg)
setup()
ask(f"write a very long note about the launch {MARK}")
until(lambda: sm._typer.calls != []); spin(0.1)
bgl = [x for x in LOG if x.startswith("fill: typed into a ")]
check("through Clicky, background: the typed-box line says which box had focus when the user asked",
      len(bgl) == 1 and bgl[0].endswith("; the box focused when asked: none"), bgl)
check("through Clicky: no draft text and no user text in the log", leaks() == [], leaks()[:3])

# ============ line 4: the foreground follow-up check
ED = ns["EMPTY_FOCUSED"]
def last_fill(text): return (NOTES.window_id, [F.Earlier(text, "message", "editor", ED)])
def follow_lines(): return [x for x in LOG if "follow-up check:" in x]
OLD = f"what Clicky typed before {SECRET}"
HOLDS = [ns["SEARCH_FULL"], field("0:1", "editor", multi=True, focused=True, y=60, text=f"Hi.\n{OLD}\nBye.")]
REWRITE = json.dumps(dict(status="go", why="", name_on_screen=None,
                          steps=[{"box": 2, "do": "rewrite", "what": "message", "main": True, "text": f"shorter {SECRET}"}]))
LOG.clear()
calls = write(Gem(**{ns["FAST"]: [REWRITE]}), boxes=HOLDS, last_fill=last_fill(OLD))
check("follow-up line: the earlier text is still in its box -> 1 of 1, a follow-up, and the rewrite is typed",
      follow_lines() == ["where-to-type: follow-up check: 1 earlier piece(s), 1 still in a box -> follow-up"]
      and calls == [f"shorter {SECRET}"], (follow_lines(), calls))
OTHER_PAGE = [ns["SEARCH_FULL"], field("0:1", "editor", multi=True, focused=True, y=60, text="another page's text")]
LOG.clear()
calls = write(Gem(**{ns["FAST"]: [REWRITE]}), boxes=OTHER_PAGE, last_fill=last_fill(OLD))
check("follow-up line: the earlier text is in no box (another tab) -> 1 earlier piece, 0 still in a box",
      len(follow_lines()) == 1 and follow_lines()[0].startswith("where-to-type: follow-up check: 1 earlier piece(s), 0 still in a box -> "),
      follow_lines())
LOG.clear()
write(Gem(**{ns["FAST"]: [ns["go"](f"typed {SECRET}")]}))
check("follow-up line: not logged when Clicky typed nothing in that window before", follow_lines() == [], follow_lines())
check("follow-up line: no draft text in the log", leaks() == [], leaks()[:3])

# ============ fix 9b: today's box_taken refusal says whether a box had focus when the user asked
WINX = NS(window_id=7, app_name="notes")
def focus_notes(task):
    task.box, task.box_focus = None, "no"; no = task.focus_note()
    task.box_focus = "unknown"; unknown = task.focus_note()
    task.box = NS(id="b1", role="entry"); yes = task.focus_note()
    return no, unknown, yes
check("box focus note: no, unknown and yes (with the box's kind)",
      focus_notes(T.BgTask("r", WINX)) == ("no", "unknown", "yes (entry)"), focus_notes(T.BgTask("r", WINX)))

# ============ the 12 Nov case, recreated with fakes: two background tasks, the same window, no box
# had focus when the user asked, and the plans are for two DIFFERENT boxes.
real_atspi = F.atspi
async def atspi_no_focus(cmd, pid, *args, **k):
    if cmd == "focused": return {"ok": False, "why": F.NO_FOCUSED_BOX}
    return await real_atspi(cmd, pid, *args, **k)
TWO = [field("0:1", "editor", multi=True, y=60), field("0:2", "notes", multi=True, y=500)]
class TwoBoxGem(ns["Gem"]):
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """The plan for the apples task is box 1, for the pears task box 2."""
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        if "belongs to a web browser" in system_prompt: return '{"browser": false}'
        return ns["go"](f"BG typed {SECRET}", box=2 if "pears" in request.user_prompt else 1)
def nov12(boxes=TWO, gem=None, second="pears"):
    setup(boxes=boxes); F.atspi = atspi_no_focus; sm._gemini = gem or TwoBoxGem()
    try:
        ask(f"write a very long note about apples {MARK}"); spin(0.02)
        sm._tasks._tasks[0].reminded = True  # the reminder of the first task isn't part of this case
        ask(f"write a very long note about {second} {MARK}"); spin(0.02)
        a, b = sm._tasks._tasks[0], sm._tasks._tasks[1]
        until(lambda: a.state not in T.ACTIVE_STATES and b.state not in T.ACTIVE_STATES, 5.0); spin(0.2)
        return a, b
    finally:
        F.atspi = real_atspi
if __name__ == "__main__":
    a, b = nov12()
    taken = [x for x in LOG if "box_taken;" in x]
    check("12 Nov: both tasks noted 'no box had focus' when the user asked", (a.box, a.box_focus, b.box, b.box_focus) == (None, "no", None, "no"),
          (a.box_focus, b.box_focus))
    AFTER_B = hasattr(sm._tasks, "taken_by")  # commit b: the box actually typed into is what counts
    if not AFTER_B:
        check("12 Nov (commit a, the old rule): the second task is refused with box_taken though its plan was for another box",
              a.state == T.DONE and b.state == T.FAILED and b.end_code == "box_taken" and len(sm._typer.calls) == 1, (a.state, b.state, b.end_code))
        check("12 Nov (commit a): the refusal says no box had focus when asked, and names the task that typed first",
              taken == [f"background: task {b.id}: box_taken; the box focused when asked: no; same window as task {a.id}"], taken)
        check("12 Nov (commit a): the refused task ran 0 tries (the check came before the try)", b.attempts == 0, b.attempts)
    else:
        check("12 Nov (commit b): both tasks are typed, each into its own box", a.state == T.DONE and b.state == T.DONE
              and len(sm._typer.calls) == 2 and taken == [], (a.state, b.state, b.end_code, sm._typer.calls))
    check("12 Nov: no draft text and no user text in the log", leaks() == [], leaks()[:3])
    print("12 Nov log:", [x for x in LOG if "box_taken" in x or "not typed" in x or "delivery try" in x])
    finish()
