"""Hints from the window list (one-picture plan, step 2): extra boxes to black and areas to read harder.

Pure logic over what `acting/windows.py` read from X11 and what the accessibility helper read from the
active window. Local only: nothing here is sent anywhere, and nothing here moves input or focus.

The window list can only ADD to the picture. What comes back is two lists of (x, y, width, height) boxes on
the desktop and nothing else:
- `boxes`: always black. Zov's own windows, a password box, a private field, a control whose name matched,
  the browser strip of a window whose address is private;
- `private_areas`: the visible part of a window marked private (its title or address matched, or it holds a
  password box or a private field). The OCR step looks harder inside them (personal values).
A window is never blacked as a whole for being private. A list that can't be read gives no hints. Menus,
pop-ups, dialogs, see-through windows, untitled windows and windows the list can't read get nothing.
Only the part of a window that is not covered by a window above it counts.
"""

from __future__ import annotations

import logging
import os
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ..acting import windows as win
from . import check, mask

logger = logging.getLogger(__name__)

Box = tuple[int, int, int, int]  # x, y, width, height on the desktop

RULES_FILE = Path(__file__).with_name("window_rules.toml")
DEFAULT_STRIP_PX = 110


@dataclass(frozen=True)
class Hints:
    boxes: tuple[Box, ...] = ()
    private_areas: tuple[Box, ...] = ()


# ---------------------------------------------------------------------------------------------------
# Boxes


def _ltrb(box: Box) -> tuple[int, int, int, int]:
    return (box[0], box[1], box[0] + box[2], box[1] + box[3])


def _whole(left: int, top: int, right: int, bottom: int) -> Box:
    return (left, top, right - left, bottom - top)


def _intersect(a: Box, b: Box) -> Box | None:
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if right <= left or bottom <= top:
        return None
    return _whole(left, top, right, bottom)


def _subtract(rect: Box, cut: Box) -> list[Box]:
    """`rect` minus `cut`: up to four boxes."""
    hit = _intersect(rect, cut)
    if hit is None:
        return [rect]
    rl, rt, rr, rb = _ltrb(rect)
    hl, ht, hr, hb = _ltrb(hit)
    pieces = [(rl, rt, rr, ht), (rl, hb, rr, rb), (rl, ht, hl, hb), (hr, ht, rr, hb)]
    return [_whole(*p) for p in pieces if p[2] > p[0] and p[3] > p[1]]


def _clip_to_monitors(box: Box, monitors: Sequence[Box]) -> list[Box]:
    if not monitors:
        return [box]
    return [hit for m in monitors if (hit := _intersect(box, m)) is not None]


def _usable(box: object) -> Box | None:
    """A box the helper or X11 gave, or None when it has no usable position."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in box):
        return None
    if box[2] <= 0 or box[3] <= 0:
        return None
    return (box[0], box[1], box[2], box[3])


def _strip_px() -> int:
    try:
        value = tomllib.loads(RULES_FILE.read_text(encoding="utf-8"))["strong"]["browser_strip_px"]
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else DEFAULT_STRIP_PX
    except Exception:  # noqa: BLE001 - not readable: the default strip
        return DEFAULT_STRIP_PX


# ---------------------------------------------------------------------------------------------------
# One window list


@dataclass
class _Entry:
    w: win.XWindow
    box: Box
    shown: list[Box]  # the parts of the window no window above it covers, on a monitor


def _entries(tree: Sequence[win.XWindow], monitors: Sequence[Box]) -> list[_Entry]:
    """The on-screen windows with a box, bottom of the stack first, each with its visible part."""
    on_screen: list[tuple[win.XWindow, Box]] = []
    for w in tree:
        try:
            if check.proven_invisible(w, monitors):
                continue
            box = _usable((w.x, w.y, w.width, w.height))
            if box is None or not w.readable:
                continue
            on_screen.append((w, box))
        except Exception as exc:  # noqa: BLE001 - one window failed: it gives no hint
            logger.warning("privacy: hints: a window couldn't be read (%s)", type(exc).__name__)
    entries = []
    for i, (w, box) in enumerate(on_screen):
        shown = _clip_to_monitors(box, monitors)
        for above, above_box in on_screen[i + 1:]:
            if check.DESKTOP_TYPE in above.types or check.see_through(above):
                continue  # the desktop and see-through windows hide nothing under them
            shown = [piece for part in shown for piece in _subtract(part, above_box)]
        entries.append(_Entry(w, box, shown))
    return entries


def _cut(box: Box, entry: _Entry) -> list[Box]:
    """The part of `box` that shows (not covered, on a monitor)."""
    return [hit for part in entry.shown if (hit := _intersect(box, part)) is not None]


def _ancestor_or_label(items: list[dict], target: dict) -> tuple[str, Box] | None:
    """For a control with no box: the box of the nearest element the helper placed (its ids are paths,
    "<window>:<child>.<child>"), the deepest one that holds it, else a neighbour in the same parent."""
    ident = target.get("id")
    if not isinstance(ident, str) or ":" not in ident:
        return None
    head, _, tail = ident.partition(":")
    try:
        path = tuple(int(p) for p in tail.split("."))
    except ValueError:
        return None
    best_parent: tuple[int, Box] | None = None
    sibling: tuple[int, Box] | None = None
    for item in items:
        other = item.get("id")
        box = _usable([item.get(k) for k in ("x", "y", "w", "h")])
        if item is target or box is None or not isinstance(other, str) or ":" not in other:
            continue
        other_head, _, other_tail = other.partition(":")
        try:
            other_path = tuple(int(p) for p in other_tail.split("."))
        except ValueError:
            continue
        if other_head != head:
            continue
        if len(other_path) < len(path) and path[:len(other_path)] == other_path:
            if best_parent is None or len(other_path) > best_parent[0]:
                best_parent = (len(other_path), box)
        elif len(other_path) == len(path) and other_path[:-1] == path[:-1]:
            gap = abs(other_path[-1] - path[-1])
            if sibling is None or gap < sibling[0]:
                sibling = (gap, box)
    if best_parent is not None:
        return "its parent's box", best_parent[1]
    if sibling is not None:
        return "its neighbour's box", sibling[1]
    return None


def _from_helper(entry: _Entry, helper: dict, add_box, mark: list[bool]) -> None:
    """The helper's elements of the active window: password boxes and private fields (window marked,
    own box black), controls whose name matched (own box black). A control with no usable position gets
    the smallest area that can be named, and the case is logged in words and pixels only."""
    elements = helper.get("elements")
    if not isinstance(elements, list):
        return
    items = [item for item in elements if isinstance(item, dict)]

    def black(item: dict, why: str) -> None:
        own = _usable([item.get(k) for k in ("x", "y", "w", "h")])
        if own is not None:
            add_box(own, entry, mask.CONTROL_MARGIN_PX)
            return
        near = _ancestor_or_label(items, item)
        if near is not None:
            case, box = near
        else:
            case, box = "the window's client area", check.client_box(entry.w) or entry.box
        logger.info("privacy: hints: %s without a position: blacked %s, %d x %d px", why, case, box[2], box[3])
        add_box(box, entry, 0)

    for item in items:
        role, name, kind = item.get("role"), item.get("name", ""), item.get("kind")
        if not isinstance(role, str) or not isinstance(name, str):
            continue
        if role == check.PASSWORD_ROLE:
            mark[0] = True
            black(item, "a password box")
        elif kind == "box" and role in check.LABEL_ROLES:
            if check.text_category(name):
                mark[0] = True
                black(item, "a private field")
        elif kind == "control" and check.text_category(name):
            black(item, "a private control")


def _from_tree(tree: Sequence[win.XWindow], active_id: int | None, helper: object,
               monitors: Sequence[Box], own_pid: int, boxes: dict, areas: dict, own: dict) -> None:
    entries = _entries(tree, monitors)

    def add_box(box: Box, entry: _Entry, grow: int = 0) -> None:
        grown = _whole(box[0] - grow, box[1] - grow, box[0] + box[2] + grow, box[1] + box[3] + grow)
        for piece in _cut(grown, entry):
            boxes[piece] = None

    for entry in entries:
        w = entry.w
        if w.pid is not None and w.pid == own_pid:
            old = own.get(w.frame_id)
            own[w.frame_id] = entry.box if old is None else _whole(
                min(old[0], entry.box[0]), min(old[1], entry.box[1]),
                max(old[0] + old[2], entry.box[0] + entry.box[2]), max(old[1] + old[3], entry.box[1] + entry.box[3]))
            continue
        try:
            if not check.checked_kind(w, own_pid) or check.see_through(w) or w.workspace is None:
                continue
            marked = [False]
            title = (w.title or "").strip()
            if title and check.title_category(w.title):
                marked[0] = True
            if w.client_id is not None and w.client_id == active_id and isinstance(helper, dict):
                address = helper.get("address")
                if check.address_category(address if isinstance(address, str) else None):
                    marked[0] = True
                    strip = (entry.box[0], entry.box[1], entry.box[2], min(_strip_px(), entry.box[3]))
                    add_box(strip, entry)
                if check.confirmed(helper, w.pid, w.title, (check.client_box(w), entry.box)):
                    _from_helper(entry, helper, add_box, marked)
            if marked[0]:
                for piece in entry.shown:
                    areas[piece] = None
        except Exception as exc:  # noqa: BLE001 - this window gives no hint; the others still do
            logger.warning("privacy: hints: a window's check failed (%s)", type(exc).__name__)


def build(trees: Sequence[Sequence[win.XWindow] | None], active_id: int | None = None, helper: object = None,
          monitors: Sequence[Box] = (), own_pid: int | None = None) -> Hints:
    """The hints from one or more window lists (e.g. taken before and after the grab: the results are
    merged, so a window that moved or changed its title can only add). A list that is None or can't be read
    adds nothing. Never raises."""
    pid = os.getpid() if own_pid is None else own_pid
    boxes: dict[Box, None] = {}
    areas: dict[Box, None] = {}
    own: dict[int, Box] = {}  # Zov's own windows, whole: the union of the places one window had
    for tree in trees or ():
        if tree is None:
            continue
        try:
            _from_tree(tree, active_id, helper, list(monitors), pid, boxes, areas, own)
        except Exception as exc:  # noqa: BLE001 - a list that can't be handled gives no hints
            logger.warning("privacy: hints: a window list couldn't be used (%s)", type(exc).__name__)
    for box in own.values():
        for piece in _clip_to_monitors(box, list(monitors)):
            boxes[piece] = None
    return Hints(tuple(boxes), tuple(areas))
