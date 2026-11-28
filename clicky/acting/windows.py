"""Windows, through Xlib only: list them, read one again, switch to one.

Clicky's own windows are never listed. Titles are screen text: untrusted, used only
to recognise a window (and shown to Gemini marked as untrusted).
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass

from ..writing.target import WritingTarget

logger = logging.getLogger(__name__)

WINDOW_LIMIT = 20  # windows offered to the check
STICKY = -1  # a window shown on every workspace (_NET_WM_DESKTOP 0xFFFFFFFF)
_ALL_DESKTOPS = 0xFFFFFFFF
ACTIVATE_WAIT_S = 2.0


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


def _normal(disp, window_id: int) -> bool:
    """A normal app window (not a dock, panel, desktop, menu or a window kept off the taskbar)."""
    from Xlib import X

    window = disp.create_resource_object("window", window_id)
    kinds = window.get_full_property(disp.intern_atom("_NET_WM_WINDOW_TYPE"), X.AnyPropertyType)
    normal = disp.intern_atom("_NET_WM_WINDOW_TYPE_NORMAL")
    if kinds is not None and len(kinds.value) and normal not in list(kinds.value):
        return False
    states = window.get_full_property(disp.intern_atom("_NET_WM_STATE"), X.AnyPropertyType)
    skip = disp.intern_atom("_NET_WM_STATE_SKIP_TASKBAR")
    return not (states is not None and skip in list(states.value))


def list_windows(limit: int = WINDOW_LIMIT) -> list[WindowInfo]:
    """App windows, the one on top first. Never Clicky's own."""
    try:
        from Xlib import X, display

        disp = display.Display()
        try:
            root = disp.screen().root
            prop = root.get_full_property(disp.intern_atom("_NET_CLIENT_LIST_STACKING"), X.AnyPropertyType)
            if prop is None:
                prop = root.get_full_property(disp.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
            ids = list(reversed(list(prop.value))) if prop is not None else []
            found: list[WindowInfo] = []
            for window_id in ids:
                try:
                    if not _normal(disp, int(window_id)):
                        continue
                    info = _read(disp, int(window_id))
                except Exception:  # noqa: BLE001 - a window that just closed
                    logger.debug("window %s closed while listing", window_id)
                    continue
                if info is None or info.pid == os.getpid():
                    continue
                found.append(info)
                if len(found) >= limit:
                    break
            return found
        finally:
            disp.close()
    except Exception:
        logger.warning("couldn't list windows", exc_info=True)
        return []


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


def frame_box(window_id: int) -> tuple[int, int, int, int] | None:
    """The window's whole frame on the root (title bar included): its area grown by _NET_FRAME_EXTENTS.
    None when it can't be read."""
    try:
        from Xlib import X, display

        disp = display.Display()
        try:
            window = disp.create_resource_object("window", window_id)
            info = _read(disp, window_id)
            ext = window.get_full_property(disp.intern_atom("_NET_FRAME_EXTENTS"), X.AnyPropertyType)
            if info is None or ext is None or len(ext.value) < 4:
                return None
            left, right, top, bottom = (int(v) for v in ext.value[:4])
            return (info.x - left, info.y - top, info.width + left + right, info.height + top + bottom)
        finally:
            disp.close()
    except Exception:  # noqa: BLE001 - no X11 or the window is gone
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


def own_pixels(disp, frame_id: int, width: int, height: int, name_only: bool = False):
    """That window's own pixels from its compositor pixmap (XCompositeNameWindowPixmap), as an RGB image,
    alpha dropped. Only that window's: nothing covering it. The pixmap is freed after the read. Raises
    when the window isn't redirected or anything fails (the caller falls back). `name_only`: only prove
    the pixmap can be named, return None."""
    from PIL import Image
    from Xlib import X, error

    disp.composite_query_version()  # announces the version naming needs (0.2+)
    caught = error.CatchError()
    pixmap = disp.create_resource_object("window", frame_id).composite_name_window_pixmap(onerror=caught)
    disp.sync()
    if caught.get_error() is not None:
        raise RuntimeError("the window's pixmap can't be named (not redirected)")
    try:
        if name_only:
            return None
        reply = pixmap.get_image(0, 0, width, height, X.ZPixmap, 0xFFFFFFFF)
        return Image.frombytes("RGB", (width, height), reply.data, "raw", "BGRX")
    finally:
        pixmap.free(onerror=error.CatchError())
        disp.sync()


def workspaces() -> tuple[int | None, int]:
    """(the current workspace, 0-based, or None; how many there are, 0 when unreadable). Read only."""
    try:
        from Xlib import X, display

        disp = display.Display()
        try:
            root = disp.screen().root
            count = root.get_full_property(disp.intern_atom("_NET_NUMBER_OF_DESKTOPS"), X.AnyPropertyType)
            current = root.get_full_property(disp.intern_atom("_NET_CURRENT_DESKTOP"), X.AnyPropertyType)
            n = int(count.value[0]) if count is not None and len(count.value) else 0
            now = int(current.value[0]) if current is not None and len(current.value) else None
            return (now if now is not None and 0 <= now < n else None), n
        finally:
            disp.close()
    except Exception:  # noqa: BLE001 - no X11: nothing to read
        return None, 0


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


def _request_activation(window_id: int) -> None:
    """Ask the window manager to bring that window to the front (_NET_ACTIVE_WINDOW, as a pager does)."""
    from Xlib import X, display, protocol

    disp = display.Display()
    try:
        root = disp.screen().root
        event = protocol.event.ClientMessage(
            window=disp.create_resource_object("window", window_id),
            client_type=disp.intern_atom("_NET_ACTIVE_WINDOW"),
            data=(32, [2, X.CurrentTime, 0, 0, 0]),
        )
        root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        disp.sync()
    finally:
        disp.close()


async def activate(window_id: int, wait_s: float = ACTIVATE_WAIT_S) -> bool:
    """Switch to that window; True once it is the active one."""
    if active_window_id() == window_id:
        return True
    try:
        _request_activation(window_id)
    except Exception:
        logger.warning("couldn't ask for window %s", window_id, exc_info=True)
        return False
    loop = asyncio.get_running_loop()
    end = loop.time() + wait_s
    while loop.time() < end:
        if active_window_id() == window_id:
            return True
        await asyncio.sleep(0.05)
    return False
