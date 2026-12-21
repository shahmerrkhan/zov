"""One look at the screen (plan-privacy §4 steps 1–4): grab, check every window, mask, OCR check.

The only caller of the raw grab (`screen/capture.py raw_grab`). Every screenshot Clicky may send is
made here, from one fresh look taken for that request:
1. the X11 tree, the compositor owner and the active window are read, and the accessibility helper
   reads the active window (`check.check` turns that into one verdict per on-screen window);
2. pixels: under a proven compositor each painted window's own pixels (check.read_own_pixels), else
   one full-size screen grab; never shrunk here;
3. the mask (`mask.py`): private and unchecked windows black;
4. the race check: the tree is read again after the pixels; any change (`fingerprint`: place, map
   state, geometry, title, workspace, depth, opacity, types, states, frame extents, pid, app class) →
   one retake; a second change → the whole image black and a note;
5. the OCR check on the full-size masked image (`OCR_CHECK`, privacy/ocr.py): it blacks what it finds
   and turns a window private; when it fails, nothing may be sent (N2).

The whole look, OCR included, holds `LOOK_LIMIT_S`, the backstop (S45, B3R R4). The OCR ends half a second
before it and blacks only the cells it didn't finish; the rest is sent. This limit itself only fires when a
step other than the OCR is stuck: every blocking step runs on its own
daemon thread, so the limit fires while any step runs, and a step it cuts off is left behind (it never
holds up the look's end, nor `asyncio.run`'s exit). A look past its limit, cut off or finishing late,
sends nothing: the result is black, not sendable, with the too-slow note. When the limit cuts the OCR
check off, `OCR_STOP` is called (the runner kills its tesseract there, S29).

The result (`Shot`) hands out only gate types: `ClearedPixels` and, when the OCR check passed,
encoded `ClearedImage`s cut from that same look (`screens`, `region`, `crop`). The raw grab is never
encoded, stored, logged or sent. Nothing here logs titles or screen text.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
import os
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from PIL import Image

from ..acting import windows as win
from ..config import settings
from ..screen.capture import CapturedScreen, raw_grab
from ..screen.monitors import MonitorInfo, enumerate_monitors
from . import check, gate, hints, mask, ocr, unsure
from . import pixels as window_pixels

logger = logging.getLogger(__name__)

LOOK_LIMIT_S = settings.ocr_backstop_s  # one whole look: the backstop (config.ocr_backstop_s, 15 s)
HELPER_LIMIT_S = 3.0  # the accessibility read of the active window (its own walk stops at 2.5 s)

NOTE_HIDDEN = "Part of the screen was hidden (private)."
NOTE_UNCLEAR = "Some small or faint text was hidden while Zov checks it."
NOTE_NOT_CHECKED = "Zov couldn't check the screen for private text, so no screenshot was sent."
NOTE_RACE = "The screen kept changing while Zov looked, so it was blacked out."
NOTE_NO_TREE = "The window list couldn't be read, so the screen was blacked out."


@dataclass(frozen=True)
class OcrResult:
    ok: bool  # the masked image was checked and may be sent
    why: str = ""  # local log only (never sent)
    image: Image.Image | None = None  # with the check's blackouts (None: unchanged)
    private: dict[int, str] = field(default_factory=dict)  # frame id → why it turned out private
    unseen: frozenset[int] = frozenset()  # unread-inside windows with nothing visible to check
    spots: int = 0  # blackout boxes the OCR check painted (for the log line only)
    unclear: bool = False  # something was blacked because the text wasn't clear enough to be sure
    other_hidden: bool = False  # something was blacked for another reason
    asks: tuple = field(default=(), repr=False)  # unsure spots the user may be asked about (ocr.Screen.asks)


def ocr_check(image: Image.Image, look: check.Look) -> OcrResult:
    try:
        found = ocr.check_screen(image, look)
    except ocr.OcrError as exc:  # its message never holds screen text
        logger.warning("privacy: the OCR check failed: %s", exc)
        return OcrResult(False, str(exc))
    return OcrResult(True, image=found.image if found.blacked else None, private=found.private,
                     unseen=found.unseen, spots=found.spots, unclear=found.unclear, other_hidden=found.other,
                     asks=found.asks)


# The OCR step and its stop. Module constants that only tests replace (like S56): production always uses
# these. `OCR_STOP` is called (once, from the look's loop) when the look time limit cuts a running OCR check
# off: it kills the tesseract (S29), returns at once and never raises.
OCR_CHECK: Callable[[Image.Image, check.Look], OcrResult] = ocr_check
OCR_STOP: Callable[[], None] = ocr.stop
BLACK_GREY_MAX = 8  # a pixel this dark (grey 0-8) counts as black in the log's share
BLACK_MAP_STEP = 8  # the log's black map is this many times smaller than the image
OCR_SPARE_S = 0.5  # OCR ends this long before the look's limit, leaving time to black what it didn't reach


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
    pixels: Callable = lambda *a, **k: window_pixels.own_pixels(*a, **k)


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
    opaque_proven: bool = False  # the look's own proof: the own-pixels path, or no compositor at all
    raw_digest: bytes | None = field(default=None, repr=False)  # of the raw pixels masked (SP9 seam)
    boxes: tuple | None = field(default=None, repr=False)  # the target window's box list (record_boxes)
    unseen: frozenset[int] = frozenset()  # unread-inside windows the OCR check had no pixel of
    # One-picture look only: where strong findings were blacked (desktop pixels). LOCAL ONLY, for the typing
    # check: never in a prompt, a payload, a note, a reason or a log (a count at most), never in the repr.
    strong_boxes: tuple = field(default=(), repr=False, compare=False)
    black_map: tuple[bytes, int, int] | None = field(default=None, repr=False)  # 1/8-size black map; log only
    box_counts: tuple[int, int, int] = (0, 0, 0)  # blackout boxes: (windows, controls, OCR); log only

    @property
    def sendable(self) -> bool:
        return self.pixels.sendable

    def record_boxes(self, boxes: Sequence) -> None:
        """The target window's box list when this look was taken (once; SP9's reuse rule, Q3)."""
        if self.boxes is None:
            self.boxes = tuple(boxes)

    def still_valid(self, new_capture: object, boxes: Sequence) -> bool:
        """SP9 seam (Q3, unused yet): may this look stand for a new one? Only when a new raw capture's
        pixels and the target window's box list match this look's exactly. A cut-off, late or
        race-blacked look, or no recorded box list → False."""
        if self.raw_digest is None or self.boxes is None:
            return False
        try:
            return raw_digest(new_capture) == self.raw_digest and tuple(boxes) == self.boxes
        except Exception:  # noqa: BLE001 - can't tell: a new look
            return False

    def note(self) -> str:
        """The bubble's one line about this look ("" when nothing to say)."""
        return " ".join(self.notes)

    def crop(self, box: tuple[int, int, int, int]) -> gate.ClearedPixels:
        return gate.crop(self.pixels, box)

    def _log_sent(self, box: tuple[int, int, int, int], data: gate.ClearedImage) -> None:
        """One log line per image that leaves: the share of near-black pixels, the number of blackout boxes
        (windows, controls, OCR spots) and the sent size. Numbers only: no image data, no screen text,
        nothing saved. Any error is swallowed: this can never stop a send."""
        try:
            if self.black_map is None:
                return
            x, y, w, h = (int(v) for v in box)
            ox, oy = self.pixels.origin
            f = BLACK_MAP_STEP
            raw, mw, mh = self.black_map
            left, top = (x - ox) // f, (y - oy) // f
            part = Image.frombytes("L", (mw, mh), raw).crop(
                (left, top, (x - ox + max(1, w)) // f + 1, (y - oy + max(1, h)) // f + 1))
            share = 100.0 * sum(part.getdata()) / (255.0 * max(1, part.width * part.height))
            windows, controls, spots = self.box_counts
            logger.info("privacy: sent image: black %.1f%%, %d box(es) (%d window, %d control, %d OCR), "
                        "%dx%d", share, windows + controls + spots, windows, controls, spots,
                        data.width, data.height)
        except Exception as exc:  # noqa: BLE001 - a diagnostic never stops a send
            logger.debug("privacy: the sent-image log line failed: %s", type(exc).__name__)

    def screens(self, primary_index: int | None = None, jpeg_quality: int = 75,
                max_long_side: int = 1600) -> list[CapturedScreen]:
        """Every monitor as an encoded cleared image, or [] when this look may not be sent."""
        out = []
        for monitor in self.monitors:
            data = gate.encode(self.crop((monitor.x, monitor.y, monitor.width, monitor.height)),
                               jpeg_quality, max_long_side)
            if data is None:
                return []
            self._log_sent((monitor.x, monitor.y, monitor.width, monitor.height), data)
            out.append(CapturedScreen(monitor, data, data.width, data.height, monitor.index == primary_index))
        return out

    def region(self, x: int, y: int, width: int, height: int, jpeg_quality: int = 80,
               max_long_side: int = 1600) -> CapturedScreen | None:
        """A region of this same look as an encoded cleared image, or None when it may not be sent."""
        width, height = max(1, int(width)), max(1, int(height))
        data = gate.encode(self.crop((int(x), int(y), width, height)), jpeg_quality, max_long_side)
        if data is None:
            return None
        self._log_sent((int(x), int(y), width, height), data)
        return CapturedScreen(MonitorInfo(1, int(x), int(y), width, height), data, data.width, data.height,
                              is_primary_focus=True, is_user_region=True)

    def cut_screens(self, primary_index: int | None = None, jpeg_quality: int = 75,
                    max_long_side: int = 1600) -> Screens:
        """Every monitor of this look, encoded, with the look's bubble note ([] when not sendable)."""
        out = Screens(self.screens(primary_index, jpeg_quality, max_long_side))
        out.note = self.note()
        if out:
            offers = gate.offers(self.pixels, [(m.x, m.y, m.width, m.height) for m in self.monitors])
            if offers:
                out.offers = offers
                out.approve = lambda chosen: self._uncovered(chosen).cut_screens(primary_index, jpeg_quality,
                                                                                 max_long_side)
        return out

    def cut_region(self, x: int, y: int, width: int, height: int, jpeg_quality: int = 80,
                   max_long_side: int = 1600) -> CapturedScreen | Withheld:
        """A region of this look, encoded, with the look's note; Withheld when it may not be sent."""
        region = self.region(x, y, width, height, jpeg_quality, max_long_side)
        if region is None:
            return Withheld(self.note())
        region.note = self.note()
        offers = gate.offers(self.pixels, [(int(x), int(y), max(1, int(width)), max(1, int(height)))])
        if offers:
            region.offers = offers
            region.approve = lambda chosen: self._uncovered(chosen).cut_region(x, y, width, height, jpeg_quality,
                                                                               max_long_side)
        return region

    def _uncovered(self, chosen) -> Shot:
        """This same look with the spots the user approved."""
        return replace(self, pixels=gate.uncover(self.pixels, chosen))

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
    title, workspace, and (B3R R4b) depth, opacity, window types, states, frame extents, pid and app
    class: anything the window check or the mask reads."""
    if tree is None:
        return None
    return tuple((w.frame_id, w.client_id, w.input_only, w.viewable, w.x, w.y, w.width, w.height, w.title,
                  w.workspace, w.override, w.readable, w.depth, w.opacity, tuple(w.types), tuple(w.states),
                  w.extents, w.pid, w.app_class) for w in tree)


def raw_digest(capture: object) -> bytes:
    """A digest of raw pixels (local only, never the pixels): a screen grab (one image), or each
    window's own pixels (frame id → image), in frame order. SP9's reuse check compares two of them."""
    h = hashlib.sha256()
    if isinstance(capture, Image.Image):
        h.update(b"grab %d %d " % capture.size)
        h.update(capture.convert("RGB").tobytes())
    elif isinstance(capture, Mapping):
        for frame_id in sorted(capture):
            image = capture[frame_id]
            h.update(b"window %d %d %d " % (int(frame_id), *image.size))
            h.update(image.convert("RGB").tobytes())
    else:
        raise TypeError("not a raw capture")
    return h.digest()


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


def _own_boxes(*trees: Sequence[win.XWindow] | None) -> list[tuple[int, int, int, int]]:
    """Where Clicky's own windows were in these window lists: one box per window, the union of its places
    (so a window that moved between two reads is covered along the way too). Never raises."""
    me = os.getpid()
    found: dict[int, tuple[int, int, int, int]] = {}
    for tree in trees:
        for w in tree or ():
            if w.pid != me or None in (w.x, w.y, w.width, w.height) or w.width <= 0 or w.height <= 0:
                continue
            old = found.get(w.frame_id)
            left, top, right, bottom = w.x, w.y, w.x + w.width, w.y + w.height
            if old is not None:
                left, top = min(left, old[0]), min(top, old[1])
                right, bottom = max(right, old[0] + old[2]), max(bottom, old[1] + old[3])
            found[w.frame_id] = (left, top, right - left, bottom - top)
    return list(found.values())


def _own_active(read: _Read) -> bool:
    """True when the active window of this read is one of Clicky's own (the input bar takes the keyboard)."""
    if read.tree is None or read.active is None:
        return False
    me = os.getpid()
    return any(w.client_id == read.active and w.pid == me for w in read.tree)


def _same_screen(before: _Read, after: _Read) -> bool:
    """The race check: did anything but Clicky's own windows change between two reads? Clicky's own windows
    (the dot, the bar, the bubble, the pill) moving, appearing or taking the keyboard never count; they are
    still masked, because the masks use the full list."""
    if fingerprint(_without_own(before.tree)) != fingerprint(_without_own(after.tree)):
        return False
    return before.active == after.active or _own_active(before) or _own_active(after)


def _paint(src: Sources, disp, before: _Read, helper: object, monitors: list[tuple[int, int, int, int]],
           origin: tuple[int, int], size: tuple[int, int]) -> tuple[check.Look, Image.Image, str, _Read, bool, bytes]:
    """(the look, the masked image, the path, the read after the pixels, opaque proven, the raw
    pixels' digest)."""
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
                    return candidate, masked, check.OWN_PIXELS, after, True, raw_digest(images)
        logger.info("privacy: own-pixels path in doubt: this look uses the screen grab")
    grabbed = src.grab(origin[0], origin[1], size[0], size[1])
    after = _read_x(src, disp)
    proven = before.owner_known and after.owner_known and before.owner is None and after.owner is None
    look = check.check(tree, monitors, before.active, helper, opaque_proven=proven)
    # Clicky's own windows are really in the grab, and the change check no longer retakes when they
    # move: so each one is also covered where it was after the grab, and everywhere between the two.
    return (look, mask.fallback(grabbed, origin, look, _own_boxes(before.tree, after.tree)), check.FALLBACK,
            after, proven, raw_digest(grabbed))


NOTE_TOO_SLOW = "Looking at the screen took too long, so no screenshot was sent."


def _off_loop(fn: Callable, *args) -> asyncio.Future:
    """`fn(*args)` on its own daemon thread, awaited from the look's loop. Unlike `asyncio.to_thread`, a
    step the look time limit cuts off is simply left behind: it never holds up the look's end, nor
    `asyncio.run`'s exit (which waits for every thread of the default executor)."""
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def settle(result: object, error: BaseException | None) -> None:
        if future.done():  # cut off by the limit: the late result is dropped
            return
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)

    def run() -> None:
        try:
            result, error = fn(*args), None
        except BaseException as exc:  # noqa: BLE001 - handed to the waiting look
            result, error = None, exc
        try:
            loop.call_soon_threadsafe(settle, result, error)
        except RuntimeError:  # the loop is gone: the look already ended without this step
            pass

    threading.Thread(target=run, name="clicky-look", daemon=True).start()
    return future


def _close_quietly(closer: Callable[[], object]) -> None:
    try:
        closer()
    except Exception:  # noqa: BLE001 - closing is best effort
        logger.debug("privacy: the X display didn't close cleanly")


@dataclass
class _Progress:
    stage: str = "start"  # local log only: the step a cut-off look was in
    since: float = field(default_factory=time.monotonic)
    spent: dict[str, float] = field(default_factory=dict)  # stage -> seconds (a retaken stage adds up)

    def go(self, stage: str) -> None:
        """Close the current stage's clock and start the next one."""
        now = time.monotonic()
        if self.stage != "start":
            self.spent[self.stage] = self.spent.get(self.stage, 0.0) + now - self.since
        self.stage, self.since = stage, now

    def line(self) -> str:
        """Seconds per stage, for the log: stage names and numbers only."""
        return ", ".join(f"{name} {secs:.2f} s" for name, secs in self.spent.items()) or "no stage finished"


# The one thing that may happen the moment the final pixels are taken (the OCR check still to run): the
# state machine shows its "checking the screen…" bubble then. A ContextVar so the capture calls keep their
# signatures; it is read once by the look it was set for. It runs after the last pixel read (a retake is
# over by then), so what it shows can never be in the image. Its failure never stops a look.
PIXELS_TAKEN: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    "clicky_pixels_taken", default=None)


# Set by a caller that will ask the user about unsure spots before sending anything (the state machine, for a
# question's own screenshot). Unset: they stay hidden, and their original pixels aren't kept at all.
ASKING: contextvars.ContextVar[bool] = contextvars.ContextVar("clicky_asking", default=False)


def _pixels_taken() -> None:
    hook = PIXELS_TAKEN.get()
    if hook is None:
        return
    try:
        hook()
    except Exception:  # noqa: BLE001 - the hook is cosmetic: the look goes on
        logger.debug("privacy: the pixels-taken hook failed")


async def look(sources: Sources | None = None, limit_s: float | None = None) -> Shot:
    """A fresh masked look at the whole desktop, taken for one request, ending by its time limit
    (`LOOK_LIMIT_S` unless given). A look past the limit, cut off or finishing late, sends nothing: the
    result is black and not sendable, with the too-slow note."""
    src = sources or Sources()
    limit = LOOK_LIMIT_S if limit_s is None else limit_s
    started = time.monotonic()
    monitors: list[MonitorInfo] = []
    progress = _Progress()
    ocr.finish_early()  # a question is on its way: the early check ends the window it is on
    try:
        async with asyncio.timeout(limit) as timer:
            progress.go("monitors")
            monitors = list(await _off_loop(src.monitors) or ())
            if not monitors:
                raise RuntimeError("no monitors")
            if settings.one_picture:
                return await _look_one(src, monitors, started, limit, progress, timer)
            return await _look(src, monitors, started, limit, progress)
    except TimeoutError:
        if progress.stage == "ocr":
            try:
                OCR_STOP()
            except Exception:  # noqa: BLE001 - the look still ends, sending nothing
                logger.warning("privacy: stopping the OCR check failed")
        stage = progress.stage
        progress.go("end")
        logger.warning("privacy: the look ran past %.1f s (%s): nothing is sent", limit, stage)
        logger.info("privacy: look stages: %s", progress.line())
        box = _desktop_box(monitors) if monitors else (0, 0, 1, 1)
        black = Image.new("RGB", (box[2], box[3]), mask.BLACK)
        return Shot(gate.from_mask(black, (box[0], box[1]), False), monitors, check.Look(all_black=True),
                    check.FALLBACK, (NOTE_TOO_SLOW,), True, time.monotonic() - started, "look time limit")


async def _look(src: Sources, monitors: list[MonitorInfo], started: float, limit: float,
                progress: _Progress, early: ocr.Job | None = None) -> Shot | None:
    """One look. `early` (the warm-up while the input bar is open) makes it a read-only rehearsal: it
    returns None, never calls the pixels-taken hook, and its OCR works for that job."""
    box = _desktop_box(monitors)
    origin, size = (box[0], box[1]), (box[2], box[3])
    boxes = [(m.x, m.y, m.width, m.height) for m in monitors]
    progress.go("display")
    disp = await _off_loop(src.open_display)
    retakes, notes = 0, []
    cut_off = False
    try:
        while True:
            progress.go("windows")
            before = await _off_loop(_read_x, src, disp)
            helper: object = None
            pid = _pid_of(before.tree, before.active)
            if pid is not None:
                progress.go("accessibility")
                try:
                    helper = await asyncio.wait_for(src.helper(pid), HELPER_LIMIT_S)
                except Exception:  # noqa: BLE001 - not read: the active window stays inside_unread
                    helper = None
            progress.go("pixels")
            the_look, image, path, after, proven, digest = await _off_loop(
                _paint, src, disp, before, helper, boxes, origin, size)
            if _same_screen(before, after):
                break
            if retakes >= 1:
                logger.info("privacy: the windows changed twice during the look: all black")
                the_look = check.Look(all_black=True, notes=("the windows kept changing",))
                image = Image.new("RGB", size, mask.BLACK)
                proven, digest = False, None
                notes.append(NOTE_RACE)
                break
            retakes += 1
            logger.info("privacy: the windows changed during the look: one retake")
    except asyncio.CancelledError:
        cut_off = True
        raise
    finally:
        closer = getattr(disp, "close", None)
        if closer is not None:
            closing = _off_loop(_close_quietly, closer)
            if not cut_off:  # a cut-off look doesn't wait for the display (a stuck step may hold it)
                await closing
    if the_look.all_black and before.tree is None:
        notes.append(NOTE_NO_TREE)
    the_look = replace(the_look, origin=origin, deadline=started + limit - OCR_SPARE_S,
                       own_boxes=tuple(_own_boxes(before.tree, after.tree)))
    if early is not None:
        if path != check.OWN_PIXELS:  # a screen grab would hold Clicky's own bar: it could never match
            logger.info("privacy: early: skipped (the look would use the screen grab)")
            early.skipped = True
            return None
        if early.cancelled.is_set():
            return None
    else:
        _pixels_taken()  # the final pixels are in: nothing reads the screen again for this look
    progress.go("ocr")
    read = await _off_loop(_ocr_step, early, image, the_look)
    if early is not None:
        early.ok = read.ok
        return None
    progress.go("after ocr")
    # Only a caller that will ask the user holds the original pixels of the unsure spots.
    spots = unsure.collect(image, read.asks) if ASKING.get() and read.ok else ()
    if read.image is not None:
        image = read.image
    try:  # the log's black-or-not map (255 = black): no screen content in it, and never stops a send
        step = BLACK_MAP_STEP
        small = image.convert("L").resize((max(1, image.width // step), max(1, image.height // step)),
                                          Image.Resampling.NEAREST)
        flat = small.point([255 if v <= BLACK_GREY_MAX else 0 for v in range(256)])
        black_map = (flat.tobytes(), flat.width, flat.height)
    except Exception:  # noqa: BLE001 - the log only
        black_map = None
    counts = (sum(1 for v in the_look.verdicts if mask.blacked(v)),  # for the log line only
              sum(len(v.hidden_boxes) for v in the_look.verdicts), read.spots)
    if read.private:  # private only ever tightens
        the_look = replace(the_look, verdicts=tuple(
            replace(v, verdict=check.PRIVATE, category=read.private[v.frame_id]) if v.frame_id in read.private
            else v for v in the_look.verdicts))
    hidden = read.image is not None or mask.anything_hidden(the_look)
    if hidden and NOTE_RACE not in notes and NOTE_NO_TREE not in notes:
        if read.unclear:
            notes.append(NOTE_UNCLEAR)
        if read.other_hidden or mask.anything_hidden(the_look) or not read.unclear:
            notes.append(NOTE_HIDDEN)
    progress.go("end")
    seconds = time.monotonic() - started
    logger.info("privacy: look stages: %s, total %.2f s", progress.line(), seconds)
    if seconds > limit:  # finished, but late: the same as cut off (whatever OCR said)
        raise TimeoutError
    if not read.ok:
        notes.append(NOTE_NOT_CHECKED)
    for v in the_look.verdicts:  # why a window was hidden: the rule or category, never screen text
        if v.verdict == check.PRIVATE:
            logger.info("privacy: a window was hidden: %s (%s)", v.category,
                        "OCR" if v.frame_id in read.private else "window check")
    logger.info("privacy: look: %d window(s), path %s, %d retake(s), %s, %.2f s", len(the_look.verdicts), path,
                retakes, "sendable" if read.ok else "not sendable", seconds)
    return Shot(gate.from_mask(image, origin, read.ok, spots), list(monitors), the_look, path, tuple(notes), hidden,
                seconds, read.why, retakes, proven, digest, unseen=read.unseen, black_map=black_map,
                box_counts=counts)


# ---------------------------------------------------------------------------------------------------
# The one-picture look (setting `one_picture`): ONE grab of the desktop, OCR reads that same picture and blacks
# what is private, and that same picture is sent. The window list is read before and after the grab only to
# make hint boxes (merged); it never causes a retake or a black picture. A deadline blacks only the cells
# not read; failed OCR, nothing read and a strong finding with no box send nothing.

PICTURE_CHECK: Callable[..., ocr.Picture] = ocr.check_picture  # tests replace it, like OCR_CHECK


def _picture_step(image: Image.Image, extra: tuple, areas: tuple, deadline: float) -> ocr.Picture:
    """The OCR check of the one picture. Anything it raises means nothing is sent; the log gets the error's
    type, never its message."""
    try:
        return PICTURE_CHECK(image, extra, deadline, private_areas=areas)
    except Exception as exc:  # noqa: BLE001
        logger.error("privacy: one picture: the check failed (%s): nothing is sent", type(exc).__name__)
        return ocr.Picture(Image.new("RGB", image.size, mask.BLACK), False, ("check crashed",))


def _grab_one(src: Sources, origin: tuple[int, int], size: tuple[int, int]) -> Image.Image:
    return src.grab(origin[0], origin[1], size[0], size[1])


def _read_list(src: Sources, disp) -> _Read:
    """The window list, for hints only: one that can't be read gives no hints (never a black picture)."""
    try:
        return _read_x(src, disp)
    except Exception as exc:  # noqa: BLE001
        logger.warning("privacy: one picture: the window list couldn't be read (%s)", type(exc).__name__)
        return _Read(None, None, False, None)


def _shifted(box: tuple[int, int, int, int], origin: tuple[int, int]) -> tuple[int, int, int, int]:
    return (box[0] - origin[0], box[1] - origin[1], box[2], box[3])


async def _settle_early(started: float, progress: _Progress, timer: asyncio.Timeout) -> float:
    """Give a running early read until `ocr_early_grace_s` after Enter, then stop it. The seconds spent
    waiting come on top of the look's limit (the caller adds them to its own deadlines)."""
    grace = settings.ocr_early_grace_s
    due = timer.when()
    progress.go("early")
    timer.reschedule(due + grace)
    waited = await _off_loop(ocr.settle_early, started + grace)
    timer.reschedule(due + waited)
    return waited


async def _look_one(src: Sources, monitors: list[MonitorInfo], started: float, limit: float,
                    progress: _Progress, timer: asyncio.Timeout) -> Shot:
    box = _desktop_box(monitors)
    origin, size = (box[0], box[1]), (box[2], box[3])
    monitor_boxes = [(m.x, m.y, m.width, m.height) for m in monitors]
    progress.go("display")
    disp = await _off_loop(src.open_display)
    cut_off = False
    try:
        progress.go("windows")
        before = await _off_loop(_read_list, src, disp)
        progress.go("pixels")
        grabbed = await _off_loop(_grab_one, src, origin, size)  # the one grab
        _pixels_taken()  # the picture is in: nothing reads the screen again for this look
        after = await _off_loop(_read_list, src, disp)
    except asyncio.CancelledError:
        cut_off = True
        raise
    finally:
        closer = getattr(disp, "close", None)
        if closer is not None:
            closing = _off_loop(_close_quietly, closer)
            if not cut_off:  # a cut-off look doesn't wait for the display (a stuck step may hold it)
                await closing
    helper: object = None
    pid = _pid_of(before.tree, before.active)
    if pid is not None:
        progress.go("accessibility")
        try:
            helper = await asyncio.wait_for(src.helper(pid), HELPER_LIMIT_S)
        except Exception:  # noqa: BLE001 - not read: no hints from inside the window
            helper = None
    found = hints.build([before.tree, after.tree], before.active, helper, monitor_boxes)
    extra = tuple(_shifted(b, origin) for b in found.boxes)
    areas = tuple(_shifted(b, origin) for b in found.private_areas)
    waited = await _settle_early(started, progress, timer)
    deadline = started + waited + limit - OCR_SPARE_S
    progress.go("ocr")
    picture = await _off_loop(_picture_step, grabbed, extra, areas, deadline)
    progress.go("end")
    seconds = time.monotonic() - started
    logger.info("privacy: look stages: %s, total %.2f s", progress.line(), seconds)
    if seconds - waited > limit:  # finished, but late: the same as cut off
        raise TimeoutError
    notes: list[str] = []
    hidden = picture.ok and (picture.spots > 0)
    if hidden:
        notes.append(NOTE_HIDDEN)
    if not picture.ok:
        notes.append(NOTE_NOT_CHECKED)
    strong = tuple((x + origin[0], y + origin[1], w, h) for x, y, w, h in picture.strong_boxes)
    logger.info("privacy: one picture: %d hint(s), %d spot(s) blacked, %d strong, %.2f s, %s", len(extra),
                picture.spots, len(strong), seconds, "sendable" if picture.ok else "not sendable")
    the_look = check.Look(origin=origin, deadline=deadline,
                          own_boxes=tuple(_own_boxes(before.tree, after.tree)))
    spots = unsure.collect(grabbed.convert("RGB"), picture.asks) if ASKING.get() and picture.ok else ()
    return Shot(gate.from_mask(picture.image, origin, picture.ok, spots), list(monitors), the_look, check.FALLBACK,
                tuple(notes), hidden, seconds, ", ".join(picture.reasons), 0, False, raw_digest(grabbed),
                unseen=frozenset(), box_counts=(0, len(extra), picture.spots), strong_boxes=strong)


# ---------------------------------------------------------------------------------------------------
# The early check (the warm-up). While the input bar is open the same look runs once in the background,
# only to have the OCR answers ready: it never builds a Shot, never sends or shows anything, never calls
# the pixels-taken hook, and never includes Clicky's own windows. What it learns is kept only as the OCR
# cache's pixel-keyed answers, and only when it ended well (a cancelled or failed one keeps nothing).

WARM_LIMIT_S = 30.0  # the whole early job


def _ocr_step(job: ocr.Job | None, image: Image.Image, the_look: check.Look) -> OcrResult:
    """The OCR check of one look (for an early job, as that job's work). Anything it raises means no
    screenshot leaves (N2); the log gets the error's type and where, never its message."""
    try:
        return _in_job(job, OCR_CHECK, image, the_look) if job is not None else OCR_CHECK(image, the_look)
    except Exception as exc:  # noqa: BLE001
        logger.warning("privacy: the OCR check raised: %s", ocr.describe_crash(exc))
        return OcrResult(False, "the OCR check raised")


def _in_job(job: ocr.Job, fn: Callable, *args):
    with ocr.working_for(job):
        return fn(*args)


def _without_own(tree):
    """The window list without Clicky's own windows (the bar, the bubble): they are not in the pixels."""
    if tree is None:
        return None
    me = os.getpid()
    return [w for w in tree if w.pid != me]


WARM_TOTAL_S = 120.0  # the early job keeps looking for changed pieces for at most this long


async def _warm_look(job: ocr.Job, src: Sources, limit: float) -> None:
    """The first look reads every piece of the screen; then, until Enter, Esc or WARM_TOTAL_S, a new look
    every `ocr_reread_s` reads only the pieces whose pixels changed. Each look is held to `limit` (a look
    past it drops the whole job)."""
    if settings.one_picture:
        await _warm_picture(job, src, limit)
        return
    began = time.monotonic()
    progress = _Progress()
    ever_ok = False
    try:
        while True:
            started = time.monotonic()
            async with asyncio.timeout(limit):
                progress.go("monitors")
                monitors = list(await _off_loop(src.monitors) or ())
                if not monitors:
                    break
                await _look(src, monitors, started, limit, progress, early=job)
            ever_ok = ever_ok or job.ok
            if (job.skipped or job.cancelled.is_set() or job.finishing.is_set() or not job.ok
                    or time.monotonic() - began >= WARM_TOTAL_S):
                break
            await _off_loop(job.wake.wait, settings.ocr_reread_s)
            if job.cancelled.is_set() or job.finishing.is_set():
                break
    except TimeoutError:
        job.cancel()  # kills this job's own tesseract, never a real look's
        logger.info("privacy: early: ran past %.0f s, dropped", limit)
    job.ok = ever_ok  # a later look that failed doesn't undo what an earlier one read well


async def _warm_picture(job: ocr.Job, src: Sources, limit: float) -> None:
    """The early read for the one-picture look: grab the desktop, read the cells not known yet, repeat every
    `ocr_reread_s`. It only fills the cell cache: no window list, no rule, no Shot, nothing shown or sent."""
    began = time.monotonic()
    ever_ok = False
    try:
        while not job.finishing.is_set() and not job.cancelled.is_set():
            started = time.monotonic()
            async with asyncio.timeout(limit):
                monitors = list(await _off_loop(src.monitors) or ())
                if not monitors:
                    break
                x, y, width, height = _desktop_box(monitors)
                image = await _off_loop(_grab_one, src, (x, y), (width, height))
                if job.finishing.is_set() or job.cancelled.is_set():
                    break  # Enter or Esc during the grab: this picture is not read
                stats = await _off_loop(_in_job, job, ocr.warm_cells, image, started + limit)
            ever_ok = True
            job.read += stats.get("read", 0)
            job.cached += stats.get("reused", 0)
            logger.info("privacy: early: one picture: %d cell(s), %d read, %d already known", stats.get("total", 0),
                        stats.get("read", 0), stats.get("reused", 0))
            if time.monotonic() - began >= WARM_TOTAL_S:
                break
            await _off_loop(job.wake.wait, settings.ocr_reread_s)
    except TimeoutError:
        job.cancel()
        logger.info("privacy: early: ran past %.0f s, dropped", limit)
    except Exception as exc:  # noqa: BLE001 - what an earlier pass read well stays
        logger.info("privacy: early: a pass failed (%s)", type(exc).__name__)
    job.ok = ever_ok


def _warm_run(job: ocr.Job, src: Sources, limit: float) -> None:
    began = time.monotonic()
    ok = False
    try:
        logger.info("privacy: early: started")
        asyncio.run(_warm_look(job, src, limit))
        ok = job.ok and not job.cancelled.is_set()
    except Exception as exc:  # noqa: BLE001 - a warm-up never matters to the question
        logger.info("privacy: early: failed (%s), nothing kept", type(exc).__name__)
    finally:
        read, cached, cancelled = job.read, job.cached, job.cancelled.is_set()
        job.end(ok)
        if cancelled:
            logger.info("privacy: early: cancelled, nothing kept")
        elif ok:
            logger.info("privacy: early: done in %.2f s, %d %s read, %d already known, kept",
                        time.monotonic() - began, read, "cell(s)" if settings.one_picture else "window(s)", cached)
        else:
            logger.info("privacy: early: ended without a result, nothing kept")


def warm_start(sources: Sources | None = None, limit_s: float | None = None) -> ocr.Job:
    """Start the early check on its own thread and return at once. A job already running is cancelled
    first (one at a time). Never raises."""
    job = ocr.start_job()
    base = sources or Sources()
    src = replace(base, tree=lambda disp: _without_own(base.tree(disp)))
    limit = WARM_LIMIT_S if limit_s is None else limit_s
    threading.Thread(target=_warm_run, args=(job, src, limit), name="clicky-early", daemon=True).start()
    return job


warm_cancel = ocr.cancel_early  # Esc, or the bar closed without a question
warm_finish = ocr.finish_early  # Enter: end the window it is on, start no new one


# ---------------------------------------------------------------------------------------------------
# What the modes call (from a worker thread: `await asyncio.to_thread(cleared_screens, ...)`). Each call
# takes its own fresh look; nothing is reused between requests (S50).


class Screens(list):
    """Encoded cleared screens (empty when this look may not be sent), with the look's bubble note. `offers`
    (gate.offers) and `approve` (the same look re-encoded with those spots uncovered) are set only when
    something was hidden for being unsure and the caller said it will ask (ASKING)."""

    note: str = ""
    offers: tuple | list = ()
    approve: Callable | None = None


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
    return _fresh().cut_screens(primary_index, jpeg_quality, max_long_side)


def cleared_region(x: int, y: int, width: int, height: int, jpeg_quality: int = 80,
                   max_long_side: int = 1600) -> CapturedScreen | Withheld:
    """A region (Vision's area select, Write's window shot) cut from a fresh masked look."""
    return _fresh().cut_region(x, y, width, height, jpeg_quality, max_long_side)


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
    # The try's one look (R5): Write's screenshot for that try is cut from it, never kept past the try.
    shot: Shot | None = field(default=None, compare=False, repr=False)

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


PRIVATE_CONTENT = "private_content"  # a category word: the picture check found a strong finding in the window


def _strong_inside(window: win.XWindow, boxes: Sequence[tuple[int, int, int, int]]) -> bool:
    """True when a strong finding's box touches the window. A window whose box isn't known counts as touched."""
    if None in (window.x, window.y, window.width, window.height):
        return True
    wx, wy, ww, wh = window.x, window.y, window.width, window.height
    return any(x < wx + ww and wx < x + w and y < wy + wh and wy < y + h for x, y, w, h in boxes)


async def check_target(window_id: int | None, pid: int | None, sources: Sources | None = None) -> TargetCheck:
    """The verdict for Write's target window, read for that window itself (its own accessibility walk,
    confirmed exactly: step 2.10), and the try's one fresh look (R5): whether it may be sent, and the
    Shot itself, which Write's screenshot for this try is cut from. The verdict uses that look's proof:
    a see-through target counts as opaque only when the look proved it (`Shot.opaque_proven`), else it
    is unchecked (no typing). If the look itself finds the target private, it is private (R9). A window
    that can't be found or read counts as private (U4)."""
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
    except Exception as exc:  # noqa: BLE001 - the check failed: private (fail closed)
        # the class name only: a message or traceback could hold the window's title
        logger.warning("privacy: the target window's check failed (%s): counts as private", type(exc).__name__)
        return TargetCheck(check.PRIVATE, check.UNREADABLE)
    if verdict.verdict == check.PRIVATE:
        return TargetCheck(check.PRIVATE, verdict.category)
    shot = await look(src)
    # The try's look read the windows again, later: if it found the target private (its title changed, a
    # password box appeared), that wins over the earlier read (B3R R9). Private only ever tightens.
    seen = next((v for v in shot.look.verdicts if v.client_id == window_id), None)
    if seen is not None and seen.verdict == check.PRIVATE:
        return TargetCheck(check.PRIVATE, seen.category)
    if not shot.opaque_proven:
        try:
            verdict = check.check_window(window, os.getpid(), window_id, helper, opaque_proven=False)
        except Exception as exc:  # noqa: BLE001 - the check failed: private (fail closed)
            logger.warning("privacy: the target window's check failed (%s): counts as private", type(exc).__name__)
            return TargetCheck(check.PRIVATE, check.UNREADABLE)
        if verdict.verdict == check.PRIVATE:
            return TargetCheck(check.PRIVATE, verdict.category)
    if shot.strong_boxes and _strong_inside(window, shot.strong_boxes):  # one-picture look: its own strong finding
        return TargetCheck(check.PRIVATE, PRIVATE_CONTENT)
    checked = shot.sendable and (seen is None or seen.frame_id not in shot.unseen)  # D2: OCR saw the target
    return TargetCheck(verdict.verdict, verdict.category, checked, shot)
