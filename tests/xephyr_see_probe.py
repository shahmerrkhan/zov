"""H2 probe for xephyr_hands.py: runs Clicky's read-only Desktop.observe INSIDE the test world only.

Refuses to run unless DISPLAY is :7 and the test-world marker is set. Read only: nothing is typed,
clicked, focused or moved. Prints one JSON line; writes the marked screenshot to argv[2].
Usage (by xephyr_hands.py, through Desk.run_in_world): python xephyr_see_probe.py <repo> <out.jpg>
"""
import asyncio
import json
import os
import sys

if os.environ.get("DISPLAY") != ":7" or not os.environ.get("CLICKY_TEST_WORLD"):
    print(json.dumps({"refused": "not inside the :7 test world"}))
    sys.exit(2)
sys.path.insert(0, sys.argv[1])
os.environ.setdefault("GEMINI_API_KEY", "fake")
from clicky.hands import desktop as D  # noqa: E402

dk = D.Desktop()
obs = asyncio.run(dk.observe())
if obs.marked_screenshot:
    with open(sys.argv[2], "wb") as f:
        f.write(obs.marked_screenshot)
print(json.dumps({
    "workspace": obs.workspace, "workspaces": obs.workspaces, "active": obs.active, "note": obs.note,
    "windows": [[w.id, w.workspace, w.minimized, w.pid, w.app_class, w.title] for w in obs.windows],
    "elements": [[e.number, e.role, e.name, list(e.box)] for e in obs.elements],
    "focused": obs.focused.number if obs.focused else None,
    "kinds": [s.kind for s in dk.seen],
}))
