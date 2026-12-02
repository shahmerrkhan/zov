"""The window check (plan-privacy §4 step 2): which windows are on screen and what each one may show.

Pure logic over what `acting/windows.py` read from X11 and what the accessibility helper read from the
active window. Local only: nothing here is sent anywhere, and nothing here moves input or focus.

Verdicts:
- CLEAR: checked, nothing private found, its inside was read and confirmed;
- INSIDE_UNREAD: checked by title (and address), but its inside wasn't read or confirmed (OCR decides);
- PRIVATE: something private found, or something that had to be read couldn't be (fail closed);
- UNCHECKED: on screen but not one of the windows Clicky checks (pop-ups, dialogs, menus, the panel,
  Clicky's own, see-through windows not proven opaque): always black.
A window that is PROVEN invisible (InputOnly, not viewable, 0×0 / 1×1, wholly off every monitor) gets
no verdict at all; nothing else makes a window invisible.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from ..acting import windows as win
from ..acting import words
from . import patterns
from .pixels import own_pixels

logger = logging.getLogger(__name__)

CLEAR, INSIDE_UNREAD, PRIVATE, UNCHECKED = "clear", "inside_unread", "private", "unchecked"
OWN_PIXELS, FALLBACK = "own_pixels", "fallback"

# Categories used only in local messages (never sent).
UNREADABLE = words.UNREADABLE
PASSWORD_BOX = "password box"
SECRET_FILE = patterns.SECRET_FILE  # "secret file"
GOVERNMENT = "government"

FRAME_SLACK_PX = 4  # S33: the helper's frame within this of X11's
NORMAL_TYPE = "_NET_WM_WINDOW_TYPE_NORMAL"
DESKTOP_TYPE = "_NET_WM_WINDOW_TYPE_DESKTOP"
SKIP_TASKBAR = "_NET_WM_STATE_SKIP_TASKBAR"
LABEL_ROLES = frozenset({"entry", "combo box", "spin button", "text", "password text"})
PASSWORD_ROLE = "password text"


@dataclass(frozen=True)
class Verdict:
    frame_id: int
    client_id: int | None
    verdict: str
    category: str = ""  # why, for local messages only
    box: tuple[int, int, int, int] | None = None  # frame on the root (title bar included); None: unknown
    desktop: bool = False  # the desktop window (black only where nothing painted covers it, S35)
    see_through: bool = False  # 32-bit or reduced opacity
    hidden_elements: tuple[str, ...] = ()  # helper ids of controls whose names matched (S4)
    hidden_boxes: tuple[tuple[int, int, int, int], ...] = ()  # their boxes on the desktop (Q5): blacked
    app_class: str = ""
    workspace: int | None = None


@dataclass(frozen=True)
class Look:
    """One check of the whole screen. `all_black`: the X11 tree couldn't be read (nothing may show)."""
    verdicts: tuple[Verdict, ...] = ()  # bottom of the stack first
    all_black: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)
    origin: tuple[int, int] = (0, 0)  # the image's top-left on the desktop (for the OCR check)
    deadline: float | None = None  # time.monotonic() by which the OCR check must be done
    own_boxes: tuple[tuple[int, int, int, int], ...] = ()  # Clicky's own windows (x, y, w, h on the desktop); log only


# ---------------------------------------------------------------------------------------------------
# On screen (step 2.1)


def _overlaps(box: tuple[int, int, int, int], monitor: tuple[int, int, int, int]) -> bool:
    x, y, w, h = box
    mx, my, mw, mh = monitor
    return x < mx + mw and mx < x + w and y < my + mh and my < y + h


def proven_invisible(w: win.XWindow, monitors: Sequence[tuple[int, int, int, int]]) -> bool:
    """True only when X11's own facts prove the window can't be seen. Anything unread: not proven."""
    if w.input_only:
        return True
    if w.viewable is False:
        return True
    if w.viewable is None or None in (w.x, w.y, w.width, w.height):
        return False
    if w.width <= 0 or w.height <= 0 or (w.width == 1 and w.height == 1):
        return True
    return bool(monitors) and not any(_overlaps((w.x, w.y, w.width, w.height), m) for m in monitors)


def _box(w: win.XWindow) -> tuple[int, int, int, int] | None:
    if None in (w.x, w.y, w.width, w.height):
        return None
    return (w.x, w.y, w.width, w.height)


def client_box(w: win.XWindow) -> tuple[int, int, int, int] | None:
    """The app window's area: the frame minus _NET_FRAME_EXTENTS (the frame itself when unmanaged)."""
    box = _box(w)
    if box is None:
        return None
    left, right, top, bottom = w.extents or (0, 0, 0, 0)
    return (box[0] + left, box[1] + top, box[2] - left - right, box[3] - top - bottom)


def see_through(w: win.XWindow) -> bool:
    return (w.depth or 0) >= 32 or (w.opacity is not None and w.opacity < win.FULL_OPACITY)


def checked_kind(w: win.XWindow, own_pid: int) -> bool:
    """One of the windows Clicky checks: a managed, normal app window on the taskbar, not Clicky's."""
    if w.override or w.client_id is None:
        return False
    if w.types and NORMAL_TYPE not in w.types:
        return False
    if SKIP_TASKBAR in w.states:
        return False
    return w.pid != own_pid


# ---------------------------------------------------------------------------------------------------
# Text checks (steps 2.2, 2.3, 2.5–2.9)


def text_category(*texts: str) -> str:
    """The category of the first word-list or pattern hit in these texts, or "" when clean. A word
    list that can't be read gives UNREADABLE (fail closed)."""
    hits = words.privacy_hits(*texts)
    if hits:
        return hits[0][0]
    for text in texts:
        found = patterns.find(text or "")
        if found:
            return found[0].kind
    return ""


def title_category(title: str | None) -> str:
    """Why this title makes its window private, or "". Empty or unreadable → UNREADABLE (U4)."""
    if title is None or not title.strip():
        return UNREADABLE
    return text_category(title)


_URL_WORDS = re.compile(r"[^\w]+", re.UNICODE)


def address_category(address: str | None) -> str:
    """Why this web address makes its window private, or "". Unreadable alone doesn't flag (S3)."""
    if not address or not address.strip():
        return ""
    text = address.strip()
    rest = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text, flags=re.IGNORECASE)
    host = re.split(r"[/?#]", rest, maxsplit=1)[0].split("@")[-1].split(":")[0].lower().rstrip(".")
    if host.rsplit(".", 1)[-1] == "gov":
        return GOVERNMENT
    spaced = _URL_WORDS.sub(" ", rest).strip()
    return text_category(spaced, text)


def clean_box_text(text: str) -> tuple[str, bool]:
    """(the text to pass on, whether anything was hidden). A word-list hit hides the whole text; a
    pattern hit hides only the match. The strong-hit rule comes with OCR (B6b)."""
    if not text:
        return text, False
    if words.privacy_hits(text):
        return patterns.HIDDEN, True
    hidden = patterns.hide(text)
    return hidden, hidden != text


# ---------------------------------------------------------------------------------------------------
# Inside readability (step 2.10)


def _frame_close(a: object, b: tuple[int, int, int, int] | None) -> bool:
    if b is None or not isinstance(a, (list, tuple)) or len(a) != 4:
        return False
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in a):
        return False
    return all(abs(int(p) - int(q)) <= FRAME_SLACK_PX for p, q in zip(a, b))


def confirmed(helper: object, pid: int | None, title: str | None,
              boxes: Sequence[tuple[int, int, int, int] | None]) -> bool:
    """The helper read exactly this window (S33): it answered and finished its walk, same pid, the same
    title after trimming (both non-empty), and its frame within 4 px of one of X11's rectangles for the
    window: the app area or the whole frame (GTK apps report the frame, Firefox the app area; the
    user's call after the B2 Xephyr run). Anything missing → False."""
    if not isinstance(helper, dict) or helper.get("ok") is not True or helper.get("complete") is not True:
        return False
    helper_pid = helper.get("pid")
    if pid is None or not isinstance(helper_pid, int) or isinstance(helper_pid, bool) or helper_pid != pid:
        return False
    helper_title = helper.get("window")
    if not isinstance(helper_title, str) or title is None:
        return False
    a, b = helper_title.strip(), title.strip()
    if not a or not b or a != b:
        return False
    return any(_frame_close(helper.get("frame"), box) for box in boxes)


def _element_box(item: dict) -> tuple[int, int, int, int] | None:
    """The element's (x, y, w, h) on the desktop as the helper reported it, or None when unusable."""
    values = [item.get(k) for k in ("x", "y", "w", "h")]
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return None
    if values[2] <= 0 or values[3] <= 0:
        return None
    return (values[0], values[1], values[2], values[3])


def inside_findings(helper: dict) -> tuple[str, tuple[str, ...], tuple[tuple[int, int, int, int], ...]]:
    """(why the window is private or "", ids of controls to hide, their boxes) from the helper's
    elements and address. A password box or a matching box label → private; a matching control name
    hides only that control (its box is blacked, Q5). A matching control without a usable box makes
    the window private (fail closed)."""
    hidden: list[str] = []
    boxes: list[tuple[int, int, int, int]] = []
    elements = helper.get("elements")
    if not isinstance(elements, list):
        return UNREADABLE, (), ()
    for item in elements:
        if not isinstance(item, dict):
            return UNREADABLE, (), ()
        role, name, kind = item.get("role"), item.get("name", ""), item.get("kind")
        if not isinstance(role, str) or not isinstance(name, str):
            return UNREADABLE, (), ()
        if role == PASSWORD_ROLE:
            return PASSWORD_BOX, (), ()
        if kind == "box" and role in LABEL_ROLES:
            category = text_category(name)
            if category:
                return category, (), ()
        elif kind == "control" and text_category(name):
            box = _element_box(item)
            if box is None:  # it can't be blacked: the whole window (fail closed)
                return UNREADABLE, (), ()
            boxes.append(box)
            if isinstance(item.get("id"), str):
                hidden.append(item["id"])
    address = helper.get("address")
    category = address_category(address if isinstance(address, str) else None)
    if category:
        return category, (), ()
    return "", tuple(hidden), tuple(boxes)


# ---------------------------------------------------------------------------------------------------
# The check


def check_window(w: win.XWindow, own_pid: int, active_id: int | None, helper: object,
                 opaque_proven: bool, desktop_ok: bool = False) -> Verdict:
    """The verdict for one on-screen window (not proven invisible). `desktop_ok`: this is the
    bottom-most on-screen window, the only one that may count as the desktop (any other window
    claiming the desktop type is unchecked: black)."""
    base = {"frame_id": w.frame_id, "client_id": w.client_id, "box": _box(w), "app_class": w.app_class,
            "workspace": w.workspace, "see_through": see_through(w)}
    if not w.readable or base["box"] is None or w.viewable is None:
        return Verdict(verdict=PRIVATE, category=UNREADABLE, **base)
    if DESKTOP_TYPE in w.types and not w.override and desktop_ok:
        return Verdict(verdict=UNCHECKED, desktop=True, **base)
    if not checked_kind(w, own_pid):
        return Verdict(verdict=UNCHECKED, **base)
    if base["see_through"] and not opaque_proven:
        return Verdict(verdict=UNCHECKED, **base)
    if w.workspace is None:
        return Verdict(verdict=PRIVATE, category=UNREADABLE, **base)
    category = title_category(w.title)
    if category:
        return Verdict(verdict=PRIVATE, category=category, **base)
    if w.client_id is None or w.client_id != active_id or not confirmed(helper, w.pid, w.title, (client_box(w), _box(w))):
        if w.client_id == active_id and isinstance(helper, dict):  # the address still counts, read or not
            category = address_category(helper.get("address") if isinstance(helper.get("address"), str) else None)
            if category:
                return Verdict(verdict=PRIVATE, category=category, **base)
        return Verdict(verdict=INSIDE_UNREAD, **base)
    category, hidden, boxes = inside_findings(helper)
    if category:
        return Verdict(verdict=PRIVATE, category=category, **base)
    return Verdict(verdict=CLEAR, hidden_elements=hidden, hidden_boxes=boxes, **base)


def check(tree: Sequence[win.XWindow] | None, monitors: Sequence[tuple[int, int, int, int]],
          active_id: int | None = None, helper: object = None, opaque_proven: bool = False,
          own_pid: int | None = None) -> Look:
    """Every on-screen window's verdict, bottom of the stack first. X11 tree unreadable → all black.
    `active_id` is the active app window (client id); `helper` the accessibility helper's `elements`
    answer for it; `opaque_proven` true on the own-pixels path or with no compositor running."""
    if tree is None:
        return Look(all_black=True, notes=("the window list can't be read",))
    pid = os.getpid() if own_pid is None else own_pid
    verdicts = []
    bottom = True  # the bottom-most on-screen window: the only one that may be the desktop
    for w in tree:
        try:
            if proven_invisible(w, monitors):
                continue
            desktop_ok, bottom = bottom, False
            verdicts.append(check_window(w, pid, active_id, helper, opaque_proven, desktop_ok))
        except Exception as exc:  # noqa: BLE001 - the check itself failed: fail closed
            bottom = False
            # the class name only: a message or traceback could hold a window title
            logger.warning("privacy: window check failed (%s): counts as private", type(exc).__name__)
            verdicts.append(Verdict(w.frame_id, w.client_id, PRIVATE, UNREADABLE, _box(w)))
    return Look(tuple(verdicts))


# ---------------------------------------------------------------------------------------------------
# Which mask path (step 3, S58)


@dataclass(frozen=True)
class CompositorRead:
    owner: int | None
    named: frozenset[int]  # frames whose pixmap could be named
    asked: frozenset[int]  # frames it tried


def read_compositor(disp, frames: Sequence[win.XWindow],
                    owner: Callable = win.compositor_owner, pixels: Callable = own_pixels) -> CompositorRead | None:
    """The compositor owner and which of these frames' pixmaps can be named, or None on any X error."""
    try:
        who = owner(disp)
        named = set()
        if who is not None:
            for w in frames:
                try:
                    pixels(disp, w.frame_id, w.width, w.height, name_only=True)
                    named.add(w.frame_id)
                except Exception:  # noqa: BLE001 - not redirected: doubt
                    logger.debug("privacy: a window's pixmap can't be named")
        return CompositorRead(who, frozenset(named), frozenset(w.frame_id for w in frames))
    except Exception:  # noqa: BLE001 - an X error: doubt
        return None


def choose_path(before: CompositorRead | None, after: CompositorRead | None) -> tuple[str, bool]:
    """(OWN_PIXELS or FALLBACK, opaque proven). Own pixels only when the same compositor owned the
    screen before and after and every painted window's pixmap could be named both times. No
    compositor at all (both reads say none) → fallback, opaque proven (X draws every window opaque).
    Any doubt → fallback, not proven."""
    if before is None or after is None:
        return FALLBACK, False
    if before.owner is None and after.owner is None:
        return FALLBACK, True
    if before.owner is None or before.owner != after.owner:
        return FALLBACK, False
    if before.named != before.asked or after.named != after.asked or before.asked != after.asked:
        return FALLBACK, False
    return OWN_PIXELS, True


def read_own_pixels(disp, frames: Sequence[win.XWindow], owner: Callable = win.compositor_owner,
                    pixels: Callable = own_pixels) -> dict[int, object] | None:
    """Each frame's own pixels, read only from that window's pixmap, with the compositor proven before
    and after; None on any doubt (the look is redone on the fallback path, never a mix)."""
    before = read_compositor(disp, frames, owner, pixels)
    try:
        images = {w.frame_id: pixels(disp, w.frame_id, w.width, w.height) for w in frames}
    except Exception:  # noqa: BLE001 - an X error mid-look: doubt
        return None
    after = read_compositor(disp, frames, owner, pixels)
    path, _ = choose_path(before, after)
    if path != OWN_PIXELS or any(img is None for img in images.values()):
        return None
    return images
