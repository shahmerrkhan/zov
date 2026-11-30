"""A recording fake desktop for the hands suites (plan-hands S6). No X, no D-Bus, no real input.

It holds windows on a fixed set of workspaces, numbered elements inside each window, a fake
launcher, the user's idle time and the screen lock. Every input that would reach a real desktop
(key, typing, pointer, wheel, focus, workspace switch, window move, open, close) is recorded in
`events` instead, so a suite can prove what did or did not happen, e.g. "zero input while away".

Later steps grow it as their interfaces land; this file only knows windows, elements and events.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

INPUT_KINDS = {"key", "type", "click", "pointer", "wheel", "focus"}  # reach an app or move focus
DESKTOP_KINDS = {"switch", "move", "open", "close"}  # change what is on screen


class FakeError(Exception):
    """The fake desktop would have refused this (no such window, workspace out of range...)."""


@dataclass
class Element:
    id: str
    role: str                 # "button", "link", "tab", "menu item", "list item", "entry", "password", ...
    name: str
    x: int = 0
    y: int = 0
    w: int = 80
    h: int = 24
    text: str = ""
    editable: bool = False

    @property
    def centre(self):
        return self.x + self.w // 2, self.y + self.h // 2


@dataclass
class Window:
    wid: int
    app: str                  # WM_CLASS-like app name, e.g. "firefox", "xed"
    title: str
    pid: int
    workspace: int            # 0-based; -1 = sticky (all workspaces)
    minimized: bool = False
    x: int = 0
    y: int = 0
    w: int = 800
    h: int = 600
    elements: list = field(default_factory=list)
    opened_by_test: bool = True

    def element(self, eid):
        e = next((e for e in self.elements if e.id == eid), None)
        if e is None:
            raise FakeError(f"no element {eid!r} in window {self.wid:#x}")
        return e


class FakeDesktop:
    def __init__(self, workspaces=4, names=None, clock=None):
        if workspaces < 1:
            raise FakeError("at least one workspace")
        self.workspace_names = tuple(names or (f"Workspace {i + 1}" for i in range(workspaces)))
        if len(self.workspace_names) != workspaces:
            raise FakeError("one name per workspace")
        self.current = 0
        self.windows = []
        self.active = None
        self.focused_element = None
        self.events = []
        self.idle_s = 0.0
        self.locked = False
        self._now = 0.0
        self._clock = clock
        self._wids = itertools.count(0x1000001)
        self._pids = itertools.count(50001)
        self.launchers = {}   # app -> dict(title=..., elements=[...], windows=1)

    # -- time and the user --------------------------------------------------
    def now(self):
        return self._clock() if self._clock else self._now

    def advance(self, seconds, user_active=False):
        """Let time pass; the user either touches nothing (idle grows) or is active (idle resets)."""
        self._now += seconds
        self.idle_s = 0.0 if user_active else self.idle_s + seconds

    @property
    def workspace_count(self):
        return len(self.workspace_names)

    # -- windows ------------------------------------------------------------
    def add_window(self, app, title, workspace=None, minimized=False, elements=(), opened_by_test=False,
                   pid=None, **geometry):
        """Put a window on the desktop directly (a window the user had open: opened_by_test False)."""
        ws = self.current if workspace is None else workspace
        if ws != -1 and not 0 <= ws < self.workspace_count:
            raise FakeError(f"workspace {ws} does not exist")
        w = Window(next(self._wids), app, title, pid or next(self._pids), ws, minimized,
                   elements=list(elements), opened_by_test=opened_by_test, **geometry)
        self.windows.append(w)
        return w

    def window(self, wid):
        w = next((w for w in self.windows if w.wid == wid), None)
        if w is None:
            raise FakeError(f"no window {wid:#x}")
        return w

    def visible(self):
        """Windows shown on the current workspace (sticky ones included, minimized ones not)."""
        return [w for w in self.windows if not w.minimized and w.workspace in (self.current, -1)]

    def list_windows(self):
        """Read-only listing, like `wmctrl -lp`: (wid, workspace, pid, app, title, minimized)."""
        return [(w.wid, w.workspace, w.pid, w.app, w.title, w.minimized) for w in self.windows]

    # -- recorded actions ------------------------------------------------------
    def _record(self, kind, **args):
        self.events.append((kind, args, self.now()))

    def inputs(self):
        """Every recorded event that reached an app or moved focus."""
        return [e for e in self.events if e[0] in INPUT_KINDS]

    def launch(self, app):
        """The fake launcher: opens the windows registered for `app` and records one open."""
        spec = self.launchers.get(app)
        if spec is None:
            raise FakeError(f"no launcher for {app!r}")
        pid = next(self._pids)
        made = [self.add_window(app, spec.get("title", app), elements=spec.get("elements", ()),
                                opened_by_test=True, pid=pid) for _ in range(spec.get("windows", 1))]
        self._record("open", app=app, wids=[w.wid for w in made])
        return made

    def close(self, wid):
        w = self.window(wid)
        self.windows.remove(w)
        if self.active == wid:
            self.active, self.focused_element = None, None
        self._record("close", wid=wid)

    def switch(self, n):
        if not 0 <= n < self.workspace_count:
            raise FakeError(f"workspace {n} does not exist")
        self.current = n
        self._record("switch", to=n)

    def move(self, wid, n):
        if n != -1 and not 0 <= n < self.workspace_count:
            raise FakeError(f"workspace {n} does not exist")
        self.window(wid).workspace = n
        self._record("move", wid=wid, to=n)

    def focus(self, wid):
        w = self.window(wid)
        if w.workspace not in (self.current, -1):
            raise FakeError("the window is on another workspace")
        w.minimized = False
        self.active, self.focused_element = wid, None
        self._record("focus", wid=wid)

    def click(self, wid, eid):
        e = self.window(wid).element(eid)
        if e.editable:
            self.focused_element = (wid, eid)
        self._record("click", wid=wid, element=eid, at=e.centre)
        return e

    def type_text(self, text):
        if self.focused_element is None:
            raise FakeError("no box has focus")
        wid, eid = self.focused_element
        e = self.window(wid).element(eid)
        e.text += text
        self._record("type", wid=wid, element=eid, chars=len(text))

    def key(self, combo):
        self._record("key", combo=combo, wid=self.active)

    def wheel(self, wid, notches):
        self._record("wheel", wid=wid, notches=notches)

    def pointer(self, x, y):
        self._record("pointer", at=(x, y))
