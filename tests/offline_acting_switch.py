"""Acting, step 2: the tray switch (on by default, saved in state.json; off stops a task).

Fakes only, offscreen Qt, a scratch state folder. Nothing on the real desktop."""
import json, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
TMP = tempfile.mkdtemp(prefix="clicky-actswitch-")
os.environ["XDG_STATE_HOME"] = TMP
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
from pathlib import Path

from PyQt6.QtWidgets import QApplication
app = QApplication(sys.argv)

from clicky import state_store as SS
from clicky.acting import guard as G
from clicky.ui.tray import TrayController

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

state_file = Path(TMP) / "clicky" / "state.json"
check("no state file: acting is on", SS.load_state().act_on is True)
state_file.parent.mkdir(parents=True, exist_ok=True)
state_file.write_text(json.dumps({"voice_on": True}))
check("an older state file without the switch: acting is on", SS.load_state().act_on is True)
s = SS.load_state(); s.act_on = False; SS.save_state(s)
check("switched off: saved in state.json", json.loads(state_file.read_text()).get("act_on") is False)
check("switched off: loaded as off", SS.load_state().act_on is False)
s.act_on = True; SS.save_state(s)

tray = TrayController()
action = tray._acting_action
check("the tray has the acting switch, checkable and on", action.isCheckable() and action.isChecked(), action.text())
got = []
tray.acting_toggled.connect(got.append)
action.setChecked(False)
check("unticking it emits off", got == [False])
tray.set_acting_state(True)
check("set_acting_state reflects the switch without emitting", action.isChecked() and got == [False])

from clicky.ui.overlay import Overlay
from clicky import state as ST
import gate_fakes; gate_fakes.install(ST)  # B3: the working window checked clear (fake)
ov = Overlay()
sm = ST.CompanionStateMachine(ov)
check("the state machine starts with the saved switch (on)", sm.act_on is True)
task = G.ActTask(); sm._act_task = task
sm.set_act_on(False)
check("switching off stops a running acting task", task.stopped and "tray" in task.stop_reason, task.stop_reason)
check("switching off is saved", SS.load_state().act_on is False)
check("a stopped task never accepts another action or answer",
      task.authorize(G.OPEN_LINK, switch_on=True) is not None and not task.accept_answer(task.tag()))
sm.set_act_on(True)
check("switching on again is saved", SS.load_state().act_on is True)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
