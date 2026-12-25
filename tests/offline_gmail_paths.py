"""An email with a signature: a "type" into a box that holds one becomes "add at the start", and
every outcome leaves a log line with a code (never text).
Fakes only: fake windows, fake box lists, a fake typer. Nothing on the desktop is touched."""
import asyncio, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from clicky.writing import fields as F, fill as FL, typer as TY
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
RECORDS = []
class Keep(logging.Handler):
    def emit(self, record): RECORDS.append(record.getMessage())
logging.getLogger().addHandler(Keep(level=logging.DEBUG)); logging.getLogger().setLevel(logging.DEBUG)
M = "zqxmarker"

def box(id, name, text="", multi=False, focused=False, role=None):
    return F.Field(id, role or ("text" if multi else "entry"), name, "", multi, focused, 10, 10, 300, 40,
                   text is not None, text, len(text or ""))
def step(b, text=f"Hey Sam,\n\nbody {M}", do=F.TYPE, main=True, quote=""):
    return F.Step(text, "message", do, F.Place(field=b), main, quote)
SIG = f"\n\n--\nMy Signature {M}"
REQ = f"write to sam about {M}"

# ---------- 1. type → add at the start
body_sig, body_empty = box("0:5", "Message Body", SIG, multi=True), box("0:5", "Message Body", "\n", multi=True)
subj_full, unread = box("0:4", "Subject", "Re: hello"), box("0:6", "Body", None, multi=True)
s = FL.softened(step(body_sig), body_sig)
check("a 'type' into a message box with a signature becomes 'add at the start'", s.do == F.ADD_START and s.text == step(body_sig).text)
check("the plan then passes the rules", FL.vet(FL.soften([step(body_sig)]), REQ, "d", [body_sig]) is None)
check("without it the same plan is refused (the rule still stands)", FL.vet([step(body_sig)], REQ, "d", [body_sig]) is not None)
check("an empty box (one invisible character) stays a plain 'type'", FL.softened(step(body_empty), body_empty).do == F.TYPE)
check("a one-line box with text is left alone (still refused)",
      FL.softened(step(subj_full), subj_full).do == F.TYPE and FL.vet(FL.soften([step(subj_full)]), REQ, "d", [subj_full]) is not None)
check("a box that can't be read is never softened", FL.softened(step(unread), unread).do == F.TYPE)
objs = F.Field("0:7", "text", "Body", "", True, False, 0, 0, 1, 1, True, " ", 1, placeholders=1, blocks_empty=False)
check("a box holding only an image or attachment is never softened", FL.softened(step(objs), objs).do == F.TYPE)
mine = [F.Earlier("old text", "message", "Message Body", body_sig)]
check("a box Clicky typed into last time is never softened (that is a rewrite)", FL.softened(step(body_sig), body_sig, mine).do == F.TYPE)
check("replace and rewrite steps are untouched",
      FL.softened(step(body_sig, do=F.REPLACE), body_sig).do == F.REPLACE and FL.softened(step(body_sig, do=F.REWRITE), body_sig).do == F.REWRITE)
check("the added text is kept apart from the signature, and nothing of it is removed",
      FL.with_gap(s, body_sig) == s.text and SIG.startswith("\n\n"))
RECORDS.clear(); FL.soften([step(body_sig)])
check("the change is logged as a count, no text", any("1 step(s) changed from type to add at the start" in r for r in RECORDS) and not any(M in r for r in RECORDS))

# ---------- 2. rule names for the log
def rule(steps, fields, request=REQ, earlier=()): 
    found = FL.vet_rule(steps, request, "draft", fields, list(earlier)); return found[0] if found else None
check("rule: box_not_empty", rule([step(subj_full)], [subj_full]) == "box_not_empty")
check("rule: box_unreadable", rule([step(unread)], [unread]) == "box_unreadable")
check("rule: box_has_objects", rule([step(objs)], [objs]) == "box_has_objects")
check("rule: replace_not_asked", rule([step(subj_full, do=F.REPLACE, quote="change it all")], [subj_full]) == "replace_not_asked")
check("rule: own_text_not_found", rule([step(body_sig, do=F.REWRITE)], [body_sig]) == "own_text_not_found")
check("rule: made_up_contact", rule([step(body_empty, text="mail bob@nowhere.example")], [body_empty]) == "made_up_contact")
check("rule: none for a good plan", rule([step(body_empty)], [body_empty]) is None)
check("vet and vet_rule agree", FL.vet([step(subj_full)], REQ, "d", [subj_full]) == FL.vet_rule([step(subj_full)], REQ, "d", [subj_full])[1])

# ---------- 3. typing: the box as it is now
TARGET = WritingTarget(55, 998, "Opera GX", "Compose Mail - Gmail", 0, 0, 1000, 800)
class Typer:
    def __init__(self): self.calls = []
    async def type_draft(self, target, text, cancel, where="caret"):
        self.calls.append((where, text)); return TY.TypeResult(True, TY.Method.PASTE, text, len(text))
async def yes(t): return True
def fill(steps, now, move_ok=True, cancel=False, earlier=()):
    ty = Typer(); ev = asyncio.Event()
    if cancel: ev.set()
    async def move(target, place): return (move_ok, "" if move_ok else "focus didn't stay in that box", now if move_ok else None)
    out = asyncio.run(FL.run_steps(TARGET, steps, ty.type_draft, ev, yes, move, list(earlier)))
    return out, ty
out, ty = fill([step(body_empty)], body_sig)  # the signature turned up after the check
check("a signature that turned up after the check: the text is added before it, not refused",
      out.complete and ty.calls == [("start", step(body_empty).text)], (out.why, ty.calls))
out, ty = fill([step(body_empty)], body_empty)
check("an empty box: typed at the caret as before", out.complete and ty.calls[0][0] == "caret" and out.code == "")
out, ty = fill([step(subj_full)], subj_full)
check("a one-line box that has text now: nothing typed, code box_not_empty", not out.typed and ty.calls == [] and out.code == "box_not_empty")
out, ty = fill([step(body_empty)], None, move_ok=False)
check("focus didn't land: nothing typed, code focus_failed", ty.calls == [] and out.code == "focus_failed" and out.rest)
out, ty = fill([step(body_empty)], box("0:9", "Password", "", role="password text"))
check("a password box: nothing typed, code password_box", ty.calls == [] and out.code == "password_box")
out, ty = fill([step(body_empty)], body_empty, cancel=True)
check("Esc: nothing typed, code esc", ty.calls == [] and out.stopped and out.code == "esc")
out, ty = fill([F.Step("x", "message")], body_empty)
check("no box chosen: code no_box", out.code == "no_box" and ty.calls == [])

check("no draft text in the log", not any(M in r for r in RECORDS))
check("a timeout is logged in round numbers", F.describe_error(TimeoutError(), 1.98748) == "timed out after 2 s"
      and F.describe_error(TimeoutError(), 3.0) == "timed out after 3 s")

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
