"""Background tries that act: a try may open a page, press a button or switch windows through the
same guard as the foreground, with its own step and time limits per try. Fakes only: the fake
check, windows, link opener, button press, Esc grab, typer and clipboard of offline_acting_loop."""
import os, sys, time
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_acting_loop.py")).read()
exec(compile(src[:src.index("# ============ 1. Instagram")], "acting_harness", "exec"))
from clicky import tasks as TK
TK.BUSY_POLL_S = 0.01
MARK = "zqxmarker"
BG_REQ = f"write a very long email to sam@x.com that I'm running late {MARK}"
IDLE = [10.0]
USER_WIN = T.WritingTarget(77, 7777, "Thunar", "files", 0, 0, 500, 500)
st.active_window_target = lambda: USER_WIN
focus = []
class BgTyper(Typer):
    async def activate(self, target): focus.append(target.window_id); return True
def logged(part): return [r for r in records if part in r]
def start(*answers, wins=(INSTA,), opens=(COMPOSE,), gaps=(0.05, 0.1), delay=0.0):
    reset(*answers, wins=wins, opens=opens, delay=delay)
    records.clear(); focus.clear(); IDLE[0] = 10.0
    sm._tasks.cancel_all(); sm._tasks._tasks.clear(); sm._tasks._typed_boxes.clear()
    sm._tasks._idle_seconds = lambda: IDLE[0]
    sm._tasks._gaps_s, sm._tasks._cap_s, sm._tasks._no_answer_gap_s, sm._tasks._show_wait_s = gaps, 4.0, 0.05, 0.3
    sm._typer = BgTyper(); sm._persisted.agent_mode = "writing"; sm._persisted.speak_on = False
    sm._router = Router([DRAFT]); sm._web_search = None
    ov.prompt_submitted.emit(BG_REQ, None, AskOptions()); app.processEvents()
def until(cond, limit=4.0):
    end = time.monotonic() + limit
    while not cond() and time.monotonic() < end: run_for(0.01)
    return cond()
def task(): return sm._tasks._tasks[0]

# ---- 1. a try opens Gmail's compose page by link, then types there
start(open_answer(LINK_GMAIL), GO)
ok = until(lambda: len(ops) == 3)
check("1. a background try may open a page from the link table, once", ok and opened == [("gmail_compose", settings.link_browser_command)], opened)
check("1. the draft is typed into the page it opened, once", typed_in() == [55] and len(ops) == 3 and logged("delivery try 1: typed"), ops)
check("1. the task is marked 'already delivered' (typing), and opening the page alone didn't mark it", task().typing_started is True)
check("1. focus goes back to the window the user was in after the try", focus and focus[-1] == USER_WIN.window_id, focus)
check("1. Esc was held from the first action through typing, then let go", len(grabs) == 1 and grabs[0].what == "acting" and grabs[0].released)
check("1. no key was sent by the acting part (never Enter)", not any(c[:2] == ("xdotool", "key") for c in keys_sent))
check("1. the acting task is over afterwards", sm._act_task is None)
run_for(0.3)
check("1. nothing is opened or typed a second time", len(opened) == 1 and len(ops) == 3)

# ---- 2. a try presses Reply, then types
start(press_answer(REPLY_BTN), GO, wins=(INBOX,))
ok = until(lambda: len(ops) == 3)
check("2. a background try may press a safe button (Reply), once, then type", ok and pressed == ["Reply"] and typed_in() == [44], (pressed, ops))

# ---- 3. a forbidden button ends the task
start(press_answer(SEND_BTN, does="sends the email"), GO, wins=(INBOX,))
ok = until(lambda: clipboard != [])
run_for(0.3)
check("3. the check wants Send pressed: never pressed, nothing typed", ok and pressed == [] and ops == [], (pressed, ops))
check("3. that is a safety refusal: the task ends at once, with the draft kept and copied",
      logged("delivery try 1: give up (refused_button_refused)") and len(logged("delivery try")) == 1 and clipboard == [DRAFT] and sm.background_count() == 0,
      logged("delivery try"))
# ---- 4. Gemini's own verdict "not safe" ends it too
start(press_answer(REPLY_BTN, safe=False), GO, wins=(INBOX,))
ok = until(lambda: clipboard != [])
check("4. a button Gemini doesn't call safe is never pressed, and the task ends", ok and pressed == [] and ops == [] and logged("give up (refused_button_refused)"), logged("delivery try"))
start(press_answer(REPLY_BTN, safe="yes"), GO, wins=(INBOX,))
ok = until(lambda: clipboard != [])
check("4. a verdict that isn't exactly true counts as not safe", ok and pressed == [] and ops == [])

# ---- 5. a page only the user can deal with: a failed try, nobody is asked
start(F.CheckResult(F.BLOCKED, why="this page asks you to sign in", blocked_kind="login"), GO)
ok = until(lambda: logged("delivery try 1: retry (page_needs_you)"))
check("5. a sign-in page in the background is a failed try; Clicky doesn't wait for a reply", ok and sm._waiting is None and ops == [])
ok = until(lambda: len(ops) == 3)
check("5. the next try looks again and types", ok and logged("delivery try 2: typed"), logged("delivery try"))

# ---- 6. the step limit holds per try, and each try gets a fresh guard
loops = [open_answer(LINK_GMAIL)] + [press_answer(REPLY_BTN)] * 20
start(*loops, gaps=(0.05, 0.05), opens=(COMPOSE,))
ok = until(lambda: len(logged("delivery try")) >= 2, 8.0)
sm.cancel_background(); run_for(0.2)
ids = {c["tag"][0] for c in calls if c["tag"]}
first = [c for c in calls if c["tag"] and c["tag"][0] == calls[0]["tag"][0]]
check("6. a try that keeps acting stops at the guard's 8 steps: a failed try", ok and logged("delivery try 1: retry (guard_refused)") and max(c["tag"][1] for c in first) <= G.MAX_STEPS if hasattr(G, "MAX_STEPS") else ok,
      (logged("delivery try"), len(first)))
check("6. the next try runs under a new guard with its own limits", len(ids) >= 2, ids)
check("6. nothing was typed", ops == [])

# ---- 7. Esc during a try that is acting
start(open_answer(LINK_GMAIL), GO, delay=0.3)
until(lambda: len(calls) == 2)   # the page is open, the second check is running
grabs[0].on_escape(); run_for(0.6)
check("7. Esc during a background try stops it for good: nothing typed, never tried again",
      ops == [] and logged("delivery try 1: final (esc)") and len(logged("delivery try")) == 1 and sm.background_count() == 0, logged("delivery try"))

# ---- 8. the tray switch off: no acting in the background either
sm.set_act_on(False)
start(F.CheckResult(F.OPEN, why="wrong page"), GO)
until(lambda: logged("delivery try 1"))
check("8. with acting switched off a background try opens nothing", opened == [] and pressed == [] and logged("delivery try 1: retry"), (opened, pressed, logged("delivery try"), logged("background:")))
sm.cancel_background(); sm.set_act_on(True); run_for(0.1)

# ---- a try that breaks is a failed try, not a stuck task
def boom(k): raise RuntimeError("broken")
start(boom, GO)
ok = until(lambda: len(ops) == 3)
check("a try that raises an error counts as a failed try, and the next one lands", ok and logged("delivery try 1: retry (error)") and logged("delivery try 2: typed"), logged("delivery try"))

# ---- 9. the window is checked again on every try
start(GO, wins=(INSTA,))
WINS[22] = WN.WindowInfo(22, 998, "Firefox", "x", 0, 0, 10, 10)
ok = until(lambda: clipboard != [])
check("9. the window shows a different app by the time of the try: nothing typed or opened there", ok and ops == [] and opened == [] and logged("give up (window_changed)"))
check("the log never has the request, the draft or an address", not any(MARK in r or DRAFT in r or "sam@x.com" in r for r in records))

# ---- 10. the automatic handoff while an acting step is in flight: the step finishes first
from clicky import progress as P
st.HANDOFF_POLL_S = 0.02
P.HANDOFF_AFTER_S, P.HANDOFF_CAP_S = 0.15, 5.0
FG_REQ = f"write an email to sam@x.com that I'm running late {MARK}"
real_fields = A.list_fields
async def slow_fields(pid):
    await asyncio.sleep(0.1); return await fake_fields(pid)
A.list_fields = slow_fields   # the page takes a while to settle: the open step runs past the mark
reset(open_answer(LINK_GMAIL), GO, GO, wins=(INSTA,))
records.clear(); focus.clear(); IDLE[0] = 0.0
sm._tasks.cancel_all(); sm._tasks._tasks.clear(); sm._tasks._typed_boxes.clear()
sm._typer = BgTyper(); sm._router = Router([DRAFT])
ov.prompt_submitted.emit(FG_REQ, None, AskOptions()); app.processEvents()
ok = until(lambda: logged("handoff: task"))
check("10. the mark passes while a page is being opened: that step finishes, then the request is handed off",
      ok and opened == [("gmail_compose", settings.link_browser_command)] and "stage act, draft ready" in logged("handoff: task")[0]
      and ops == [], (opened, logged("handoff:"), ops))
check("10. the acting task of the foreground run is over and Esc was let go", sm._act_task is None and all(g.released for g in grabs))
check("10. Clicky is free again", sm._state == st.CompanionState.IDLE)
IDLE[0] = 10.0
ok = until(lambda: len(ops) == 3)
run_for(0.3)
check("10. the background task types the draft once; the page is not opened a second time", ok and len(ops) == 3 and len(opened) == 1, (ops, opened))
A.list_fields = real_fields
P.HANDOFF_AFTER_S, P.HANDOFF_CAP_S = 30.0, 90.0
check("the log never has the request, the draft or an address (handoff)", not any(MARK in r or DRAFT in r or "sam@x.com" in r for r in records))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
