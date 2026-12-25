"""Desktop acting is gone: nothing in Zov opens an app or a page, switches to another window or presses a
button for a draft, and no table names a site or an app for it. Fakes only (harness_bg)."""
import json, os, sys, tempfile
sys.argv = [sys.argv[0], sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="clicky-tests-state.")]
from harness_bg import *  # noqa: F401,F403 - the state machine with fakes
from harness_bg import ns, sm, F, check, finish
from pathlib import Path

ROOT = Path(sys.argv[1])
for name in ("actor", "apps", "buttons", "links", "options", "services"):
    check(f"clicky/acting/{name}.py is gone", not (ROOT / "clicky" / "acting" / f"{name}.py").exists())
for name in ("api", "desktop", "tools"):
    check(f"clicky/hands/{name}.py is gone", not (ROOT / "clicky" / "hands" / f"{name}.py").exists())
from clicky.acting import guard, windows
check("the guard holds key and text rules only", not any(hasattr(guard, x) for x in ("AgentTask", "ACT_KINDS", "ExpectedWindow", "action_refusal")))
check("the window code reads and never switches", not any(hasattr(windows, x) for x in ("activate", "_request_activation")))
for name in ("act_on", "set_act_on", "_begin_acting", "_act_step", "_page_needs_you", "_acting_context", "_stop_acting"):
    check(f"the state machine has no {name}", not hasattr(sm, name))
for name in ("ACTING_PROMPT", "POINT_PROMPT", "NEED_BUTTONS", "service_note"):
    check(f"the where-to-type check has no {name}", not hasattr(F, name))
helper = (ROOT / "clicky" / "writing" / "atspi_helper.py").read_text()
check("the accessibility helper has no way to press anything", "do_action" not in helper and '"press"' not in helper.split("def main")[1])
sources = "\n".join(p.read_text() for p in (ROOT / "clicky").rglob("*.py")).lower()
check("nothing starts apps from the app menu", "gtk-launch" not in sources)
check("no site has a compose link in the code", not any(s in sources for s in ("mail.google.com", "outlook.live.com", "docs.new", "web.whatsapp.com")))

from clicky.ui.tray import TrayController
tray = TrayController()  # kept: its menu goes with it
texts = [a.text().lower() for a in tray._menu.actions()]
check("the tray has no switch for it", not any("button" in t or "open apps" in t for t in texts), texts)

# A model that asks for it anyway: nothing is typed anywhere, and the draft is shown and copied or the user
# is asked to click the box, exactly as for any answer Zov can't read.
Gem, FAST, STRONG = ns["Gem"], ns["FAST"], ns["STRONG"]
for answer in ({"status": "open", "open": "L1"}, {"status": "focus", "press": 1, "safe": True}, {"status": "blocked", "kind": "login"}):
    reply = json.dumps(answer)
    check(f"an answer of {answer['status']!r} is no answer", F.read_reply(reply, [], []) is None)
    typed = ns["write"](Gem(**{FAST: [reply] * 3, STRONG: [reply]}))
    check(f"...and types nothing", typed == [], typed)

finish()
