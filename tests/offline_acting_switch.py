"""Desktop acting is off for good: no switch, no setting, and a check that asks for it opens nothing.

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
from clicky.ui.tray import TrayController

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

state_file = Path(TMP) / "clicky" / "state.json"
state_file.parent.mkdir(parents=True, exist_ok=True)
state_file.write_text(json.dumps({"voice_on": False, "act_on": True}))  # as an older Zov left it
saved = SS.load_state()
check("an older state file with acting on still loads", saved.voice_on is False)
check("...and its switch is ignored", not hasattr(saved, "act_on"))
SS.save_state(saved)
check("...and gone after the next save", "act_on" not in json.loads(state_file.read_text()))

tray = TrayController()
texts = [a.text().lower() for a in tray._menu.actions()]
check("the tray has no switch for it", not any("button" in t or "open apps" in t for t in texts), texts)

from clicky.ui.overlay import Overlay
from clicky import state as ST
from clicky.writing.target import WritingTarget
import gate_fakes; gate_fakes.install(ST)  # B3: the working window checked clear (fake)
sm = ST.CompanionStateMachine(Overlay())
check("Zov starts with acting off", sm.act_on is False)
check("...with no way to switch it on", not hasattr(sm, "set_act_on"))
target = WritingTarget(11, 999, "Opera", "Home - Opera", 0, 0, 800, 600)
check("no acting task starts for a draft, in a browser either", sm._begin_acting(target) is None and sm._act_task is None)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)
