"""The hands' only door to the desktop: X11, the accessibility helper and the screen (plan-hands S2).

H2 is read only: windows with their workspaces, the current workspace, the numbered elements of the
active window and a screenshot with those numbers drawn on it. Nothing here sends a key, moves the
pointer, moves focus or changes a window.

Window titles and element names are screen text: untrusted, never logged, and passed on only as
data. When something can't be read the observation says so in `note` and never guesses ids.
"""

from __future__ import annotations

import io
import logging
import time
from dataclasses import dataclass

from ..acting import windows as win
from ..privacy import check as privacy_check
from ..writing.typer import atspi
from . import marks
from .api import ElementRef, Observation, WindowRef

logger = logging.getLogger(__name__)

WINDOW_LIMIT = 50  # windows in one observation
SCREENSHOT_LONG_SIDE = 1600
SCREENSHOT_QUALITY = 80

# A copy of clicky/writing/atspi_helper.py's `elements` constants (the helper can't import Clicky's
# code; a test keeps the two the same).
ELEMENT_LIMIT = 80
ELEMENT_NAME_LIMIT = 200
CONTROL_ROLES = frozenset({
    "push button", "toggle button", "split button", "button",  # buttons
    "link",  # links
    "page tab",  # tabs
    "menu item", "check menu item", "radio menu item", "menu",  # menu items
    "list item", "tree item", "table row",  # list rows
})
BOX_ROLES = frozenset({"password text", "terminal"})
KINDS = ("control", "box")

# Notes (fixed words, never screen text).
NO_WORKSPACES = "workspaces can't be read"
NO_WINDOWS = "no app windows can be read"
NO_ACTIVE = "no app window is active"
NO_PID = "the active window has no process id, so its elements can't be read"
NO_ELEMENTS = "the active window's elements can't be read"
OTHER_WINDOW = "accessibility shows another window of that app, so no elements are numbered"
NOT_FULLY_READ = "the active window couldn't be fully read, so no elements are numbered"
NO_SCREENSHOT = "no screenshot"


@dataclass(frozen=True)
class Seen:
    """What Clicky needs to find a numbered element again (H6): never shown to the brain."""
    number: int
    window_id: int
    pid: int
    helper_id: str
    role: str
    name: str
    kind: str
    focused: bool


def window_ref(info: win.WindowInfo) -> WindowRef:
    return WindowRef(info.window_id, info.pid, info.app_class, info.title, info.workspace,
                     minimized=info.hidden)


def list_windows() -> tuple[WindowRef, ...]:
    """App windows, the one on top first, with their workspaces. Never Clicky's own."""
    return tuple(window_ref(w) for w in win.list_windows(limit=WINDOW_LIMIT))


def workspaces() -> tuple[int | None, int]:
    """(current workspace, 0-based or None; how many, 0 when unreadable)."""
    return win.workspaces()


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def clean_elements(raw: object) -> list[dict]:
    """The helper's element list with anything malformed or off the role list dropped, capped."""
    if not isinstance(raw, list):
        return []
    kept = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role, name, kind, hid = item.get("role"), item.get("name", ""), item.get("kind"), item.get("id")
        if not (isinstance(role, str) and isinstance(name, str) and isinstance(hid, str) and hid):
            continue
        if kind not in KINDS or (kind == "control" and role not in CONTROL_ROLES):
            continue
        if not all(_int(item.get(k)) for k in ("x", "y", "w", "h")) or item["w"] <= 0 or item["h"] <= 0:
            continue
        kept.append({"id": hid, "role": role, "name": name[:ELEMENT_NAME_LIMIT], "kind": kind,
                     "focused": item.get("focused") is True,
                     "x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"]})
        if len(kept) >= ELEMENT_LIMIT:
            break
    return kept


def same_window(helper: object, info: win.WindowInfo | None,
                frame: tuple[int, int, int, int] | None = None) -> bool:
    """The helper read exactly the window X11 calls active (plan-privacy §4 step 2.10, S33): its walk
    finished, same pid, the same trimmed title (both non-empty), frame within 4 px of the app area or
    of the whole frame (`frame`, title bar included). Anything less: no."""
    if info is None:
        return False
    return privacy_check.confirmed(helper, info.pid, info.title, ((info.x, info.y, info.width, info.height), frame))


def number(items: list[dict], window_id: int, pid: int) -> tuple[tuple[ElementRef, ...], tuple[Seen, ...]]:
    """Numbers 1, 2, 3... in reading order (the helper's order)."""
    refs, seen = [], []
    for n, item in enumerate(items[:ELEMENT_LIMIT], 1):
        box = (item["x"], item["y"], item["w"], item["h"])
        refs.append(ElementRef(n, window_id, "a11y", item["role"], item["name"], box))
        seen.append(Seen(n, window_id, pid, item["id"], item["role"], item["name"], item["kind"], item["focused"]))
    return tuple(refs), tuple(seen)


def _monitor_for(point: tuple[int, int] | None):
    from ..screen.monitors import enumerate_monitors

    monitors = enumerate_monitors()
    if not monitors:
        return None
    if point is not None:
        for m in monitors:
            if m.contains_global_point(*point):
                return m
    return monitors[0]


def grab(point: tuple[int, int] | None):
    """(the screen holding `point` as an RGB image, its top-left on the desktop), or None."""
    import mss
    from PIL import Image

    monitor = _monitor_for(point)
    if monitor is None:
        return None
    with mss.mss() as sct:
        shot = sct.grab({"left": monitor.x, "top": monitor.y, "width": monitor.width, "height": monitor.height})
    return Image.frombytes("RGB", shot.size, shot.rgb), (monitor.x, monitor.y)


def encode(image) -> bytes:
    from PIL import Image

    if max(image.size) > SCREENSHOT_LONG_SIDE:
        scale = SCREENSHOT_LONG_SIDE / max(image.size)
        image = image.resize((int(image.size[0] * scale), int(image.size[1] * scale)), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=SCREENSHOT_QUALITY)
    return buffer.getvalue()


class Desktop:
    """Reads the desktop for the hands. Keeps what it numbered last (`seen`) so a later step can find
    an element again; the brain only ever gets the Observation."""

    def __init__(self) -> None:
        self.seen: tuple[Seen, ...] = ()

    async def elements(self, pid: int) -> tuple[list[dict] | None, dict]:
        """(the cleaned element list and the helper's whole answer) or (None, the answer)."""
        result = await atspi("elements", pid)
        if not result.get("ok"):
            return None, result
        return clean_elements(result.get("elements")), result

    async def observe(self, screenshot: bool = True) -> Observation:
        started = time.monotonic()
        notes = []
        current, count = workspaces()
        if count <= 0:
            notes.append(NO_WORKSPACES)
        listed = list_windows()
        if not listed:
            notes.append(NO_WINDOWS)
        active_id = win.active_window_id()
        active = next((w for w in listed if w.id == active_id), None)
        refs: tuple[ElementRef, ...] = ()
        self.seen = ()
        if active is None:
            notes.append(NO_ACTIVE)
        elif active.pid is None:
            notes.append(NO_PID)
        else:
            items, answer = await self.elements(active.pid)
            if items is None:
                notes.append(NO_ELEMENTS)
            elif answer.get("complete") is not True:
                notes.append(NOT_FULLY_READ)
            elif not same_window(answer, win.window_info(active.id), win.frame_box(active.id)):
                notes.append(OTHER_WINDOW)
            else:
                refs, self.seen = number(items, active.id, active.pid)
        focused_n = next((s.number for s in self.seen if s.focused), None)
        focused = next((r for r in refs if r.number == focused_n), None)
        shot = None
        if screenshot:
            try:
                centre = None
                if active is not None:
                    info = win.window_info(active.id)
                    if info is not None:
                        centre = (info.x + info.width // 2, info.y + info.height // 2)
                grabbed = grab(centre)
                if grabbed is not None:
                    image, origin = grabbed
                    shot = encode(marks.draw_marks(image, [(r.number, r.box) for r in refs], origin))
            except Exception:  # no screen: the observation says so
                logger.warning("hands: observe: no screenshot", exc_info=True)
            if shot is None:
                notes.append(NO_SCREENSHOT)
        logger.info("hands: observe: %d windows, %d elements in %.2f s", len(listed), len(refs),
                    time.monotonic() - started)
        return Observation(current, max(count, 0), listed, active.id if active else None, focused, refs,
                           shot, "", "; ".join(notes))
