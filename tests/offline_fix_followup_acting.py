"""Phase A, commit c, with the acting switch on: what the first check decided about a follow-up
applies only in the window it was decided for. A window Clicky opens or switches to gets no
earlier pieces. Fakes only: the fake check, windows, link opener, button press, Esc grab and typer
of offline_acting_loop; no real browser, link or window is touched."""
import os, sys
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_acting_loop.py")).read()
exec(compile(src[:src.index("# ============ 1. Instagram")], "acting_harness", "exec"))

SECRET = "SECRET-DRAFT-XYZ"
OLD = F.Earlier(f"typed before {SECRET}", "message", "Message Body", BODY)
seen = []
async def check_with_earlier(draft, request, target, client, fast, strong, limits, capture, *a, **k):
    """The fake check, also noting the earlier pieces it was handed and whether it was asked to decide."""
    seen.append(dict(window=target.window_id, earlier=list(k.get("earlier") or []), decide=k.get("decide_follow_up")))
    r = await fake_check(draft, request, target, client, fast, strong, limits, capture, *a, **k)
    if k.get("decide_follow_up"):
        r.earlier = list(k.get("earlier") or [])  # the text is still in its box: a follow-up
    return r
st.check_plan = check_with_earlier
vets, typing = [], []
real_vetted, real_run_steps = st.CompanionStateMachine._vetted, st.run_steps
def spy_vetted(result, request, draft, earlier):
    vets.append(list(earlier)); return real_vetted(result, request, draft, earlier)
st.CompanionStateMachine._vetted = staticmethod(spy_vetted)
def spy_run_steps(target, steps, type_text, cancel, activate, move, earlier=(), *rest, **kw):
    typing.append((target.window_id, list(earlier))); return real_run_steps(target, steps, type_text, cancel, activate, move, earlier, *rest, **kw)
st.run_steps = spy_run_steps
def start(*answers, wins, fill_window):
    reset(*answers, wins=wins)
    seen.clear(); vets.clear(); typing.clear(); records.clear()
    sm._last_fill = (fill_window, [OLD])
    send()

# ---- the task opens another window: no earlier pieces there
start(open_answer(LINK_GMAIL), GO, wins=(INSTA,), fill_window=INSTA.window_id)
check("switch: the first check, in the window the user asked from, is handed the earlier piece and decides",
      len(seen) == 2 and seen[0] == dict(window=22, earlier=[OLD], decide=True), seen[:1])
check("switch: the check in the window Clicky opened gets no earlier pieces and decides nothing",
      len(seen) == 2 and seen[1] == dict(window=55, earlier=[], decide=False), seen[1:])
check("switch: the safety step and the typing step in the opened window get no earlier pieces",
      vets == [[]] and typing == [(55, [])] and typed_in() == [55], (vets, typing))

# ---- the task presses a button in the same window: the decision is kept there
start(press_answer(REPLY_BTN), GO, wins=(INBOX,), fill_window=INBOX.window_id)
check("same window: the second check keeps what the first one decided, without deciding again",
      len(seen) == 2 and seen[0]["decide"] is True and seen[1] == dict(window=44, earlier=[OLD], decide=False), seen)
check("same window: the safety step and the typing step get the kept earlier piece", vets == [[OLD]] and typing == [(44, [OLD])], (vets, typing))

# ---- what Clicky typed in ANOTHER window never counts (the same-window check stays)
start(GO, wins=(INSTA,), fill_window=INBOX.window_id)
check("another window's text: the first check is handed nothing", seen == [dict(window=22, earlier=[], decide=True)] and vets == [[]], seen)

check("no draft text in the log", not any(SECRET in r or DRAFT in r for r in records), [r for r in records if SECRET in r][:2])
print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
