"""Offline tests for the recording fake desktop (fake_desktop.py, plan-hands S6). No X, no input."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_desktop as F  # noqa: E402

PASS = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except F.FakeError as e:
        return str(e)
    return None


d = F.FakeDesktop()
check("4 workspaces by default, named 1-based", d.workspace_count == 4 and d.workspace_names[0] == "Workspace 1")
check("no workspaces refused", raises(F.FakeDesktop, 0) is not None)
check("names must match the count", raises(F.FakeDesktop, 2, ("one",)) is not None)
raises_attr = True
try:
    d.workspace_count = 3
    raises_attr = False
except AttributeError:
    pass
check("assigning a workspace count fails", raises_attr)

mail = d.add_window("thunderbird", "Inbox", workspace=0)
term = d.add_window("xfce4-terminal", "Terminal", workspace=1)
sticky = d.add_window("xfce4-panel", "Panel", workspace=-1)
mini = d.add_window("xed", "Notes", workspace=0, minimized=True)
check("user windows are not marked as opened by the test", not mail.opened_by_test)
check("each window gets its own id and pid", len({w.wid for w in d.windows}) == 4 and len({w.pid for w in d.windows}) == 4)
check("workspace out of range refused", raises(d.add_window, "x", "x", workspace=4) is not None)
vis = {w.title for w in d.visible()}
check("visible on workspace 0: inbox and sticky panel, not the minimized one", vis == {"Inbox", "Panel"}, vis)
before = list(d.events)
rows = d.list_windows()
check("listing windows shows all four with workspace and minimized flag",
      [(r[1], r[5]) for r in rows] == [(0, False), (1, False), (-1, False), (0, True)], rows)
check("listing is read-only (no event)", d.events == before)

d.switch(1)
check("switch recorded, current workspace moves", d.current == 1 and d.events[-1][0] == "switch")
check("sticky window visible on every workspace", sticky in d.visible() and term in d.visible())
check("switch out of range refused", raises(d.switch, 4) is not None and d.current == 1)
check("focus on a window of another workspace refused", raises(d.focus, mail.wid) is not None)
d.move(mail.wid, 1)
check("move recorded and read back", mail.workspace == 1 and d.events[-1] == ("move", {"wid": mail.wid, "to": 1}, 0.0))
check("move to a missing workspace refused", raises(d.move, mail.wid, 7) is not None)

d.launchers["zenity"] = {"title": "Form", "elements": [F.Element("e1", "entry", "Name", 10, 10, editable=True),
                                                      F.Element("b1", "button", "OK", 10, 50)]}
d.launchers["twowin"] = {"title": "Two", "windows": 2}
(form,) = d.launch("zenity")
check("fake launcher: new window, marked opened by the test", form.opened_by_test and form.app == "zenity")
check("launch recorded with the new id", d.events[-1][0] == "open" and d.events[-1][1]["wids"] == [form.wid])
two = d.launch("twowin")
check("a launcher can open two windows (same pid)", len(two) == 2 and two[0].pid == two[1].pid)
check("unknown launcher refused", raises(d.launch, "opera") is not None)

check("typing with no focused box refused", raises(d.type_text, "hi") is not None)
d.focus(form.wid)
e = d.click(form.wid, "e1")
check("click lands at the element centre", d.events[-1][1]["at"] == e.centre == (50, 22), e.centre)
d.type_text("Ada")
check("typed text reaches the focused box", form.element("e1").text == "Ada")
check("typing recorded with a count, not the text", d.events[-1] == ("type", {"wid": form.wid, "element": "e1", "chars": 3}, 0.0))
d.click(form.wid, "b1")
check("clicking a button does not move box focus", d.focused_element == (form.wid, "e1"))
check("unknown element refused", raises(d.click, form.wid, "zz") is not None)
d.key("ctrl+tab")
d.wheel(form.wid, 3)
d.pointer(5, 5)
kinds = [k for k, _, _ in d.inputs()]
check("inputs() lists focus, clicks, typing, keys, wheel, pointer",
      kinds == ["focus", "click", "type", "click", "key", "wheel", "pointer"], kinds)
check("desktop changes are not counted as input", all(k not in F.INPUT_KINDS for k in ("switch", "move", "open", "close")))
d.close(form.wid)
check("closing the active window clears focus", d.active is None and d.focused_element is None)
check("closed window is gone", raises(d.window, form.wid) is not None)

d2 = F.FakeDesktop(2)
d2.advance(61)
check("idle grows while the user touches nothing", d2.idle_s == 61 and d2.now() == 61)
d2.advance(1, user_active=True)
check("user activity resets idle", d2.idle_s == 0)
check("time passing records no input", d2.inputs() == [] and d2.events == [])
d3 = F.FakeDesktop(clock=lambda: 123.0)
d3.switch(1)
check("an injected clock stamps events", d3.events[-1][2] == 123.0)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
