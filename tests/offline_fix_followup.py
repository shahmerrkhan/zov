"""Phase A, commit c: a foreground request is a follow-up only when the text Clicky typed last
time is still in a box of the window (the background's rule), decided at the first check.

Fakes only (fake Gemini, fake boxes, fake typer, fake windows); nothing on the desktop is touched."""
import json, sys
sys.argv = [sys.argv[0], sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else __import__("tempfile").mkdtemp(prefix="clicky-tests-state.")]
from harness_bg import ns, sm, st, F, LOG, check, finish, NOTES, field, MARK

SECRET = "SECRET-DRAFT-XYZ"
def leaks(): return [x for x in LOG if SECRET in x or MARK in x]
def arun(coro): return ns["loop"].run_until_complete(coro)
write, Gem, FAST, SEARCH = ns["write"], ns["Gem"], ns["FAST"], ns["SEARCH_FULL"]
ED = ns["EMPTY_FOCUSED"]  # the editor box as it was when Clicky typed into it
OLD = f"what Clicky typed before {SECRET}"
def editor(text): return field("0:1", "editor", multi=True, focused=True, y=60, text=text)
SAME_TAB = [SEARCH, editor(f"Hi.\n{OLD}\nBye.")]
OTHER_TAB = [SEARCH, editor("")]                          # another tab: the same spot, an empty box
OTHER_TEXT = [SEARCH, editor("another page's own text")]  # another tab: the same spot, other text
EDITED = [SEARCH, editor(f"Hi.\nwhat Clicky typed, changed by the user {SECRET}\nBye.")]
def last_fill(): return (NOTES.window_id, [F.Earlier(OLD, "message", "editor", ED)])
def plan(do, text): return json.dumps(dict(status="go", why="", name_on_screen=None,
                                           steps=[{"box": 2, "do": do, "what": "message", "main": True, "text": text}]))
NEW, PLAIN = f"shorter {SECRET}", f"typed plain {SECRET}"
class FollowGem(Gem):
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Like a model that follows the prompt: it rewrites only when told what Clicky typed last time."""
    def __init__(self, always=None): super().__init__(); self.always = always
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        if "belongs to a web browser" in system_prompt: return '{"browser": false}'
        self.calls.append(dict(prompt=request.user_prompt, images=len(request.images), model=model))
        told = "what clicky typed last time" in request.user_prompt
        return self.always or (plan("rewrite", NEW) if told else plan("type", PLAIN))
def follow_lines(): return [x for x in LOG if "follow-up check:" in x]

# spies: what the safety step and the typing step are handed, and how often "typed last" is read
SEEN = dict(vet=[], steps=[], read=0)
real_vetted, real_run_steps, real_earlier_in = st.CompanionStateMachine._vetted, st.run_steps, sm._earlier_in
def spy_vetted(result, request, draft, earlier):
    SEEN["vet"].append(list(earlier)); return real_vetted(result, request, draft, earlier)
st.CompanionStateMachine._vetted = staticmethod(spy_vetted)
def spy_run_steps(target, steps, type_text, cancel, activate, move, earlier=(), *rest, **kw):
    SEEN["steps"].append(list(earlier)); return real_run_steps(target, steps, type_text, cancel, activate, move, earlier, *rest, **kw)
st.run_steps = spy_run_steps
def spy_earlier_in(target):
    SEEN["read"] += 1; return real_earlier_in(target)
sm._earlier_in = spy_earlier_in
def go(boxes, gem=None, fill=True):
    LOG.clear(); SEEN.update(vet=[], steps=[], read=0)
    gem = gem or FollowGem()
    calls = write(gem, boxes=boxes, last_fill=last_fill() if fill else None)
    return calls, gem

# ============ the same tab: a follow-up, the rewrite works as before
calls, gem = go(SAME_TAB)
check("same tab: the log says 1 earlier piece, 1 still in a box -> follow-up",
      follow_lines() == ["where-to-type: follow-up check: 1 earlier piece(s), 1 still in a box -> follow-up"], follow_lines())
check("same tab: Gemini is told what Clicky typed last time, and the rewrite is typed", calls == [NEW]
      and "what clicky typed last time" in gem.calls[0]["prompt"], calls)
check("same tab: the safety step and the typing step both get that earlier piece",
      [[e.text for e in v] for v in SEEN["vet"]] == [[OLD]] and [[e.text for e in v] for v in SEEN["steps"]] == [[OLD]], SEEN)
check("same tab: what Clicky typed last is read once, before the first check, and never again", SEEN["read"] == 1, SEEN["read"])

# ============ typed in tab 1, asked from tab 2 (the same window): not a follow-up
calls, gem = go(OTHER_TAB)
check("other tab: the log says 1 earlier piece, 0 still in a box -> not a follow-up",
      follow_lines() == ["where-to-type: follow-up check: 1 earlier piece(s), 0 still in a box -> not a follow-up"], follow_lines())
check("other tab: Gemini isn't told about the other tab's text", all("what clicky typed last time" not in c["prompt"] for c in gem.calls)
      and all(OLD not in c["prompt"] for c in gem.calls))
check("other tab: the draft is typed as a plain new text", calls == [PLAIN], calls)
check("other tab: no own_text_not_found any more", not any("own_text_not_found" in x for x in LOG), [x for x in LOG if "own_text" in x])
check("other tab: the safety step and the typing step get the filtered (empty) list", SEEN["vet"] == [[]] and SEEN["steps"] == [[]], SEEN)
check("other tab: not a follow-up, so the boxes alone are the easy case again", F.easy_case(ns["NOTES"], OTHER_TAB, SEEN["vet"][0]) == "")
check("other tab: what was typed now is what Clicky remembers for the next follow-up",
      sm._last_fill is not None and [e.text for e in sm._last_fill[1]] == [PLAIN], sm._last_fill and [e.text for e in sm._last_fill[1]])
check("other tab: the unfiltered list is read once only", SEEN["read"] == 1, SEEN["read"])

# ============ a model that answers "rewrite" anyway: the rules get the filtered list, so nothing is overwritten
calls, gem = go(OTHER_TEXT, FollowGem(always=plan("rewrite", NEW)))
check("other tab, a rewrite answer anyway: the safety step is handed no earlier piece and refuses; nothing is typed",
      calls == [] and SEEN["vet"] == [[]] and SEEN["steps"] == [] and any("refused by rule own_text_not_found" in x for x in LOG), (calls, SEEN))
check("...and the other tab's text is left alone: the draft goes to the bubble and the clipboard", any(NEW in c for c in ns["clip"]), ns["clip"])

# ============ the user changed Clicky's text: not a follow-up (as in the background)
calls, gem = go(EDITED, FollowGem(always=plan("add_end", PLAIN)))
check("edited text: Clicky's text isn't in the box as typed -> not a follow-up",
      follow_lines() == ["where-to-type: follow-up check: 1 earlier piece(s), 0 still in a box -> not a follow-up"], follow_lines())
check("edited text: Gemini isn't told, and the plan is carried out with no earlier piece",
      all("what clicky typed last time" not in c["prompt"] for c in gem.calls) and SEEN["vet"] == [[]] and SEEN["steps"] == [[]] and len(calls) == 1, (calls, SEEN))

# ============ nothing typed before: no line, nothing changes
calls, gem = go(OTHER_TAB, fill=False)
check("nothing typed before: no follow-up line, typed as always", follow_lines() == [] and calls == [PLAIN], (follow_lines(), calls))

# ============ the helper and the check itself
E1 = F.Earlier(OLD, "message", "editor", ED)
SUBJ = field("0:3", "subject", y=500)
E2 = F.Earlier(f"old subject {SECRET}", "subject", "subject", SUBJ)
check("helper: the piece still in its box is found", F.still_typed(SAME_TAB, [E1]) == [E1])
check("helper: not found in another tab's box, in an edited box, or with no boxes",
      F.still_typed(OTHER_TAB, [E1]) == [] and F.still_typed(EDITED, [E1]) == [] and F.still_typed([], [E1]) == [])
check("helper: the same text in a box at another spot isn't Clicky's box",
      F.still_typed([field("0:9", "other", multi=True, y=600, text=OLD)], [E1]) == [])
check("helper: a piece with no box recorded, or a box that can't be read, never counts",
      F.still_typed(SAME_TAB, [F.Earlier(OLD, "message", "editor", None)]) == [] and F.still_typed([editor(None)], [E1]) == [])
check("helper: only the pieces still there are returned", F.still_typed(SAME_TAB + [SUBJ], [E1, E2]) == [E1])
Limits, screens = ns["Limits"], ns["screens"]
async def capture(): return screens()
def fields_of(boxes):
    async def f(pid): return None if boxes is None else list(boxes)
    return f
def run_check(boxes, earlier, decide):
    gem = FollowGem()
    r = arun(F.check_plan(f"draft {SECRET}", __import__("gate_fakes").words(f"request {SECRET}"), NOTES, gem, "fast", "strong", Limits(), capture, fields_of(boxes),
                          0.3, 0.2, earlier=earlier, retry_timeout_s=0.1, second_request_s=0.2, decide_follow_up=decide))
    return r, gem
r, gem = run_check(SAME_TAB + [SUBJ], [E1, E2], True)
check("check: all or nothing: one piece still there keeps every earlier piece", r.earlier == [E1, E2] and "what clicky typed last time" in gem.calls[0]["prompt"], r.earlier)
r, gem = run_check(OTHER_TAB + [SUBJ], [E1, E2], True)
check("check: none still there: no earlier piece counts, and the result says so", r.earlier == [] and "what clicky typed last time" not in gem.calls[0]["prompt"], r.earlier)
r, gem = run_check(OTHER_TAB, [E1], False)
check("check: when it isn't asked to decide (the background, a later step) the list is used as handed in",
      r.earlier is None and "what clicky typed last time" in gem.calls[0]["prompt"], r.earlier)
r, gem = run_check(None, [E1], True)
check("check: the boxes can't be listed: nothing is decided and nothing is typed", r.status == F.FAILED and r.earlier is None and gem.calls == [])
check("no draft text and no user text in any log line", leaks() == [], leaks()[:3])
finish()
