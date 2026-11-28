"""One look at the screen (plan-privacy §4 steps 1–4): grab, check every window, mask, OCR check.

The only caller of the raw grab (`screen/capture.py raw_grab`). Every screenshot Clicky may send is
made here, from one fresh look taken for that request:
1. the X11 tree, the compositor owner and the active window are read, and the accessibility helper
   reads the active window (`check.check` turns that into one verdict per on-screen window);
2. pixels: under a proven compositor each painted window's own pixels (check.read_own_pixels), else
   one full-size screen grab; never shrunk here;
3. the mask (`mask.py`): private and unchecked windows black;
4. the race check: the tree is read again after the pixels; any change → one retake; a second change →
   the whole image black and a note;
5. the OCR check on the full-size masked image (`OCR_CHECK`). Until B6b it is a stub that always
   reports a runtime failure, so no screenshot leaves (N2): the look's pixels are kept local only.

The result (`Shot`) hands out only gate types: `ClearedPixels` and, when the OCR check passed,
encoded `ClearedImage`s cut from that same look (`screens`, `region`, `crop`). The raw grab is never
encoded, stored, logged or sent. Nothing here logs titles or screen text.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from PIL import Image

from ..acting import windows as win
from ..screen.capture import CapturedScreen, raw_grab
from ..screen.monitors import MonitorInfo, enumerate_monitors
from . import check, gate, mask

logger = logging.getLogger(__name__)

LOOK_LIMIT_S = 8.0  # one whole look (S45)
HELPER_LIMIT_S = 3.0  # the accessibility read of the active window (its own walk stops at 2.5 s)

NOTE_HIDDEN = "Part of the screen was hidden (private)."
NOTE_NOT_CHECKED = "Clicky couldn't check the screen for private text, so no screenshot was sent."
NOTE_RACE = "The screen kept changing while Clicky looked, so it was blacked out."
NOTE_NO_TREE = "The window list couldn't be read, so the screen was blacked out."


@dataclass(frozen=True)
class OcrResult:
    ok: bool  # the masked image was checked and may be sent
    why: str = ""  # local log only (never sent)


def ocr_stub(image: Image.Image, look: check.Look) -> OcrResult:
    """Until OCR is built (B6b): a runtime failure every time, so no screenshot leaves (N2)."""
    return OcrResult(False, "OCR isn't built yet")


# The OCR step. A module constant that only tests replace (like S56): production always uses this.
OCR_CHECK: Callable[[Image.Image, check.Look], OcrResult] = ocr_stub


# ---------------------------------------------------------------------------------------------------
# Where the look reads from (real X11 and screen by default; tests hand in fakes)


async def _helper_for(pid: int) -> object:
    from ..writing.typer import atspi

    return await atspi("elements", pid)


def _open_display():
    from Xlib import display

    return display.Display()


@dataclass
class Sources:
    """Late-bound defaults (the module functions are looked up at each call)."""

    monitors: Callable[[], list[MonitorInfo]] = lambda: enumerate_monitors()
    open_display: Callable[[], object] = lambda: _open_display()
    tree: Callable[[object], Sequence[win.XWindow] | None] = lambda disp: win.x_tree(disp)
    owner: Callable[[object], int | None] = lambda disp: win.compositor_owner(disp)
    active: Callable[[], int | None] = lambda: win.active_window_id()
    helper: Callable[[int], Awaitable[object]] = lambda pid: _helper_for(pid)
    grab: Callable[[int, int, int, int], Image.Image] = lambda x, y, w, h: raw_grab(x, y, w, h)
    # (disp, frame_id, w, h, name_only=False) -> that window's own RGB pixels
    pixels: Callable = lambda *a, **k: win.own_pixels(*a, **k)


# ---------------------------------------------------------------------------------------------------
# The result


@dataclass
class Shot:
    """One masked look at the whole desktop. `pixels.sendable` is False when no image may leave."""

    pixels: gate.ClearedPixels
    monitors: list[MonitorInfo]
    look: check.Look
    path: str
    notes: tuple[str, ...] = ()
    hidden: bool = False
    seconds: float = 0.0
    ocr_why: str = ""
    retakes: int = 0

    @property
    def sendable(self) -> bool:
        return self.pixels.sendable

    def note(self) -> str:
        """The bubble's one line about this look ("" when nothing to say)."""
        return " ".join(self.notes)

    def crop(self, box: tuple[int, int, int, int]) -> gate.ClearedPixels:
        return gate.crop(self.pixels, box)

    def screens(self, primary_index: int | None = None, jpeg_quality: int = 75,
                max_long_side: int = 1600) -> list[CapturedScreen]:
        """Every monitor as an encoded cleared image, or [] when this look may not be sent."""
        out = []
        for monitor in self.monitors:
            data = gate.encode(self.crop((monitor.x, monitor.y, monitor.width, monitor.height)),
                               jpeg_quality, max_long_side)
            if data is None:
                return []
            out.append(CapturedScreen(monitor, data, data.width, data.height, monitor.index == primary_index))
        return out

    def region(self, x: int, y: int, width: int, height: int, jpeg_quality: int = 80,
               max_long_side: int = 1600) -> CapturedScreen | None:
        """A region of this same look as an encoded cleared image, or None when it may not be sent."""
        width, height = max(1, int(width)), max(1, int(height))
        data = gate.encode(self.crop((int(x), int(y), width, height)), jpeg_quality, max_long_side)
        if data is None:
            return None
        return CapturedScreen(MonitorInfo(1, int(x), int(y), width, height), data, data.width, data.height,
                              is_primary_focus=True, is_user_region=True)

    def local_image(self) -> Image.Image:
        """The masked full-size image, for local checks only (tests, the by-hand Xephyr check). Never
        sent: a PIL image is not a ClearedImage."""
        return self.pixels.local_copy()


# ---------------------------------------------------------------------------------------------------
# The look


def _desktop_box(monitors: Sequence[MonitorInfo]) -> tuple[int, int, int, int]:
    left = min(m.x for m in monitors)
    top = min(m.y for m in monitors)
    right = max(m.x + m.width for m in monitors)
    bottom = max(m.y + m.height for m in monitors)
    return left, top, right - left, bottom - top


def fingerprint(tree: Sequence[win.XWindow] | None) -> tuple | None:
    """What the race check compares: every window, its stacking place, map state, position, size,
    title and workspace."""
    if tree is None:
        return None
    return tuple((w.frame_id, w.client_id, w.viewable, w.x, w.y, w.width, w.height, w.title, w.workspace,
                  w.override, w.readable) for w in tree)


@dataclass
class _Read:
    tree: Sequence[win.XWindow] | None
    owner: int | None
    owner_known: bool
    active: int | None


def _read_x(src: Sources, disp) -> _Read:
    tree = src.tree(disp)
    try:
        owner, known = src.owner(disp), True
    except Exception:  # noqa: BLE001 - can't tell: no own-pixels path, not proven opaque
        owner, known = None, False
    try:
        active = src.active()
    except Exception:  # noqa: BLE001 - no active window: nothing is confirmed
        active = None
    return _Read(tree, owner, known, active)


def _pid_of(tree: Sequence[win.XWindow] | None, active: int | None) -> int | None:
    if tree is None or active is None:
        return None
    return next((w.pid for w in tree if w.client_id == active), None)


def _paint(src: Sources, disp, before: _Read, helper: object, monitors: list[tuple[int, int, int, int]],
           origin: tuple[int, int], size: tuple[int, int]) -> tuple[check.Look, Image.Image, str, _Read]:
    """(the look, the masked image, the path, the read after the pixels)."""
    tree = before.tree
    if tree is not None and before.owner_known and before.owner is not None:
        candidate = check.check(tree, monitors, before.active, helper, opaque_proven=True)
        frames = {w.frame_id: w for w in tree}
        want = [frames[v.frame_id] for v in mask.painted(candidate) if v.frame_id in frames]
        images = check.read_own_pixels(disp, want, lambda d: src.owner(d), src.pixels)
        if images is not None:
            masked = mask.own_pixels(size, origin, candidate, images)
            if masked is not None:
                after = _read_x(src, disp)
                if after.owner_known and after.owner == before.owner:
                    return candidate, masked, check.OWN_PIXELS, after
        logger.info("privacy: own-pixels path in doubt: this look uses the screen grab")
    grabbed = src.grab(origin[0], origin[1], size[0], size[1])
    after = _read_x(src, disp)
    proven = before.owner_known and after.owner_known and before.owner is None and after.owner is None
    look = check.check(tree, monitors, before.active, helper, opaque_proven=proven)
    return look, mask.fallback(grabbed, origin, look), check.FALLBACK, after


NOTE_TOO_SLOW = "Looking at the screen took too long, so no screenshot was sent."


async def look(sources: Sources | None = None, limit_s: float = LOOK_LIMIT_S) -> Shot:
    """A fresh masked look at the whole desktop, taken for one request. A look that runs past the
    look time limit sends nothing: the result is black and not sendable."""
    src = sources or Sources()
    started = time.monotonic()
    monitors = await asyncio.to_thread(src.monitors)
    if not monitors:
        raise RuntimeError("no monitors")
    try:
        return await asyncio.wait_for(_look(src, monitors, started), limit_s)
    except TimeoutError:
        logger.warning("privacy: the look ran past %.1f s: nothing is sent", limit_s)
        box = _desktop_box(monitors)
        black = Image.new("RGB", (box[2], box[3]), mask.BLACK)
        return Shot(gate.from_mask(black, (box[0], box[1]), False), list(monitors), check.Look(all_black=True),
                    check.FALLBACK, (NOTE_TOO_SLOW,), True, time.monotonic() - started, "look time limit")


async def _look(src: Sources, monitors: list[MonitorInfo], started: float) -> Shot:
    box = _desktop_box(monitors)
    origin, size = (box[0], box[1]), (box[2], box[3])
    boxes = [(m.x, m.y, m.width, m.height) for m in monitors]
    disp = await asyncio.to_thread(src.open_display)
    retakes, notes = 0, []
    try:
        while True:
            before = await asyncio.to_thread(_read_x, src, disp)
            helper: object = None
            pid = _pid_of(before.tree, before.active)
            if pid is not None:
                try:
                    helper = await asyncio.wait_for(src.helper(pid), HELPER_LIMIT_S)
                except Exception:  # noqa: BLE001 - not read: the active window stays inside_unread
                    helper = None
            the_look, image, path, after = await asyncio.to_thread(_paint, src, disp, before, helper, boxes,
                                                                   origin, size)
            if fingerprint(before.tree) == fingerprint(after.tree) and before.active == after.active:
                break
            if retakes >= 1:
                logger.info("privacy: the windows changed twice during the look: all black")
                the_look = check.Look(all_black=True, notes=("the windows kept changing",))
                image = Image.new("RGB", size, mask.BLACK)
                notes.append(NOTE_RACE)
                break
            retakes += 1
            logger.info("privacy: the windows changed during the look: one retake")
    finally:
        closer = getattr(disp, "close", None)
        if closer is not None:
            try:
                await asyncio.to_thread(closer)
            except Exception:  # noqa: BLE001 - closing is best effort
                logger.debug("privacy: the X display didn't close cleanly")
    if the_look.all_black and before.tree is None:
        notes.append(NOTE_NO_TREE)
    hidden = mask.anything_hidden(the_look)
    if hidden and NOTE_RACE not in notes and NOTE_NO_TREE not in notes:
        notes.append(NOTE_HIDDEN)
    try:
        ocr = OCR_CHECK(image, the_look)
    except Exception:  # noqa: BLE001 - an OCR failure: no screenshot leaves (N2)
        ocr = OcrResult(False, "the OCR check raised")
    if not ocr.ok:
        notes.append(NOTE_NOT_CHECKED)
    seconds = time.monotonic() - started
    logger.info("privacy: look: %d window(s), path %s, %d retake(s), %s, %.2f s", len(the_look.verdicts), path,
                retakes, "sendable" if ocr.ok else "not sendable", seconds)
    return Shot(gate.from_mask(image, origin, ocr.ok), list(monitors), the_look, path, tuple(notes), hidden,
                seconds, ocr.why, retakes)


# ---------------------------------------------------------------------------------------------------
# What the modes call (from a worker thread: `await asyncio.to_thread(cleared_screens, ...)`). Each call
# takes its own fresh look; nothing is reused between requests (S50).


class Screens(list):
    """Encoded cleared screens (empty when this look may not be sent), with the look's bubble note."""

    note: str = ""


@dataclass(frozen=True)
class Withheld:
    """No image may leave for this request (N2, look time limit). Falsy; `note` says why."""

    note: str

    def __bool__(self) -> bool:
        return False


def _fresh() -> Shot:
    return asyncio.run(look())


def cleared_screens(primary_index: int | None = None, jpeg_quality: int = 75, max_long_side: int = 1600) -> Screens:
    """Every monitor from a fresh masked look, encoded (Vision, voice search, Write's whole-screen shot)."""
    shot = _fresh()
    out = Screens(shot.screens(primary_index, jpeg_quality, max_long_side))
    out.note = shot.note()
    return out


def cleared_region(x: int, y: int, width: int, height: int, jpeg_quality: int = 80,
                   max_long_side: int = 1600) -> CapturedScreen | Withheld:
    """A region (Vision's area select, Write's window shot) cut from a fresh masked look."""
    shot = _fresh()
    region = shot.region(x, y, width, height, jpeg_quality, max_long_side)
    if region is None:
        return Withheld(shot.note())
    region.note = shot.note()
    return region


CLOSEUP_QUALITY = 85


def cleared_closeup(box: tuple[int, int, int, int], spot: tuple[int, int]) -> gate.ClearedImage | None:
    """The close-up around `spot` (desktop pixels) cut from a fresh masked look, ringed with Clicky's own
    mark, encoded; None when it may not be sent (the caller then doesn't click)."""
    shot = _fresh()
    pixels = shot.crop(box)
    ringed = gate.mark(pixels, gate.RING, x=spot[0] - box[0], y=spot[1] - box[1])
    return gate.encode(ringed, CLOSEUP_QUALITY)


# ---------------------------------------------------------------------------------------------------
# Write's working window (plan-privacy §4 "What each mode does": N4, D2, D5)


@dataclass(frozen=True)
class TargetCheck:
    """What Write may do in its target window. `verdict`: the window check's (private, inside_unread,
    clear or unchecked); `category` (local messages only); `sendable`: a fresh look's OCR check passed,
    so a screenshot may leave."""

    verdict: str
    category: str = ""
    sendable: bool = False

    @property
    def private(self) -> bool:
        return self.verdict == check.PRIVATE

    @property
    def may_type(self) -> bool:
        """D2: a window whose inside couldn't be read (or checked) gets typing only after a clean OCR
        look; D5: a window confirmed through accessibility may get typing without one."""
        if self.verdict == check.CLEAR:
            return True
        return self.verdict == check.INSIDE_UNREAD and self.sendable


async def check_target(window_id: int | None, pid: int | None, sources: Sources | None = None) -> TargetCheck:
    """The verdict for Write's target window, read for that window itself (its own accessibility walk,
    confirmed exactly: step 2.10), and whether a fresh look may be sent. A window that can't be found
    or read counts as private (U4)."""
    import os

    src = sources or Sources()
    if window_id is None:
        return TargetCheck(check.PRIVATE, check.UNREADABLE)
    disp = await asyncio.to_thread(src.open_display)
    try:
        tree = await asyncio.to_thread(src.tree, disp)
    finally:
        closer = getattr(disp, "close", None)
        if closer is not None:
            try:
                await asyncio.to_thread(closer)
            except Exception:  # noqa: BLE001 - closing is best effort
                logger.debug("privacy: the X display didn't close cleanly")
    window = next((w for w in tree or () if w.client_id == window_id), None)
    if window is None:
        return TargetCheck(check.PRIVATE, check.UNREADABLE)
    helper: object = None
    if pid is not None:
        try:
            helper = await asyncio.wait_for(src.helper(pid), HELPER_LIMIT_S)
        except Exception:  # noqa: BLE001 - not read: the inside stays unread
            helper = None
    try:
        verdict = check.check_window(window, os.getpid(), window_id, helper, opaque_proven=True)
    except Exception:  # the check failed: private (fail closed)
        logger.warning("privacy: the target window's check failed: counts as private", exc_info=True)
        return TargetCheck(check.PRIVATE, check.UNREADABLE)
    if verdict.verdict == check.PRIVATE:
        return TargetCheck(check.PRIVATE, verdict.category)
    shot = await look(src)
    return TargetCheck(verdict.verdict, verdict.category, shot.sendable)
