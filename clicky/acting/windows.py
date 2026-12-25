"""Windows, through Xlib only, read and never changed: one window again, and the whole tree.

Titles are screen text: untrusted, used only to recognise a window.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from ..writing.target import WritingTarget

logger = logging.getLogger(__name__)

STICKY = -1  # a window shown on every workspace (_NET_WM_DESKTOP 0xFFFFFFFF)
_ALL_DESKTOPS = 0xFFFFFFFF


@dataclass(frozen=True)
class WindowInfo:
    window_id: int
    pid: int | None
    app_class: str
    title: str
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    workspace: int | None = None  # 0-based; STICKY (-1) = on every workspace; None = unreadable
    hidden: bool = False  # minimized (_NET_WM_STATE_HIDDEN)

    def as_target(self) -> WritingTarget:
        return WritingTarget(self.window_id, self.pid, self.app_class, self.title, self.x, self.y, self.width, self.height)


def _read(disp, window_id: int) -> WindowInfo | None:
    from Xlib import X

    window = disp.create_resource_object("window", window_id)
    pid_prop = window.get_full_property(disp.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
    pid = int(pid_prop.value[0]) if pid_prop is not None and len(pid_prop.value) else None
    wm_class = window.get_wm_class() or ("", "")
    name_prop = window.get_full_property(disp.intern_atom("_NET_WM_NAME"), 0)
    title = name_prop.value.decode("utf-8", "replace") if name_prop is not None else ""
    geometry = window.get_geometry()
    origin = window.translate_coords(disp.screen().root, 0, 0)
    desk_prop = window.get_full_property(disp.intern_atom("_NET_WM_DESKTOP"), X.AnyPropertyType)
    workspace = None
    if desk_prop is not None and len(desk_prop.value):
        workspace = STICKY if int(desk_prop.value[0]) == _ALL_DESKTOPS else int(desk_prop.value[0])
    states = window.get_full_property(disp.intern_atom("_NET_WM_STATE"), X.AnyPropertyType)
    hidden = states is not None and disp.intern_atom("_NET_WM_STATE_HIDDEN") in list(states.value)
    return WindowInfo(window_id, pid, str(wm_class[1]), title, -origin.x, -origin.y,
                      int(geometry.width), int(geometry.height), workspace, hidden)


def window_info(window_id: int) -> WindowInfo | None:
    """That window read again now (title too), or None when it's gone."""
    try:
        from Xlib import display, error

        disp = display.Display()
        try:
            return _read(disp, window_id)
        except error.XError:
            return None
        finally:
            disp.close()
    except Exception:  # noqa: BLE001 - no X11 or the window is gone
        return None


# ---------------------------------------------------------------------------------------------------
# The whole X11 tree, read only (plan-privacy §4 step 2.1). Nothing here sends input, moves focus or
# changes a window. A field that can't be read is None, never a guess: the privacy check fails closed.


@dataclass(frozen=True)
class XWindow:
    """One top-level window as X11 has it: the root's child (a frame, or an unmanaged pop-up) and the
    app window inside it. Position and size are the frame's on the root, border included."""
    frame_id: int
    client_id: int | None  # the window carrying WM_STATE (the frame itself when unmanaged); None: none found
    input_only: bool = False
    viewable: bool | None = None  # map state is viewable; None = unreadable
    x: int | None = None
    y: int | None = None
    width: int | None = None
    height: int | None = None
    depth: int | None = None  # the deepest of frame and client (32 = has alpha)
    override: bool = False  # override-redirect: a pop-up the window manager doesn't manage
    opacity: int | None = None  # _NET_WM_WINDOW_OPACITY (lowest of frame and client); None = not set
    extents: tuple[int, int, int, int] | None = None  # _NET_FRAME_EXTENTS: left, right, top, bottom
    pid: int | None = None
    app_class: str = ""
    title: str | None = None  # None = unreadable
    workspace: int | None = None  # STICKY (-1) = every workspace; None = unreadable or not set
    types: tuple[str, ...] = ()  # _NET_WM_WINDOW_TYPE atom names
    states: tuple[str, ...] = ()  # _NET_WM_STATE atom names
    readable: bool = True  # False: an X error while reading it (it may have just closed)


FULL_OPACITY = 0xFFFFFFFF


def _atom_names(disp, prop) -> tuple[str, ...]:
    if prop is None:
        return ()
    return tuple(str(disp.get_atom_name(int(a))) for a in prop.value)


def _client_of(disp, window, depth: int = 0):
    """The window under `window` carrying WM_STATE (the app window a window manager reparented)."""
    from Xlib import X

    if window.get_full_property(disp.intern_atom("WM_STATE"), X.AnyPropertyType) is not None:
        return window
    if depth >= 2:
        return None
    for child in window.query_tree().children:
        found = _client_of(disp, child, depth + 1)
        if found is not None:
            return found
    return None


def _title_of(disp, window) -> str | None:
    from Xlib import X

    prop = window.get_full_property(disp.intern_atom("_NET_WM_NAME"), 0)
    if prop is None:
        prop = window.get_full_property(disp.intern_atom("WM_NAME"), X.AnyPropertyType)
    if prop is None:
        return ""
    value = prop.value
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def _read_x_window(disp, frame) -> XWindow:
    from Xlib import X

    frame_id = int(frame.id)
    try:
        attrs = frame.get_attributes()
        geometry = frame.get_geometry()
    except Exception:  # noqa: BLE001 - it closed between the tree and this read
        return XWindow(frame_id, None, readable=False)
    input_only = attrs.win_class == X.InputOnly
    border = int(getattr(geometry, "border_width", 0) or 0)
    base = {"input_only": input_only, "viewable": attrs.map_state == X.IsViewable,
            "x": int(geometry.x), "y": int(geometry.y), "width": int(geometry.width) + 2 * border,
            "height": int(geometry.height) + 2 * border, "depth": int(geometry.depth),
            "override": bool(attrs.override_redirect)}
    if input_only:
        return XWindow(frame_id, None, **base)
    try:
        client = _client_of(disp, frame)
        opacity_atom = disp.intern_atom("_NET_WM_WINDOW_OPACITY")
        opacities = []
        for window in (frame, client):
            prop = window.get_full_property(opacity_atom, X.AnyPropertyType) if window is not None else None
            if prop is not None and len(prop.value):
                opacities.append(int(prop.value[0]))
        opacity = min(opacities) if opacities else None
        if client is None:
            return XWindow(frame_id, None, opacity=opacity, **base)
        depth = max(base["depth"], int(client.get_geometry().depth))
        base["depth"] = depth
        pid_prop = client.get_full_property(disp.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
        pid = int(pid_prop.value[0]) if pid_prop is not None and len(pid_prop.value) else None
        wm_class = client.get_wm_class() or ("", "")
        desk = client.get_full_property(disp.intern_atom("_NET_WM_DESKTOP"), X.AnyPropertyType)
        workspace = None
        if desk is not None and len(desk.value):
            workspace = STICKY if int(desk.value[0]) == _ALL_DESKTOPS else int(desk.value[0])
        ext = client.get_full_property(disp.intern_atom("_NET_FRAME_EXTENTS"), X.AnyPropertyType)
        extents = tuple(int(v) for v in ext.value[:4]) if ext is not None and len(ext.value) >= 4 else None
        types = _atom_names(disp, client.get_full_property(disp.intern_atom("_NET_WM_WINDOW_TYPE"), X.AnyPropertyType))
        states = _atom_names(disp, client.get_full_property(disp.intern_atom("_NET_WM_STATE"), X.AnyPropertyType))
        return XWindow(frame_id, int(client.id), opacity=opacity, extents=extents, pid=pid,
                       app_class=str(wm_class[1]), title=_title_of(disp, client), workspace=workspace,
                       types=types, states=states, **base)
    except Exception:  # noqa: BLE001 - it closed mid-read: what was read stays, the rest is unreadable
        return XWindow(frame_id, None, readable=False, **base)


def x_tree(disp=None) -> tuple[XWindow, ...] | None:
    """Every child of the root, bottom of the stack first, or None when the tree can't be read."""
    try:
        from Xlib import display

        own = disp is None
        disp = disp or display.Display()
        try:
            children = disp.screen().root.query_tree().children
            return tuple(_read_x_window(disp, child) for child in children)
        finally:
            if own:
                disp.close()
    except Exception:  # noqa: BLE001 - no X11 or the tree can't be read: the caller blacks everything
        logger.warning("couldn't read the X11 tree")
        return None


def compositor_owner(disp=None) -> int | None:
    """The window owning _NET_WM_CM_S<screen> (a compositor is running), or None. Raises when it
    can't be read: the caller treats that as doubt."""
    from Xlib import X, display

    own = disp is None
    disp = disp or display.Display()
    try:
        owner = disp.get_selection_owner(disp.intern_atom(f"_NET_WM_CM_S{disp.get_default_screen()}"))
        owner_id = int(getattr(owner, "id", owner) or 0)
        return None if owner_id == X.NONE else owner_id
    finally:
        if own:
            disp.close()


def window_under_pointer() -> int | None:
    """The app window a click right now would land in: the one X itself finds under the pointer (an
    overlay that lets clicks through doesn't count). None when it can't be told."""
    try:
        from Xlib import display

        disp = display.Display()
        try:
            child = disp.screen().root.query_pointer().child
            if not child:
                return None
            client = _client_of(disp, child)
            return int((client or child).id)
        finally:
            disp.close()
    except Exception:  # noqa: BLE001 - no X11 or the window just closed: can't be told
        return None


def active_window_id() -> int | None:
    try:
        from Xlib import X, display

        disp = display.Display()
        try:
            prop = disp.screen().root.get_full_property(disp.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
            return int(prop.value[0]) if prop is not None and len(prop.value) and prop.value[0] else None
        finally:
            disp.close()
    except Exception:  # noqa: BLE001 - no X11: no active window
        return None
