"""The clear-memory button: forgets the chat (last turns and the running summary) and what Clicky
remembers typing; keeps settings, the sign-off name and pending background tasks. Fakes only."""
import asyncio, os, sys
from harness_bg import *
from clicky.llm import memory as M
from clicky.llm.gemini import GeminiRequest
from clicky.privacy import gate as GT
def answer_text(t): return GT.model_reply(t, GT._new_serial())  # an answer from a gated request (B3)
FG_REQ = f"note that lunch moved {MARK}"

# ====================== Part 1: the chat memory alone
calls, release = [], []
async def slow_summary(request, system):
    calls.append(request.user_prompt); ev = asyncio.Event(); release.append(ev); await ev.wait(); return answer_text(f"old summary {MARK}")
async def part1():
    m = M.ChatMemory(slow_summary, keep_full=2)
    for i in range(4): m.add(GT.user_words(f"q{i}"), answer_text(f"a{i}"))
    await asyncio.sleep(0.01)
    busy = m._task is not None and not m._task.done()
    m.clear()
    state = (list(m.recent), m.summary, list(m._waiting))
    for ev in release: ev.set()          # the old summary's answer arrives after the clear
    await asyncio.sleep(0.05)
    late = m.summary
    m.add("new q", "new a"); await asyncio.sleep(0.01)
    return busy, state, late, m
busy, state, late, m = loop.run_until_complete(part1())
check("a summary was being written when the memory was cleared", busy and len(calls) == 1)
check("clear forgets the last turns, the summary and the turns waiting to be summarised", state == ([], "", []), state)
check("the summary that was being written is cancelled: the old one never comes back", late == "" and m.summary == "")
check("the memory works again afterwards", [t.user_text for t in m.recent] == ["new q"])
async def part1b():
    m = M.ChatMemory(None, keep_full=5); m.summary = "an older summary"; m.add("q", "a"); m.clear(); m.clear()
    return m
m = loop.run_until_complete(part1b())
check("clearing twice, or with nothing being written, is fine", m.recent == [] and m.summary == "")

# ====================== Part 2: through Clicky
from clicky.writing.fields import Earlier
def fill_memory():
    sm._memory.clear()
    for i in range(5): sm._memory.add(f"question {i} {MARK}", f"answer {i} {MARK}")
    sm._memory.summary = f"a running summary {MARK}"
    sm._last_fill = (NOTES.window_id, [Earlier(f"typed before {MARK}", "message", "editor", ns["EMPTY_FOCUSED"])])
    sm._last_draft = object()
setup(); fill_memory(); settings.my_name = "Sam Tester"; sm._persisted.my_name = "Saved Name"; sm._persisted.speak_on = False; act_before = sm.act_on
sm.clear_memory(); app.processEvents()
check("one press clears the chat memory: the last 5 turns and the running summary", sm._memory.recent == [] and sm._memory.summary == "")
check("and the typing memory: what Clicky remembers typing, and the last draft", sm._last_fill is None and sm._last_draft is None and sm._earlier_in(NOTES) == [])
check("the bubble says 'Memory cleared.'", ov._bubble.text() == "Memory cleared." and logged("bubble: showed memory_cleared"), ov._bubble.text())
check("saved settings and the sign-off name are untouched", sm._persisted.my_name == "Saved Name" and settings.my_name == "Sam Tester" and sm.act_on == act_before)
check("the log has counts only", any("memory cleared (5 turn(s), summary yes" in x for x in LOG) and MARK not in "".join(LOG))
ask(FG_REQ); until(lambda: sm._typer.calls != [])
check("the next request doesn't see the old chat or count as a follow-up",
      not any("what clicky typed last time" in p for p in sm._gemini.prompts) and not logged("where-to-type: a follow-up"))

# ---- pending background tasks are not touched
mine = field("0:1", "editor", multi=True, focused=True, y=60, text=f"old words here {MARK}")
setup(boxes=[mine], idle=0.0); sm._last_fill = (NOTES.window_id, [Earlier(f"old words here {MARK}", "message", "editor", mine)])
ask(BG_REQ); until(lambda: logged("draft ready")); task = sm._tasks._tasks[0]
sm.clear_memory(); app.processEvents()
check("a pending background task stays pending", sm.background_count() == 1 and task.state in T.ACTIVE_STATES and task.draft == f"BG draft {MARK}")
check("and keeps what it noted when it was asked (its follow-up pieces)", task.follow_up and len(task.earlier) == 1)
IDLE[0] = 10.0; ok = until(lambda: sm._gemini.prompts != [])
check("it is still delivered afterwards", ok and any("what clicky typed last time" in p for p in sm._gemini.prompts))
sm.cancel_background(); spin(0.2)

# ---- while something is running, or the reminder is open
setup(fg_delay=0.5); ask(FG_REQ); spin(0.1); fill_memory(); sm.clear_memory(); app.processEvents()
check("pressed while a request is running: the memory is cleared, the running bubble isn't replaced",
      sm._memory.recent == [] and ov._bubble.text() != "Memory cleared." and "Memory cleared." in sm._explanation, (ov._bubble.text(), sm._explanation))
until(lambda: sm._typer.calls != []); spin(0.1)

# ---- no confirm step, and where the buttons are
from PyQt6.QtWidgets import QPushButton
bar = [b for b in ov._input_card.findChildren(QPushButton) if b.objectName() == "clearBtn"]
check("there is one clear-memory button in the input bar, next to the other buttons", len(bar) == 1 and bar[0].text() == "clear memory" and not bar[0].isCheckable())
from PyQt6.QtCore import Qt
check("it never takes focus", bar[0].focusPolicy() == Qt.FocusPolicy.NoFocus)
setup(); fill_memory(); bar[0].click(); app.processEvents()
check("pressing it clears at once, with no confirm step", sm._memory.recent == [] and sm._last_fill is None and ov._bubble.text() == "Memory cleared.")
from clicky.ui.tray import TrayController
tray = TrayController(); tray.clear_memory_requested.connect(sm.clear_memory)
setup(); fill_memory(); tray._clear_memory_action.trigger(); app.processEvents()
check("the tray menu has 'Clear memory', and it clears at once too", tray._clear_memory_action.text() == "Clear memory" and sm._memory.recent == [] and sm._memory.summary == "")
check("the tray entry is wired in the app", "tray.clear_memory_requested.connect(state_machine.clear_memory)" in open(os.path.join(sys.argv[1], "clicky/app.py")).read())
finish()
