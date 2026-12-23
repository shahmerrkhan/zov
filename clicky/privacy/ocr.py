"""The local OCR check (plan-privacy §5): tesseract on this machine, never the network.

The runner: every read is a new `tesseract` process that exits when done, one at a time, with a time limit,
a hard memory cap (its own systemd scope, else a watcher on its RSS), one thread by default, a clean
environment, the image on stdin and the result on stdout. Nothing is written to disk. Any failure raises
`OcrError`, and the caller sends no screenshot (N2). Never logs text read from the screen.

The recheck (`check_region`): a window's pixels are cut into cells, along rows and columns that are
perfectly one colour (those hold no ink and aren't read), and again inside each piece. The cells are stacked
into sheets (a dark cell turned light) and read with the Latin pack; a cell whose exact pixels were read
before isn't read again. A line the read isn't sure of is blacked by itself (under confidence 60; or 60 to
75 when it holds a listed word, four digits in a row, a web or email address or looks like another
alphabet; or a long digit run no number rule listed), and a group of cells whose read fails or runs out of
time is blacked as it stands. The same words go to a small local model (pii.py), and what it finds is
blacked too; when it is missing or fails, the rules' answer stands. The check fails when not one cell could
be read (a window whose reads all ran out of time is blacked instead). A browser's toolbar strip is read
for its address. What comes back is only where to black and why.
How much evidence hides a block or a whole window is set in window_rules.toml. The zoom, other-pack and
script-detection helpers below are kept for the later background re-reads.

The cache: a window whose pixels haven't changed isn't read again. It holds a hash of the pixels and the
answer (positions and reasons, never text or pixels), in memory only, and ends with the program.
"""

from __future__ import annotations

import hashlib
import io
import itertools
import logging
import os
import re
import statistics
import subprocess
import threading
import time
import tomllib
import traceback
import unicodedata
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageOps

from ..acting import words as word_lists
from ..config import settings
from ..writing.browsers import KNOWN_CLASSES as BROWSER_CLASSES
from . import check, mask, patterns, pii, textfind

logger = logging.getLogger(__name__)

# Fixed on purpose, not settings: a setting must not be able to swap the program that sees the screen.
# Module constants only tests replace.
TESSERACT = "/usr/bin/tesseract"
SYSTEMD_RUN = "/usr/bin/systemd-run"
WATCH_S = 0.05  # how often the run is looked at (time limit, stop, RSS without a scope)

_one_at_a_time = threading.Lock()
_state = threading.Lock()  # guards _running and _scope
_running = None  # the tesseract process running now
_running_job = None  # the early job the running tesseract belongs to (None: a real look's own)
_stopped = None  # the one stop() killed
_scope: bool | None = None  # may a run get its own systemd scope? asked once


def describe_crash(exc: BaseException) -> str:
    """For the log: an unexpected error's type and where it happened (function, file and line of the last
    few steps). Never its message: that could hold text from the screen."""
    steps = traceback.extract_tb(exc.__traceback__)[-4:]
    where = " <- ".join(f"{f.name} ({Path(f.filename).name}:{f.lineno})" for f in reversed(steps))
    return f"{type(exc).__name__} in {where}" if where else type(exc).__name__


class OcrError(Exception):
    """This read failed. The message is for the local log only and never holds screen text."""


class OutOfTime(OcrError):
    """The caller's deadline passed (the look's time, not a run's own limit)."""


@dataclass(frozen=True)
class Word:
    text: str
    box: tuple[int, int, int, int]  # x, y, width, height in the image that was read
    conf: float  # 0–100
    line: tuple[int, int, int]  # (block, paragraph, line) numbers


def stop() -> None:
    """Kill the tesseract a real look is running now, if any (the look time limit's hook, S29). Never
    raises. A tesseract that belongs to an early job is never killed here: only `Job.cancel` does that."""
    global _stopped
    try:
        with _state:
            if _running is not None and _running_job is None:
                _stopped = _running
                _running.kill()
    except Exception:  # noqa: BLE001 - the look still ends, sending nothing
        logger.warning("privacy: tesseract couldn't be stopped")


# ---------------------------------------------------------------------------------------------------
# The early job (the warm-up while the input bar is open). It reads the same windows a real look would,
# into its own staging dict; the real look never sees a staged answer until the job ended well.


class Job:
    """One early check. `cancel()` (Esc, the bar closed) kills only this job's own tesseract and drops
    what it staged; `finish()` (Enter) lets it end the window it is on and start no new one."""

    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self.finishing = threading.Event()
        self.halted = threading.Event()  # set by halt(): no more reads, what was read stays kept
        self.done = threading.Event()
        self.wake = threading.Event()  # set by finish() and cancel(): ends the early job's wait between looks
        self.bands: set[bytes] = set()  # the cache keys this job added (Esc drops exactly these)
        self.skipped = False  # the look would have used the screen grab: nothing to warm up
        self.staged: dict[int, tuple[tuple, Region]] = {}  # frame id → (key, answer), merged only by end(True)
        self.staged_tiles: dict[int, tuple] = {}  # frame id → tile map (hashes only), merged by end(True)
        self.read = 0  # windows this job read with tesseract (for the log)
        self.cached = 0  # windows it found already answered
        self.ok = False  # the OCR step ended well (set by the early look)
        self.began = time.monotonic()

    def cancel(self) -> None:
        global _stopped
        self.cancelled.set()
        self.wake.set()
        self.staged.clear()
        self.staged_tiles.clear()
        _drop_bands(self.bands)  # Esc drops everything this job read (bands added after this are refused)
        try:
            with _state:
                if _running is not None and _running_job is self:
                    _stopped = _running
                    _running.kill()
        except Exception:  # noqa: BLE001 - the job ends by its flag anyway
            logger.warning("privacy: the early job's tesseract couldn't be stopped")

    def finish(self) -> None:
        if not self.finishing.is_set():
            logger.info("privacy: early: finish asked, %.2f s after it started", time.monotonic() - self.began)
        self.finishing.set()
        self.wake.set()

    def halt(self) -> None:
        """Stop reading now: the running tesseract is killed and no new one starts. Unlike `cancel`, the
        cells already read stay kept."""
        global _stopped
        self.finishing.set()
        self.halted.set()
        self.wake.set()
        try:
            with _state:
                if _running is not None and _running_job is self:
                    _stopped = _running
                    _running.kill()
        except Exception:  # noqa: BLE001 - the job ends by its flags anyway
            logger.warning("privacy: the early job's tesseract couldn't be stopped")

    def end(self, ok: bool) -> None:
        """The job is over. Only a job that ended well (not cancelled, not failed) hands its answers on."""
        global _early
        if ok and not self.cancelled.is_set():
            with _cache_lock:
                for frame_id, (key, found) in self.staged.items():
                    _store(frame_id, key, found)
                for frame_id, tiles in self.staged_tiles.items():
                    _early_tiles[frame_id] = tiles
                    _early_tiles.move_to_end(frame_id)
                while len(_early_tiles) > CACHE_WINDOWS:
                    _early_tiles.popitem(last=False)
        else:
            _drop_bands(self.bands)
        self.staged.clear()
        self.staged_tiles.clear()
        with _early_lock:
            if _early is self:
                _early = None
        self.done.set()


_local = threading.local()  # the job the calling thread works for
_early: Job | None = None  # the one early job (a new one cancels the old)
_early_lock = threading.Lock()


def start_job() -> Job:
    """A new early job, cancelling the one before it (one warm-up at a time)."""
    global _early
    job = Job()
    with _early_lock:
        old, _early = _early, job
    if old is not None:
        old.cancel()
    pii.warm()  # the local model loads while the user types
    return job


def current_job() -> Job | None:
    return getattr(_local, "job", None)


@contextmanager
def working_for(job: Job):
    """Inside this block the calling thread's reads belong to `job`."""
    _local.job = job
    try:
        yield
    finally:
        _local.job = None


def cancel_early() -> bool:
    """Esc / the bar closed: the early job (if any) is over. True when there was one."""
    with _early_lock:
        job = _early
    if job is None:
        return False
    job.cancel()
    return True


def finish_early() -> None:
    """Enter: the early job ends the window it is on, then stops."""
    with _early_lock:
        job = _early
    if job is not None:
        job.finish()


def _wait_for_early(deadline: float) -> None:
    """A real look that missed the cache while an early job runs: say "finish", wait for it (never past
    `deadline`), so the answer it is working on is not read a second time."""
    with _early_lock:
        job = _early
    if job is None or job.done.is_set():
        return
    job.finish()
    waited = time.monotonic()
    finished = job.done.wait(max(0.0, deadline - waited))
    logger.info("privacy: early: the look waited %.2f s for it, %s", time.monotonic() - waited,
                "it finished" if finished else "it did not finish")


def settle_early(until: float) -> float:
    """The one-picture look, before it reads: the running early job may finish its read until `until`
    (time.monotonic), then it is halted. Returns the seconds waited here (0.0 with no early job)."""
    with _early_lock:
        job = _early
    if job is None or job.done.is_set():
        return 0.0
    job.finish()
    began = time.monotonic()
    finished = job.done.wait(max(0.0, until - began))
    if not finished:
        job.halt()
    waited = time.monotonic() - began
    logger.info("privacy: early: the look waited %.2f s for it, %s", waited,
                "it finished" if finished else "it was stopped")
    return waited


def _scope_env() -> dict[str, str]:
    """What systemd-run needs to reach the user's service manager."""
    return {k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ}


def _scope_prefix(cap_mb: int) -> list[str]:
    return [SYSTEMD_RUN, "--user", "--scope", "--quiet", "--collect", "-p", f"MemoryMax={cap_mb}M",
            "-p", "MemorySwapMax=0", "--"]


def _scope_works() -> bool:
    global _scope
    with _state:
        if _scope is None:
            probe = [*_scope_prefix(64), "/bin/true"]
            try:
                done = subprocess.run(probe, check=False, env=_scope_env(), timeout=2,
                                      stdin=subprocess.DEVNULL, capture_output=True)
                _scope = done.returncode == 0
            except Exception:  # noqa: BLE001 - no scope: the watcher holds the cap
                _scope = False
            if not _scope:
                logger.info("privacy: no systemd scope: tesseract's memory is watched instead")
        return _scope


def _rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def _encode(image: Image.Image) -> bytes:
    """Grey, uncompressed (PGM): fast to write and for tesseract to read."""
    out = io.BytesIO()
    image.convert("L").save(out, "PPM")
    return out.getvalue()


def run(image: Image.Image, lang: str, psm: int, deadline: float, tsv: bool = True) -> tuple[int, str]:
    """One tesseract process over this image: (its exit code, its stdout). It ends by the run's own time
    limit and by `deadline` (time.monotonic), whichever is first. Raises OcrError when it couldn't run,
    ran too long, passed the memory cap or was stopped."""
    global _running, _running_job, _stopped
    job = current_job()
    if job is not None and job.cancelled.is_set():
        raise OcrError("cancelled")
    if job is not None and job.halted.is_set():
        raise OcrError("stopped")
    data = _encode(image)
    cap_mb = settings.ocr_memory_cap_mb
    scoped = _scope_works()
    argv = [TESSERACT, "stdin", "stdout", "-l", lang, "--psm", str(psm)] + (["tsv"] if tsv else [])
    env = {"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": str(settings.ocr_threads)}
    if scoped:
        argv = _scope_prefix(cap_mb) + argv
        env.update(_scope_env())
    began = time.monotonic()
    if not _one_at_a_time.acquire(timeout=max(0.0, deadline - time.monotonic())):
        _log_pass(job, lang, psm, image, time.monotonic() - began, 0.0, "slot busy")
        raise OutOfTime("another read held the slot too long")
    got, how = time.monotonic(), "failed"
    try:
        ends = min(deadline, time.monotonic() + settings.ocr_timeout_s)
        if time.monotonic() >= ends:
            raise OutOfTime("out of time")
        if job is not None and job.cancelled.is_set():
            raise OcrError("cancelled")
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, env=env)
        except OSError as exc:
            raise OcrError(f"tesseract couldn't start ({type(exc).__name__})") from None
        with _state:
            _running, _running_job = proc, job
            if job is not None and (job.cancelled.is_set() or job.halted.is_set()):  # since the check above
                _stopped = proc
                proc.kill()
        try:
            out, why = _watch(proc, data, ends, None if scoped else cap_mb)
        finally:
            with _state:
                _running, _running_job = None, None
        if why:
            late = why.endswith("time limit") and time.monotonic() >= deadline
            raise (OutOfTime if late else OcrError)(why)
        if proc is _stopped:
            raise OcrError("stopped")
        if proc.returncode < 0:  # killed from outside: in a scope, the memory cap
            raise OcrError(f"tesseract was killed (signal {-proc.returncode})")
        how = "ok"
        return proc.returncode, out.decode("utf-8", errors="replace")
    except OutOfTime:
        how = "out of time"
        raise
    finally:
        _one_at_a_time.release()
        _log_pass(job, lang, psm, image, got - began, time.monotonic() - got, how)


def _log_pass(job: Job | None, lang: str, psm: int, image: Image.Image, waited: float, ran: float,
              how: str) -> None:
    """One line per tesseract pass: numbers and a how-word only, never screen text."""
    logger.info("privacy: ocr pass (%s): %s psm %d, %dx%d px, waited %.2f s, ran %.2f s, %s",
                "early" if job is not None else "look", lang, psm, image.width, image.height, waited, ran, how)


def _watch(proc, data: bytes, ends: float, cap_mb: int | None) -> tuple[bytes, str]:
    """(stdout, why it was killed or ""). Never leaves the process running. The image is handed over and
    the output read on a second thread, so a large image can't stall while the run is watched."""
    got: list[bytes] = []

    def talk() -> None:
        try:
            got.append(proc.communicate(data)[0])
        except (OSError, ValueError):  # the process was killed mid-write
            pass

    talker = threading.Thread(target=talk, name="clicky-ocr", daemon=True)
    why = ""
    try:
        talker.start()
        while True:
            talker.join(WATCH_S)
            if not talker.is_alive():
                break
            if time.monotonic() >= ends:
                why = "tesseract ran past its time limit"
            elif cap_mb is not None and _rss_mb(proc.pid) > cap_mb:
                why = "tesseract passed its memory cap"
            if why:
                proc.kill()
                talker.join(2)
                break
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if not why and not got:
        why = "tesseract's output couldn't be read"
    return (got[0] if got else b""), why


_TSV_HEADER = ["level", "page_num", "block_num", "par_num", "line_num", "word_num", "left", "top", "width",
               "height", "conf", "text"]


def read(image: Image.Image, lang: str, psm: int, deadline: float) -> list[Word]:
    """The words tesseract finds in this image. A non-zero exit or unreadable output raises OcrError."""
    code, out = run(image, lang, psm, deadline)
    if code != 0:
        raise OcrError(f"tesseract failed (exit {code})")
    rows = out.splitlines()
    if not rows or rows[0].split("\t") != _TSV_HEADER:
        raise OcrError("tesseract's output couldn't be read")
    words = []
    for row in rows[1:]:
        cells = row.split("\t", len(_TSV_HEADER) - 1)
        try:
            if int(cells[0]) != 5:
                continue
            block, par, line = int(cells[2]), int(cells[3]), int(cells[4])
            box = (int(cells[6]), int(cells[7]), int(cells[8]), int(cells[9]))
            conf = float(cells[10])
            text = cells[11].strip()
        except (ValueError, IndexError):
            raise OcrError("tesseract's output couldn't be read") from None
        if text:
            words.append(Word(text, box, conf, (block, par, line)))
    return words


# ---------------------------------------------------------------------------------------------------
# The recheck (§5), and the user's rules of 2026-11-30: unreadable spots are zoomed before they are
# blacked, and an unreadable spot only ever blacks itself; a weak word blacks its block only next to a
# number that looks like money. What hides a whole window is in window_rules.toml.

CONF_OK = 60.0  # a line whose words average less is unreadable
MIN_CHARS = 3  # shorter unreadable scraps are left alone
ZOOM = 3
MARGIN_PX = 6  # around a line that is cut out
THRESHOLD = 150  # black-and-white for the second read of a suspicious line
APART = 2.0  # rows further apart than this many line heights aren't neighbours
CARD_LIKE = 12  # digits on a line that get it read again (a misread card fails its checksum)
NEAR_MISS_MIN = 6  # letters: the shortest list word a one-letter-off read is compared with
DOUBTFUL_CONF = 75.0  # below this the Latin read may be Cyrillic or Greek read as look-alikes
SCRIPT_SHARE = 0.6  # of a pack's letters in its own alphabet, for its read to be believed
OSD_CONF = 2.0  # script detection's confidence, to believe the script it names
GAP_PX = 30  # white space between cut-out lines stacked into one image
MAIN_PSM = 11  # sparse text: finds a lone word or clock that the page layout read (3) drops
MIN_GAP_PX = 24  # a window is cut into rows of cells where this many rows in a row are perfectly one colour
MIN_COL_GAP_PX = 24  # ... and into columns where this many columns in a row are perfectly one colour
MAX_CELLS = 300  # a window is cut into at most this many cells (the rest of a piece stays one cell)
BAND_GAP_PX = 16  # white space between bands stacked in one sheet
BAND_PAD_PX = 3  # rows of that gap kept above and below each band
CHUNK_PX = 1200  # a group of bands is closed once it is this tall (one tesseract run each)
SIDE_PX = 12  # white space left and right of a band in the sheet
DIGIT_RUN = re.compile(r"\d{4,}")  # a run of this many digits makes a doubtful line risky
UNCLEAR_RULES = frozenset({"unreadable spot", "unclear text", "unclear number", "band not read", "window check crashed",
                           "nothing read"})

# Pack → the start of its letters' Unicode names.
_ALPHABETS = {"Cyrillic": ("CYRILLIC",), "Greek": ("GREEK",), "Arabic": ("ARABIC",), "Hebrew": ("HEBREW",),
              "Devanagari": ("DEVANAGARI",), "Thai": ("THAI",), "HanS": ("CJK",), "HanT": ("CJK",),
              "Japanese": ("CJK", "HIRAGANA", "KATAKANA"), "Hangul": ("HANGUL",)}
# The script that detection names → the packs to try (Latin, Cyrillic and Greek are tried without it).
_OSD_PACKS = {"Arabic": ("Arabic",), "Hebrew": ("Hebrew",), "Devanagari": ("Devanagari",), "Thai": ("Thai",),
              "Han": ("HanS", "HanT"), "Japanese": ("Japanese",), "Korean": ("Hangul",), "Hangul": ("Hangul",)}

_HOST = re.compile(r"[A-Za-z0-9-]+\.[A-Za-z]{2,}")  # looks like a web address, not a tab's cut-off title
_EMAIL = re.compile(r"\S+@\S+\.[A-Za-z]{2,}")
_URL = re.compile(r"\S*(?:://|www\.|[A-Za-z0-9-]\.[A-Za-z]{2,}/)\S*")


RULES_FILE = Path(__file__).resolve().parent / "window_rules.toml"


@dataclass(frozen=True)
class _Rules:
    strong: frozenset[str]
    min_digits: int
    lines: int
    dots: re.Pattern
    dot_geometry: tuple[int, int, int, int, float]  # below, width, min, max, likeness
    strip_px: int
    address: frozenset[str]
    weak: frozenset[str]
    needed: int
    markers: tuple[str, ...]  # normalised


@lru_cache(maxsize=4)
def _load_rules(path: Path) -> _Rules | None:
    """The window rules, or None when the file is missing, broken or holds an empty list."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        strong, context = data["strong"], data["context"]
        markers = tuple(word_lists.normalize(m) for group in context.values() if isinstance(group, list) for m in group)
        rules = _Rules(frozenset(strong["categories"]), int(strong["min_digits"]), int(strong["lines"]),
                       re.compile("[" + re.escape(strong["dot_glyphs"]) + "]{" + str(int(strong["dot_run"])) + ",}"),
                       (int(strong["dot_search_below_px"]), int(strong["dot_search_width_px"]),
                        int(strong["dot_min_px"]), int(strong["dot_max_px"]), float(strong["dot_likeness"])),
                       int(strong["browser_strip_px"]), frozenset(strong["address_categories"]),
                       frozenset(data["weak"]["categories"]), int(context["needed"]), markers)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError, re.error):
        logger.error("couldn't read %s: no screenshot is sent", path)
        return None
    if not (rules.strong and rules.address and rules.weak and rules.markers and rules.min_digits > 0
            and rules.needed > 0 and strong["dot_glyphs"]):
        return None
    return rules


def _window_rules() -> _Rules:
    rules = _load_rules(RULES_FILE)
    if rules is None:
        raise OcrError("the window rules couldn't be read")
    return rules


@dataclass
class _Line:
    text: str
    box: tuple[int, int, int, int]
    conf: float
    block: tuple[int, int]
    unread: bool = False
    lang: str = "Latin"  # the pack that read it


@dataclass(frozen=True)
class Region:
    """What one read of a window's pixels found. Holds no screen text."""

    boxes: tuple[tuple[int, int, int, int], ...] = ()  # to black, in the region's pixels
    strong: str = ""  # why the whole window is private
    rules: tuple[str, ...] = ()  # which rules blacked something (for the log)
    lines: int = 0  # lines the main read found (for the log)
    unsure: int = 0  # lines blacked alone because they weren't clear enough
    hidden_px: int = 0  # area of what was blacked alone for that reason, and of bands that weren't read
    text_px: int = 0  # area of all the lines found, and of bands that weren't read
    strong_boxes: tuple[tuple[int, int, int, int], ...] = ()  # the blocks of the strong findings, padded and cut to their cell
    unboxed: int = 0  # strong findings that have no box (a picture check then sends nothing)
    # Spots blacked only for being unsure that touch nothing blacked for a clear reason: (box, why, the line's
    # own box inside it). The boxes are in `boxes` too. Positions and a fixed phrase, never text.
    asks: tuple[tuple[tuple[int, int, int, int], str, tuple[int, int, int, int]], ...] = ()
    rules_only: bool = False  # the local model is installed but didn't answer: don't keep this answer


def _clamped(box: tuple[int, int, int, int], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """A crop box (left, top, right, bottom) pulled inside an image of this size: never reversed, maybe empty.
    Whatever the OCR reports (past an edge, wider than the image, negative), a crop with it can't raise."""
    left = min(max(box[0], 0), size[0])
    top = min(max(box[1], 0), size[1])
    return (left, top, min(max(box[2], left), size[0]), min(max(box[3], top), size[1]))


def _union(boxes: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return (left, top, max(b[0] + b[2] for b in boxes) - left, max(b[1] + b[3] for b in boxes) - top)


def _lines(words: list[Word]) -> list[_Line]:
    grouped: dict[tuple[int, int, int], list[Word]] = {}
    for w in words:
        grouped.setdefault(w.line, []).append(w)
    return [_Line(" ".join(w.text for w in ws), _union([w.box for w in ws]),
                  sum(w.conf for w in ws) / len(ws), key[:2]) for key, ws in grouped.items()]


def _rows(lines: list[_Line]) -> list[list[_Line]]:
    """The lines as they sit on screen: side-by-side ones in one row, left to right. An empty row where
    two rows are far apart, so they aren't neighbours."""
    rows: list[list[_Line]] = []
    top = bottom = 0
    for line in sorted(lines, key=lambda li: li.box[1] + li.box[3] / 2):
        middle = line.box[1] + line.box[3] / 2
        if rows and top <= middle <= bottom:
            rows[-1].append(line)
            bottom = max(bottom, line.box[1] + line.box[3])
            continue
        if rows and line.box[1] - bottom > APART * max(line.box[3], bottom - top):
            rows.append([])
        rows.append([line])
        top, bottom = line.box[1], line.box[1] + line.box[3]
    for row in rows:
        row.sort(key=lambda li: li.box[0])
    return rows


def _sheet(image: Image.Image, lines: list[_Line], black_white: bool) -> tuple[Image.Image, list[tuple[int, int]]]:
    """Each line cut out with a margin, enlarged, dark ones turned light, stacked on white: (the image,
    each line's (top, bottom) in it)."""
    if not lines:
        return Image.new("L", (2 * GAP_PX, GAP_PX), 255), []
    cuts = []
    for line in lines:
        x, y, w, h = line.box
        box = _clamped((x - MARGIN_PX, y - MARGIN_PX, x + w + MARGIN_PX, y + h + MARGIN_PX), image.size)
        cut = image.crop(box).convert("L")
        if cut.width < 1 or cut.height < 1:  # a line off the image: a blank scrap keeps the lines in step
            cut = Image.new("L", (1, 1), 255)
        cut = cut.resize((cut.width * ZOOM, cut.height * ZOOM), Image.LANCZOS)
        if statistics.median(cut.resize((32, 8)).getdata()) < 128:
            cut = ImageOps.invert(cut)
        if black_white:
            cut = cut.point(lambda v: 255 if v > THRESHOLD else 0)
        cuts.append(cut)
    sheet = Image.new("L", (max(c.width for c in cuts) + 2 * GAP_PX,
                            sum(c.height for c in cuts) + GAP_PX * (len(cuts) + 1)), 255)
    bands, top = [], GAP_PX
    for cut in cuts:
        sheet.paste(cut, (GAP_PX, top))
        bands.append((top, top + cut.height))
        top += cut.height + GAP_PX
    return sheet, bands


def _zoom_all(image: Image.Image, lines: list[_Line], black_white: bool, deadline: float,
              lang: str = "Latin") -> list[tuple[str, float]]:
    """These lines alone, enlarged and read again in one run: each one's (text, confidence)."""
    if not lines:
        return []
    sheet, bands = _sheet(image, lines, black_white)
    found: list[list[Word]] = [[] for _ in lines]
    for word in read(sheet, lang, 6, deadline):
        middle = word.box[1] + word.box[3] / 2
        for i, (top, bottom) in enumerate(bands):
            if top - GAP_PX / 2 <= middle < bottom + GAP_PX / 2:
                found[i].append(word)
                break
    return [(" ".join(w.text for w in ws), sum(w.conf for w in ws) / len(ws)) if ws else ("", 0.0)
            for ws in found]


def _odd(text: str) -> bool:
    """A word with a capital after a small letter, or a digit between letters: what another alphabet
    read by the Latin pack often looks like."""
    return any(re.search(r"[^\W\d_]\d+[^\W\d_]", w) or any(a.islower() and b.isupper() for a, b in itertools.pairwise(w))
               for w in text.split() if len(w) >= 3)


def _in_alphabet(text: str, lang: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    own = sum(unicodedata.name(c, "").startswith(_ALPHABETS[lang]) for c in letters)
    return len(letters) >= MIN_CHARS - 1 and own >= SCRIPT_SHARE * len(letters)


def _try_pack(image: Image.Image, lines: list[_Line], lang: str, deadline: float) -> None:
    """Read these lines with another pack; its read replaces the Latin one only when it is confident,
    mostly in its own alphabet, and (for a readable line) more confident."""
    for line, (text, conf) in zip(lines, _zoom_all(image, lines, False, deadline, lang)):
        if conf >= CONF_OK and _in_alphabet(text, lang) and (line.unread or conf > line.conf):
            line.text, line.conf, line.lang, line.unread = text, conf, lang, False


def _named_script(image: Image.Image, lines: list[_Line], deadline: float) -> str:
    """The script detection's answer for these lines together, or "" (too little text, or unsure)."""
    sheet, _ = _sheet(image, lines, False)
    code, out = run(sheet, "osd", 0, deadline, tsv=False)
    found = dict(row.split(": ", 1) for row in out.splitlines() if ": " in row)
    try:
        sure = code == 0 and float(found.get("Script confidence", 0)) >= OSD_CONF
    except ValueError:
        sure = False
    return found.get("Script", "").strip() if sure else ""


def _flat_rows(image: Image.Image) -> list[bool]:
    """For each row: is every pixel in it exactly the same colour? (A row is flat only when it holds no
    ink at all, so skipping it can never skip text.)"""
    rgb = image.convert("RGB")
    width, height = rgb.size
    if width < 2:
        return [True] * height
    diff = ImageChops.difference(rgb.crop((0, 0, width - 1, height)), rgb.crop((1, 0, width, height)))
    red, green, blue = diff.split()
    changed = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v else 0)
    column = changed.convert("F").resize((1, height), Image.Resampling.BOX)
    return [v == 0.0 for v in column.getdata()]


def _runs(flat: list[bool], min_gap: int) -> list[tuple[int, int]]:
    """The stretches (start, end) of lines that hold ink, cut wherever at least `min_gap` flat lines in a row
    sit between them. Flat lines at either edge are dropped. (Flat lines hold no ink: skipping them can never
    skip text.)"""
    runs: list[tuple[int, int]] = []
    start, gap = None, 0
    for i, is_flat in enumerate(flat):
        if is_flat:
            if start is not None:
                gap += 1
                if gap >= min_gap:
                    runs.append((start, i - gap + 1))
                    start, gap = None, 0
        else:
            if start is None:
                start = i
            gap = 0
    if start is not None:
        runs.append((start, len(flat) - gap))
    return runs


def _bands(image: Image.Image) -> list[tuple[int, int]]:
    """The window's rows that may hold text, as (top, bottom) bands. A cut is made only where at least
    `MIN_GAP_PX` rows in a row are perfectly flat (never through a line), and those flat rows aren't read."""
    height = image.height
    return [(max(0, top - BAND_PAD_PX), min(height, bottom + BAND_PAD_PX)) for top, bottom in
            _runs(_flat_rows(image), MIN_GAP_PX)]


Cell = tuple[int, int, int, int]  # left, top, right, bottom in the window's pixels


def _cells(image: Image.Image) -> list[Cell]:
    """The window cut into cells the way a page is cut: along rows that are perfectly flat for at least
    `MIN_GAP_PX`, and along columns that are flat for at least `MIN_COL_GAP_PX`, again and again inside each
    piece, until nothing more can be cut. No rule for any app: only flat colour. Every cell holds ink
    (all-flat space is never read), and a cut never goes through a line of text."""
    rgb = image.convert("RGB")
    out: list[Cell] = []

    def split(box: Cell) -> None:
        if len(out) >= MAX_CELLS:
            out.append(box)
            return
        left, top, right, bottom = box
        rows = _runs(_flat_rows(rgb.crop(box)), MIN_GAP_PX)
        if not rows:
            return
        if len(rows) > 1:
            for a, b in rows:
                split((left, top + a, right, top + b))
            return
        top, bottom = top + rows[0][0], top + rows[0][1]
        cols = _runs(_flat_rows(rgb.crop((left, top, right, bottom)).transpose(Image.Transpose.TRANSPOSE)),
                     MIN_COL_GAP_PX)
        if len(cols) > 1:
            for a, b in cols:
                split((left + a, top, left + b, bottom))
        elif cols:
            out.append((left + cols[0][0], top, left + cols[0][1], bottom))

    if rgb.width and rgb.height:
        split((0, 0, rgb.width, rgb.height))
    return [(max(0, left - BAND_PAD_PX), max(0, top - BAND_PAD_PX), min(rgb.width, right + BAND_PAD_PX),
             min(rgb.height, bottom + BAND_PAD_PX)) for left, top, right, bottom in out]


def _cell_groups(cells: list[Cell], which: list[int]) -> list[list[int]]:
    """The cells (by index) in groups; each group is stacked into one sheet and read in one run."""
    groups: list[list[int]] = []
    used = 0
    for i in which:
        if not groups or used >= CHUNK_PX:
            groups.append([])
            used = 0
        groups[-1].append(i)
        used += cells[i][3] - cells[i][1] + BAND_GAP_PX
    return groups


def _cell_sheet(image: Image.Image, boxes: list[Cell]) -> tuple[Image.Image, list[tuple[int, int]]]:
    """These cells stacked on white, a dark cell turned light: (the sheet, each cell's (top in the sheet,
    height)). Each cell's most common shade is made white too: a grey background next to the sheet's white
    makes tesseract turn the whole cell solid black, text and all."""
    width = max(r - left for left, _, r, _ in boxes) + 2 * SIDE_PX
    sheet = Image.new("L", (width, sum(b - t for _, t, _, b in boxes) + BAND_GAP_PX * (len(boxes) + 1)), 255)
    where, top = [], BAND_GAP_PX
    for box in boxes:
        cut = image.crop(box).convert("L")
        counts = cut.histogram()
        shade = counts.index(max(counts))
        if shade < 128:
            cut, shade = ImageOps.invert(cut), 255 - shade
        sheet.paste(cut.point(lambda v, s=shade: min(255, v * 255 // s)), (SIDE_PX, top))
        where.append((top, box[3] - box[1]))
        top += box[3] - box[1] + BAND_GAP_PX
    return sheet, where


# ---------------------------------------------------------------------------------------------------
# The band cache: the main read of each cell, kept in memory by the cell's exact pixels. It holds the
# words of a cell (so screen text), only in memory: never saved, never sent, gone when Clicky quits. Only a
# read that ended well is kept, and only the read: what the words mean is judged fresh at every look.

_band_store: OrderedDict[bytes, tuple[tuple[Word, ...], bool]] = OrderedDict()  # key → (words in the cell, early?)
_stats_local = threading.local()  # the counts of the check this thread is running (for the log)


class EarlyStop(Exception):
    """Enter was pressed: the early job stops before its next read (what it finished is kept)."""


def _count(name: str, n: int = 1) -> None:
    stats = getattr(_stats_local, "stats", None)
    if stats is not None:
        stats[name] = stats.get(name, 0) + n


def _pixel_key(image: Image.Image, tag: bytes = b"") -> bytes:
    """What a piece of screen is, exactly: its size, its mode and every pixel."""
    digest = hashlib.blake2b(digest_size=16)
    digest.update(tag + f"{image.mode} {image.width}x{image.height}".encode())
    digest.update(image.tobytes())
    return digest.digest()


def _band_get(key: bytes) -> tuple[tuple[Word, ...], bool] | None:
    with _cache_lock:
        kept = _band_store.get(key)
        if kept is not None:
            _band_store.move_to_end(key)
        return kept


def _band_put(key: bytes, words: tuple[Word, ...], job: Job | None) -> None:
    """Keep one cell's read. A cancelled job keeps nothing; a job notes what it added, so Esc can drop it."""
    with _cache_lock:
        if job is not None and job.cancelled.is_set():
            return
        if key not in _band_store:
            _band_store[key] = (words, job is not None)
            if job is not None:
                job.bands.add(key)
        _band_store.move_to_end(key)
        while len(_band_store) > settings.ocr_band_cache_max:
            _band_store.popitem(last=False)


def _drop_bands(keys: set[bytes]) -> None:
    with _cache_lock:
        for key in keys:
            _band_store.pop(key, None)
    keys.clear()


def _log_bands(image: Image.Image, cells: list[Cell], keys: list[bytes]) -> None:
    """One numbers-only line: how many cells the window was cut into, their sizes and a short hash of each
    one's pixels (the cache's key, so an early look's cells can be compared with the real look's). No screen
    text."""
    try:
        shown = range(min(len(cells), 40))
        logger.info("privacy: %sband cut: %d in a %dx%d px window, sizes %s, hashes %s%s",
                    "early " if current_job() is not None else "", len(cells), image.width, image.height,
                    [f"{cells[i][2] - cells[i][0]}x{cells[i][3] - cells[i][1]}" for i in shown],
                    " ".join(keys[i][:4].hex() for i in shown), " (first 40)" if len(cells) > 40 else "")
    except Exception:  # noqa: BLE001 - the log only
        logger.debug("privacy: the band log failed")


GAP_LIMITS = (0, 2, 4, 8)  # measuring only: a row or column with at most this many colour changes counts as quiet
GAP_BUCKETS = ((1, 3), (4, 7), (8, 11), (12, 15), (16, 23), (24, 10**6))  # sizes of a quiet stretch, in px


def _changes(image: Image.Image) -> list[int]:
    """For each row: how many times the colour changes between two pixels side by side (0 = one flat colour).
    Measuring only: nothing cuts with it yet."""
    width, height = image.size
    if width < 2 or height < 1:
        return [0] * height
    diff = ImageChops.difference(image.crop((0, 0, width - 1, height)), image.crop((1, 0, width, height)))
    red, green, blue = diff.split()
    changed = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v else 0)
    share = changed.convert("F").resize((1, height), Image.Resampling.BOX)
    return [round(v / 255 * (width - 1)) for v in share.getdata()]


def _quiet_sizes(changes: list[int], limit: int) -> list[int]:
    """The sizes of the quiet stretches (rows with at most `limit` changes) that sit between two rows with
    more: the gaps a cut could use. Stretches at either edge are not gaps."""
    sizes, run, seen = [], 0, False
    for n in changes:
        if n <= limit:
            run += 1
        else:
            if seen and run:
                sizes.append(run)
            seen, run = True, 0
    return sizes


def _gap_shape(changes: list[int]) -> str:
    out = []
    for limit in GAP_LIMITS:
        sizes = _quiet_sizes(changes, limit)
        out.append(f"<={limit}: " + " ".join(f"{lo}-{hi if hi < 10**6 else ''}:{sum(lo <= n <= hi for n in sizes)}"
                                             for lo, hi in GAP_BUCKETS))
    return " | ".join(out)


def _log_gaps(image: Image.Image) -> None:
    """Measuring for the finer cut: one numbers-only line of how many quiet stretches of each size sit between
    rows (and between columns) that hold ink, at several levels of 'quiet'. No pixels, no text."""
    try:
        rgb = image.convert("RGB")
        logger.info("privacy: %sgap measure in a %dx%d px window, rows [%s], columns [%s]",
                    "early " if current_job() is not None else "", rgb.width, rgb.height,
                    _gap_shape(_changes(rgb)), _gap_shape(_changes(rgb.transpose(Image.Transpose.TRANSPOSE))))
    except Exception:  # noqa: BLE001 - the log only
        logger.debug("privacy: the gap log failed")


def _slow(exc: Exception | None) -> bool:
    return isinstance(exc, OutOfTime) or (exc is not None and "time limit" in str(exc))


def _read_cells(image: Image.Image, deadline: float, picture: bool = False) -> tuple[
        list[_Line], list[tuple[int, int, int, int]], list[tuple[int, int, int, int]], list[Cell]]:
    """The window's lines from one main read (the Latin pack) of its cells, in the window's own pixels. A cell
    whose pixels were read before (by an early job or an earlier look) is not read again; the others are read
    in groups. Cells whose read failed or ran out of time are returned as boxes (blacked, never sent
    unchecked). Only when no cell could be read at all does this raise, so no screenshot is sent. Returns
    (lines, failed cells, crashed cells, all cells). `picture`: the whole-picture check. The look's time
    running out then blacks only the cells not read yet (the stuck one and those after it) and the rest is
    kept; only when not one cell was read does it raise. An unexpected error in a read blacks the cells of
    that one run (once, no retry) and lands in the crashed cells; the window check lets such an error go up."""
    rgb = image.convert("RGB")
    cells = _cells(rgb)
    keys = [_pixel_key(rgb.crop(c), b"cell ") for c in cells]
    _log_bands(rgb, cells, keys)
    _log_gaps(rgb)
    _count("total", len(cells))
    job = current_job()
    have: dict[int, tuple[Word, ...]] = {}
    missed: list[int] = []
    for i, key in enumerate(keys):
        kept = _band_get(key)
        if kept is None:
            missed.append(i)
        else:
            have[i] = kept[0]
            _count("reused")
            _count("reused_early", kept[1])
    failed: list[tuple[int, int, int, int]] = []
    crashed: list[tuple[int, int, int, int]] = []
    last: OcrError | None = None
    for group in _cell_groups(cells, missed):
        if job is not None and job.finishing.is_set():
            raise EarlyStop  # Enter: what is read stays kept; the look reads the rest itself
        sheet, where = _cell_sheet(rgb, [cells[i] for i in group])
        try:
            found = read(sheet, "Latin", MAIN_PSM, deadline)
        except OcrError as exc:
            if str(exc) in ("cancelled", "stopped") or (job is not None and job.cancelled.is_set()):
                raise
            last = exc
            _count("backstop" if _slow(exc) else "failed", len(group))
            failed.extend((c[0], c[1], c[2] - c[0], c[3] - c[1]) for c in (cells[i] for i in group))
            continue
        except Exception as exc:  # a bug in one read: those cells are blacked, nothing else
            if not picture:
                raise
            logger.error("privacy: a cell read crashed, %d cell(s) blacked, no retry: %s", len(group),
                         describe_crash(exc))
            last = OcrError("cell_error")
            _count("failed", len(group))
            crashed.extend((c[0], c[1], c[2] - c[0], c[3] - c[1]) for c in (cells[i] for i in group))
            continue
        per: dict[int, list[Word]] = {i: [] for i in group}
        for word in found:
            middle = word.box[1] + word.box[3] / 2
            for i, (sheet_top, height) in zip(group, where):
                if sheet_top - BAND_GAP_PX / 2 <= middle < sheet_top + height + BAND_GAP_PX / 2:
                    x, y, w, h = word.box
                    per[i].append(replace(word, box=(x - SIDE_PX, y - sheet_top, w, h)))
                    break
        for i in group:
            have[i] = tuple(per[i])
            _band_put(keys[i], have[i], job)
            _count("read")
    # Every cell holds ink. One with no word of MIN_CHARS or more that was read surely (now or remembered)
    # was not checked: check_region blacks it if it holds writing. Handed over per thread.
    _stats_local.bare = [(c[0], c[1], c[2] - c[0], c[3] - c[1]) for i, c in enumerate(cells) if i in have
                         and not any(_chars(w.text) >= MIN_CHARS and w.conf >= CONF_OK for w in have[i])]
    if cells and not have and last is not None and (not _slow(last) or picture):
        raise last  # tesseract can't run, or (picture) not one cell was read: nothing was checked, nothing is sent
    words: list[Word] = []
    for i, cell_words in sorted(have.items()):
        left, top = cells[i][0], cells[i][1]
        for word in cell_words:
            x, y, w, h = word.box
            block, par, line = word.line
            words.append(replace(word, box=(x + left, y + top, w, h), line=(block + i * 1_000_000, par, line)))
    _stats_local.words = [(w.text, w.box) for w in words]  # for the local model (check_region), per thread
    return [li for li in _lines(words) if li.text], failed, crashed, cells


def warm_cells(image: Image.Image, deadline: float) -> dict[str, int]:
    """The early read of the one picture: cut it into cells and read the ones not known yet, so a look can
    reuse the cells whose pixels are the same. Runs no rule and returns counts only (total, read, reused).
    Being told to finish or to halt is a normal end; a cancel or a failed read raises."""
    job = current_job()
    stats: dict[str, int] = {}
    _stats_local.stats = stats
    try:
        _read_cells(image, deadline, picture=True)
    except EarlyStop:
        pass
    except OcrError:
        if job is None or job.cancelled.is_set() or not job.halted.is_set():
            raise
    finally:
        _stats_local.stats = None
    return stats


def _risky(line: _Line) -> bool:
    """A line read with middling confidence that could be hiding something private: a listed or near-miss
    word, four digits in a row, a web or email address, or a look-alike of another alphabet."""
    text = line.text
    return bool(word_lists.privacy_hits(text) or word_lists.weak_hits(text) or _URL.search(text)
                or _EMAIL.search(text) or DIGIT_RUN.search(text) or _near_miss(text) or _odd(text))


def _address_hit(image: Image.Image, deadline: float, rules: _Rules) -> tuple[str, tuple[int, int, int, int] | None]:
    """(why the page's own address, in the browser's top strip, makes the window private, the box of its
    line), or ("", None). The box is None only when the words carried no usable position."""
    strip = image.crop((0, 0, image.width, min(rules.strip_px, image.height)))
    key = _pixel_key(strip.convert("RGB"), b"strip ")
    kept = _band_get(key)
    _count("total")
    if kept is not None:
        _count("reused")
        _count("reused_early", kept[1])
        found = kept[0]
    else:
        found = tuple(read(strip, "Latin", 6, deadline))
        _band_put(key, found, current_job())
        _count("read")
    for word in found:
        if not (_HOST.search(word.text) or "/" in word.text):
            continue
        category = check.address_category(word.text)
        if not category:
            continue
        categories = {category} | {c for c, _ in word_lists.privacy_hits(re.sub(r"[^\w]+", " ", word.text))}
        listed = sorted(categories & (rules.address | {word_lists.UNREADABLE}))
        if listed:
            same_line = [o.box for o in found if o.line == word.line and o.box[2] > 0 and o.box[3] > 0]
            box = _union(same_line) if same_line and word.box[2] > 0 and word.box[3] > 0 else None
            return f"the page's address ({listed[0]})", box
    return "", None


def _chars(text: str) -> int:
    return sum(not c.isspace() for c in text)


def _one_off(a: str, b: str) -> bool:
    """Exactly one letter changed, missing or added."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((i for i in range(len(a)) if a[i] != b[i]), len(a))
    return a[i + (len(a) == len(b)):] == b[i + 1:]


def _near_miss(text: str) -> bool:
    listed = {p.entry.words[0] for p in word_lists.privacy_entries()
              if p.category != word_lists.WEAK and len(p.entry.words) == 1 and len(p.entry.words[0]) >= NEAR_MISS_MIN}
    return any(len(w) >= NEAR_MISS_MIN - 1 and any(_one_off(w, want) for want in listed)
               for w in word_lists.normalize(text).split())


def _address_categories(text: str) -> set[str]:
    """The categories of the web addresses in this text."""
    found: set[str] = set()
    for token in _URL.findall(text):
        category = check.address_category(token)
        if category:
            found.add(category)
            found |= {c for c, _ in word_lists.privacy_hits(re.sub(r"[^\w]+", " ", token))}
    return found


def _patterns_in(rows: list[list[_Line]], texts: dict[int, str]) -> list[tuple[str, list[_Line]]]:
    """Each pattern hit over the rows' text (so a label above its number counts): (kind, its lines).
    `texts` replaces a line's text (its second read). Secret file names are for titles only."""
    pieces: list[str] = []
    spans: list[tuple[int, int, _Line]] = []
    at = 0
    for row in rows:
        for n, line in enumerate(row):
            if n:
                pieces.append(" ")
                at += 1
            text = texts.get(id(line), line.text)
            pieces.append(text)
            spans.append((at, at + len(text), line))
            at += len(text)
        pieces.append("\n")
        at += 1
    found = []
    for hit in patterns.find("".join(pieces)):
        if hit.kind == patterns.UNREADABLE:
            raise OcrError("the number rules couldn't be read")
        if hit.kind != patterns.SECRET_FILE:
            found.append((hit.kind, [li for a, b, li in spans if a < hit.end and hit.start < b]))
    return found


def _dot_row_box(image: Image.Image, line: _Line, rules: _Rules) -> tuple[int, int, int, int] | None:
    """Where the typed-password row (4+ equal, round, evenly spaced blobs) is, below this line or beside it, as
    (x, y, width, height) in the image's pixels; None when there is none."""
    below, width, _, _, _ = rules.dot_geometry
    x, y, w, h = line.box
    right = x + width
    boxes = (
        (x - MARGIN_PX, y + h + 2, right, y + h + below),
        (x + w + 2, y - MARGIN_PX, right, y + h + MARGIN_PX))
    for box in (_clamped(b, image.size) for b in boxes):
        found = _dots_where(image.crop(box), rules)
        if found is not None:
            return (box[0] + found[0], box[1] + found[1], found[2] - found[0], found[3] - found[1])
    return None


def _dots_where(area: Image.Image, rules: _Rules) -> tuple[int, int, int, int] | None:
    """The box (left, top, right, bottom, in this area) of a row of password dots, or None."""
    _, _, smallest, largest, likeness = rules.dot_geometry
    if area.width < 1 or area.height < 1:
        return None
    area = area.convert("L")
    if statistics.median(area.resize((32, 8)).getdata()) < 128:
        area = ImageOps.invert(area)
    dark = area.point(lambda v: 255 if v < 110 else 0)
    columns = dark.resize((dark.width, 1), Image.BOX).point(lambda v: 255 if v > 0 else 0)
    cells = list(columns.getdata())
    runs, start = [], None
    for i, on in enumerate(cells + [0]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            runs.append((start, i))
            start = None
    blobs = []
    for left, right in runs:
        if not smallest <= right - left <= largest:
            continue
        _, top, _, bottom = dark.crop((left, 0, right, dark.height)).getbbox() or (0, 0, 0, 0)
        if smallest <= bottom - top <= largest:
            blobs.append((left, right, top, bottom))
    need = int(rules.dots.pattern.rsplit("{", 1)[1].split(",")[0])
    for first in range(len(blobs)):
        group = [blobs[first]]
        for nxt in blobs[first + 1:]:
            if nxt[0] - group[-1][1] > 2 * largest:
                break
            group.append(nxt)
        sizes = [g[1] - g[0] for g in group] + [g[3] - g[2] for g in group]
        centres = [(g[2] + g[3]) / 2 for g in group]
        steps = [b[0] - a[0] for a, b in itertools.pairwise(group)]
        if (len(group) >= need and max(sizes) <= likeness * min(sizes) and max(centres) - min(centres) <= smallest
                and (not steps or max(steps) <= likeness * min(steps))):
            return (group[0][0], min(g[2] for g in group), group[-1][1], max(g[3] for g in group))
    return None


def _lowered(lines: list[_Line], rules: _Rules) -> bool:
    """A textbook, code, an application form or technical text: weak words are ignored here."""
    text = " " + " ".join(word_lists.normalize(li.text) for li in lines if not li.unread) + " "
    return sum(f" {marker} " in text for marker in rules.markers) >= rules.needed


# Why a spot may be offered to the user (to unhide for later prompts): the only three ways of hiding that mean
# "not sure". Everything else that blacks is final.
ASK_FAINT = "too faint to read"
ASK_NUMBER = "long number it can't check"
ASK_UNSURE = "not sure what it says"
ASK_EMPTY = "nothing it can read"
MODEL_RULE = "local model"  # the rule name of what the local model found (pii.py)
BARE = "nothing read"  # the rule name of a piece with writing blacked because no word in it was read


def _touches(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """Do two (x, y, width, height) boxes overlap or touch? An empty box touches nothing."""
    if min(a[2], a[3], b[2], b[3]) <= 0:
        return False
    return a[0] <= b[0] + b[2] and b[0] <= a[0] + a[2] and a[1] <= b[1] + b[3] and b[1] <= a[1] + a[3]


def _may_ask(line: _Line, rules: _Rules) -> bool:
    """May this unsure line's spot be offered? Not when its own text already looks like something private:
    a number pattern, a listed word (or one a letter off), or a row of dots. Only removes offers."""
    text = line.text
    return not (patterns.find(text) or word_lists.privacy_hits(text) or _near_miss(text) or rules.dots.search(text))


def _near_sensitive(rows: list[list[_Line]], rules: _Rules) -> set[int]:
    """The lines (by id) within `rules.lines` rows of a sensitive label or a row of dots, however badly
    either was read: no offer for them."""
    out: set[int] = set()
    for i, row in enumerate(rows):
        if any(rules.dots.search(li.text) or {c for c, _ in word_lists.privacy_hits(li.text)} & rules.strong
               for li in row):
            out.update(id(li) for near in rows[max(0, i - rules.lines):i + rules.lines + 1] for li in near)
    return out


def _sensitive_spans(rows: list[list[_Line]], rules: _Rules) -> list[tuple[float, float]]:
    """The heights (top, bottom) near a sensitive label or a row of dots, where a piece with nothing read is
    not offered. It has no line of its own, so "near" is by height: `_near_sensitive`'s rows, stretched by
    that many line spacings, which also covers the space under a label that is the last text there."""
    out: list[tuple[float, float]] = []
    for i, row in enumerate(rows):
        if any(rules.dots.search(li.text) or {c for c, _ in word_lists.privacy_hits(li.text)} & rules.strong
               for li in row):
            near = [li for r in rows[max(0, i - rules.lines):i + rules.lines + 1] for li in r]
            reach = rules.lines * APART * max(li.box[3] for li in row)
            out.append((min(li.box[1] for li in near) - reach, max(li.box[1] + li.box[3] for li in near) + reach))
    return out


def _add_bare(bare: list[tuple[int, int, int, int]], lines: list[_Line], rows: list[list[_Line]], near: set[int],
              rules: _Rules, boxes: list, asks: tuple, strong_boxes: list) -> tuple[list, tuple]:
    """Black every piece with nothing read, and offer it like an unsure spot: one offer for the whole piece,
    taking over the unsure offers inside it. A piece that looks private (near a sensitive label, its own
    unsure text looks private, or something else blacks part of it) is not offered, nor is anything in it."""
    spans = _sensitive_spans(rows, rules)
    boxes, asks = list(boxes), list(asks)
    for piece in bare:
        left, top, width, height = piece
        inside = [li for li in lines if left <= li.box[0] + li.box[2] / 2 < left + width
                  and top <= li.box[1] + li.box[3] / 2 < top + height]
        private = (any(id(li) in near or not _may_ask(li, rules) for li in inside)
                   or any(top < b and top + height > a for a, b in spans))
        touching = [b for b in boxes if _touches(b, piece)]
        mine = [a for a in asks if a[0] in touching]
        asks = [a for a in asks if a not in mine]
        offered = {a[0] for a in mine}
        solid = [b for b in touching if b not in offered] + [b for b in strong_boxes if _touches(b, piece)]
        if private or solid:
            boxes.append(piece)
            continue
        whole = _union([piece, *offered])
        boxes = [b for b in boxes if b not in touching] + [whole]
        asks.append((whole, mine[0][1] if mine else ASK_EMPTY, whole))
    return boxes, tuple(asks)


def _log_rules(by_rule: dict[str, list[int]], text_px: int = 0) -> None:
    """One numbers-only line: for each rule that blacked something, how many spots and how many pixels
    (and the text area they are measured against). It says which rule moved the hidden share."""
    if by_rule:
        logger.info("privacy: %sblacked by rule: %s; text area %d px", "early " if current_job() is not None else "",
                    ", ".join(f"{rule} {n} spot(s) {px} px" for rule, (n, px) in sorted(by_rule.items())), text_px)


def _cover(box: tuple[int, int, int, int], cells: list[Cell], size: tuple[int, int], pad: int | None = None,
           ) -> tuple[int, int, int, int]:
    """A strong finding's box: this line's box (x, y, width, height) grown by one text-line height (its own,
    or `pad`) on each side, cut back to the cell its middle sits in (a cell is a piece of the picture with
    flat space round it) and to the picture. Returned as (x, y, width, height)."""
    x, y, w, h = box
    pad = h if pad is None else pad
    left, top, right, bottom = x - pad, y - pad, x + w + pad, y + h + pad
    middle = (x + w / 2, y + h / 2)
    cell = next((c for c in cells if c[0] <= middle[0] < c[2] and c[1] <= middle[1] < c[3]), None)
    if cell is not None:
        left, top, right, bottom = max(left, cell[0]), max(top, cell[1]), min(right, cell[2]), min(bottom, cell[3])
    left, top, right, bottom = _clamped((left, top, right, bottom), size)
    return (left, top, right - left, bottom - top)


def _with_writing(image: Image.Image, pieces: list[tuple[int, int, int, int]],
                  deadline: float) -> list[tuple[int, int, int, int]]:
    """Of the pieces with nothing read, those that hold writing, or that the detector can't tell about.
    Plain shapes are left alone. Its yes or no is remembered by the piece's exact pixels."""
    rgb = image.convert("RGB")
    out, unknown = [], 0
    for piece in pieces:
        left, top, width, height = piece
        cut = rgb.crop((left, top, left + width, top + height))
        key = _pixel_key(cut, b"writing ")
        with _cache_lock:
            found = _writing_store.get(key)
            if found is not None:
                _writing_store.move_to_end(key)
        if found is None:
            found = textfind.has_writing(cut, deadline)
            if found is None:
                unknown += 1
            else:
                with _cache_lock:
                    _writing_store[key] = found
                    while len(_writing_store) > settings.ocr_band_cache_max:
                        _writing_store.popitem(last=False)
        if found is not False:
            out.append(piece)
    if pieces:
        logger.info("privacy: nothing read in %d piece(s): %d with writing, %d couldn't be told, %d left",
                    len(pieces), len(out) - unknown, unknown, len(pieces) - len(out))
    return out


def check_region(image: Image.Image, deadline: float, browser: bool = False, picture: bool = False) -> Region:
    """Read one window's pixels and say what to black and whether the whole window is private. `browser`:
    its top strip is read for the address. `picture`: the whole-picture check reads it (see `_read_cells`).
    Raises OcrError when any read fails (nothing is sent)."""
    rules = _window_rules()
    if not patterns.rules_readable():
        raise OcrError("the number rules couldn't be read")
    address, address_box = _address_hit(image, deadline, rules) if browser else ("", None)
    _stats_local.bare = []
    _stats_local.words = []
    lines, failed, crashed, cells = _read_cells(image, deadline, picture)
    words = list(_stats_local.words)
    bare = _with_writing(image, list(_stats_local.bare), deadline)
    boxes: list[tuple[int, int, int, int]] = list(failed) + list(crashed)
    used: set[str] = {"band not read"} if failed else set()
    if crashed:
        used.add("cell_error")
    lost_px = sum(w * h for _, _, w, h in failed + crashed)
    strong_boxes: list[tuple[int, int, int, int]] = []
    unboxed = [0]
    by_rule: dict[str, list[int]] = {}  # rule → [how many spots, their area]: for the log, numbers only

    def tally(rule: str, box: tuple[int, int, int, int]) -> None:
        entry = by_rule.setdefault(rule, [0, 0])
        entry[0] += 1
        entry[1] += max(0, box[2]) * max(0, box[3])

    if failed:
        by_rule["band not read"] = [len(failed), sum(w * h for _, _, w, h in failed)]
    if crashed:
        by_rule["cell_error"] = [len(crashed), sum(w * h for _, _, w, h in crashed)]
    for line in lines:  # the main read is all there is: a line it isn't sure of is blacked, alone
        if _chars(line.text) >= MIN_CHARS and line.conf < CONF_OK:
            line.unread = True
    strong: list[str] = [address] if address else []
    if address:
        strong_boxes.extend([_cover(address_box, cells, image.size)] if address_box else [])
        unboxed[0] += address_box is None
    if bare:
        used.add(BARE)
        for piece in bare:
            tally(BARE, piece)
    if not lines:
        _log_rules(by_rule)
        boxes, asks = _add_bare(bare, [], [], set(), rules, boxes, (), strong_boxes)
        return Region(tuple(boxes), address, tuple(sorted(used)), 0, 0, lost_px, lost_px, tuple(strong_boxes),
                      unboxed[0], asks)
    rows = _rows(lines)
    lowered = _lowered(lines, rules)
    strip = rules.strip_px if browser else 0

    def black_block(line: _Line, rule: str) -> None:
        boxes.append(_union([li.box for li in lines if li.block == line.block]))
        used.add(rule)
        tally(rule, boxes[-1])

    def around(i: int, far: int = 1) -> list[_Line]:
        return [li for row in rows[max(0, i - far):i + far + 1] for li in row]

    def found_strong(reason: str, parts: list[tuple[int, int, int, int]],
                     dots: tuple[tuple[int, int, int, int], int] | None = None) -> None:
        """A strong finding and the boxes it hides: the lines it is made of, each padded and cut to its cell,
        and a row of dots (its box, the label's line height as the padding)."""
        strong.append(reason)
        strong_boxes.extend(_cover(part, cells, image.size) for part in parts)
        if dots is not None:
            strong_boxes.append(_cover(dots[0], cells, image.size, dots[1]))
        unboxed[0] += not parts and dots is None

    def block_of(line: _Line) -> list[tuple[int, int, int, int]]:
        return [li.box for li in lines if li.block == line.block]

    def evidence(line: _Line) -> bool:
        """May this line count towards hiding the window? Not unreadable, not a tab or a bookmark."""
        return not line.unread and line.box[1] + line.box[3] / 2 >= strip

    listed: set[int] = set()
    for _, where in _patterns_in(rows, {}):
        for line in where:
            black_block(line, "listed number")
            listed.add(id(line))

    soft: dict[int, tuple[_Line, str]] = {}  # index in `boxes` → (line, why): blacked only for being unsure

    def black_alone(line: _Line, rule: str) -> None:
        x, y, w, h = line.box
        soft[len(boxes)] = (line, ASK_NUMBER if rule == "unclear number" else ASK_UNSURE)
        boxes.append((x - MARGIN_PX, y - MARGIN_PX, w + 2 * MARGIN_PX, h + 2 * MARGIN_PX))
        used.add(rule)
        tally(rule, boxes[-1])

    unsure: list[_Line] = [li for li in lines if li.unread]
    for line in lines:
        if line.unread:
            continue
        if line.conf < DOUBTFUL_CONF and _risky(line):
            black_alone(line, "unclear text")  # it stays in the checks below too: a phrase may still hide the window
            unsure.append(line)
        elif sum(c.isdigit() for c in line.text) >= CARD_LIKE and id(line) not in listed:
            black_alone(line, "unclear number")  # a card read with one wrong digit fails its checksum
            unsure.append(line)
    suspicious = [li for li in lines if not li.unread and (
        word_lists.privacy_hits(li.text) or word_lists.weak_hits(li.text) or _URL.search(li.text)
        or _near_miss(li.text) or sum(c.isdigit() for c in li.text) >= CARD_LIKE)]
    reads: dict[int, tuple[str, float]] = {id(li): (li.text, li.conf) for li in suspicious}
    second: dict[int, str] = {}
    for i, row in enumerate(rows):
        for line in row:
            if rules.dots.search(line.text):
                black_block(line, "password dots")
                found_strong("password dots", block_of(line) + [  # and the label line above it (or beside it)
                    li.box for row in rows[max(0, i - 1):i + 1] for li in row])
            if line.unread:  # only itself, whatever is near it
                x, y, w, h = line.box
                soft[len(boxes)] = (line, ASK_FAINT)
                boxes.append((x - MARGIN_PX, y - MARGIN_PX, w + 2 * MARGIN_PX, h + 2 * MARGIN_PX))
                used.add("unreadable spot")
                tally("unreadable spot", boxes[-1])
                continue
            if id(line) not in reads:
                continue
            again, conf = reads[id(line)]
            phrases = word_lists.privacy_hits(line.text)
            categories = {c for c, _ in phrases + word_lists.privacy_hits(again)}
            dots = _dot_row_box(image, line, rules) if categories and evidence(line) else None
            if dots is not None:
                black_block(line, "password dots")
                found_strong("password dots", block_of(line), (dots, line.box[3]))
            medium = categories - rules.weak if lowered else categories
            if medium:
                black_block(line, "phrase")
            elif not categories and conf < CONF_OK and _near_miss(line.text):
                black_block(line, "unclear phrase")
            address_found = _address_categories(line.text) | _address_categories(again)
            if address_found - rules.weak if lowered else address_found:
                black_block(line, "address on the page")
            if not lowered and word_lists.weak_hits(line.text):
                for other in around(i):
                    texts = (other.text, again) if other is line else (other.text,)
                    if not other.unread and any(patterns.money_number(t) for t in texts):
                        black_block(line, "money")
                        black_block(other, "money")
            if word_lists.UNREADABLE in categories:
                found_strong("a word list couldn't be read", block_of(line))
            hard = sorted(categories & rules.strong)
            if hard and evidence(line):
                numbers = [other for other in around(i, rules.lines) if evidence(other) and any(
                    patterns.long_number(text, rules.min_digits) for text in (other.text, second.get(id(other), "")))]
                if numbers:
                    found_strong(f"{hard[0]} phrase next to a number",
                                 block_of(line) + [box for other in numbers for box in block_of(other)])
    if second:  # a number only the second read got right
        for _, where in _patterns_in(rows, second):
            for line in where:
                black_block(line, "listed number")
    # The local model reads the same words; what either finds is blacked. Before the offers below are
    # worked out, so a spot it found is never offered to be shown.
    job = current_job()
    model = pii.find(words, deadline, job.cancelled.is_set if job is not None else lambda: False)
    for box in model or ():
        boxes.append(box)
        used.add(MODEL_RULE)
        tally(MODEL_RULE, box)
    area = sum(li.box[2] * li.box[3] for li in lines)
    _log_rules(by_rule, area)
    near = _near_sensitive(rows, rules)
    offered = {i for i, (line, _) in soft.items() if id(line) not in near and _may_ask(line, rules)}
    clear = [box for i, box in enumerate(boxes) if i not in offered] + strong_boxes
    asks = tuple(dict.fromkeys(
        (boxes[i], soft[i][1], soft[i][0].box) for i in sorted(offered)
        if not any(_touches(boxes[i], other) for other in clear)))
    boxes, asks = _add_bare(bare, lines, rows, near, rules, boxes, asks, strong_boxes)
    return Region(tuple(dict.fromkeys(boxes)), strong[0] if strong else "", tuple(sorted(used)), len(lines),
                  len(unsure), sum(li.box[2] * li.box[3] for li in unsure) + lost_px, area + lost_px,
                  tuple(dict.fromkeys(strong_boxes)), unboxed[0], asks, model is None)


# ---------------------------------------------------------------------------------------------------
# The cache

CACHE_WINDOWS = 20  # at most this many windows' last answers
_cache: OrderedDict[int, tuple[tuple, Region]] = OrderedDict()  # frame id → (key, answer)
_cache_lock = threading.Lock()
_writing_store: OrderedDict[bytes, bool] = OrderedDict()  # a piece's pixel key → does it hold writing


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _band_store.clear()
        _writing_store.clear()
        _early_tiles.clear()


def _store(frame_id: int, key: tuple, found: Region) -> None:
    """Keep a window's answer (the caller holds `_cache_lock`)."""
    _cache[frame_id] = (key, found)
    _cache.move_to_end(frame_id)
    while len(_cache) > CACHE_WINDOWS:
        _cache.popitem(last=False)


def _kept(frame_id: int, key: tuple) -> Region | None:
    with _cache_lock:
        kept = _cache.get(frame_id)
        if kept is not None and kept[0] == key:
            _cache.move_to_end(frame_id)
            return kept[1]
    return None


# ---------------------------------------------------------------------------------------------------
# Why a look re-reads what the early read finished (a log only; it changes nothing). The early job keeps,
# per window, one short hash per tile of the screen image (never a pixel); a real look that misses the
# cache compares its own tiles with them and logs how much changed and where. Numbers and yes/no only.

TILE_PX = 16
_early_tiles: OrderedDict[int, tuple] = OrderedDict()  # frame id → (area, {tile: (digest, width, height)})


def _tile_map(pixels: Image.Image, area: tuple[int, int, int, int]) -> tuple:
    """(the window's area on the image, a hash of every TILE_PX tile of the image grid inside it)."""
    left, top, right, bottom = area
    tiles: dict[tuple[int, int], tuple[bytes, int, int]] = {}
    for ty in range(top // TILE_PX, (bottom - 1) // TILE_PX + 1):
        for tx in range(left // TILE_PX, (right - 1) // TILE_PX + 1):
            x0, y0 = max(left, tx * TILE_PX), max(top, ty * TILE_PX)
            x1, y1 = min(right, (tx + 1) * TILE_PX), min(bottom, (ty + 1) * TILE_PX)
            cut = pixels.crop((x0 - left, y0 - top, x1 - left, y1 - top))
            tiles[(tx, ty)] = (hashlib.blake2b(cut.tobytes(), digest_size=8).digest(), x1 - x0, y1 - y0)
    return area, tiles


def _log_changed(frame_id: int, pixels: Image.Image, area: tuple[int, int, int, int],
                 own: tuple[tuple[int, int, int, int], ...]) -> None:
    """One numbers-only line when this window's pixels differ from what the early job read: the share of the
    window's pixels that changed (in whole tiles), the box of the changed tiles on the screen image, and
    whether that box overlaps one of Clicky's own windows. Never raises, never keeps a pixel."""
    try:
        with _cache_lock:
            before = _early_tiles.pop(frame_id, None)  # used once: a later look compares with its own early
        if before is None:
            return
        old_area, old = before
        _, new = _tile_map(pixels, area)
        changed, total = 0, 0
        box: list[int] | None = None
        for tile in old.keys() | new.keys():
            a, b = old.get(tile), new.get(tile)
            total += max(a[1] * a[2] if a else 0, b[1] * b[2] if b else 0)
            if a == b:
                continue
            changed += max(a[1] * a[2] if a else 0, b[1] * b[2] if b else 0)
            x0, y0 = tile[0] * TILE_PX, tile[1] * TILE_PX
            if box is None:
                box = [x0, y0, x0 + TILE_PX, y0 + TILE_PX]
            else:
                box = [min(box[0], x0), min(box[1], y0), max(box[2], x0 + TILE_PX), max(box[3], y0 + TILE_PX)]
        if box is None:
            logger.info("privacy: window %d: the early read's tiles match but the window's key differs", frame_id)
            return
        hull = (min(old_area[0], area[0]), min(old_area[1], area[1]), max(old_area[2], area[2]),
                max(old_area[3], area[3]))
        box = [max(box[0], hull[0]), max(box[1], hull[1]), min(box[2], hull[2]), min(box[3], hull[3])]
        hits = any(x < box[2] and box[0] < x + w and y < box[3] and box[1] < y + h for x, y, w, h in own)
        logger.info("privacy: window %d changed since the early read: %.1f%% of its pixels, box %d,%d %dx%d "
                    "(16 px tiles), overlaps a Zov window: %s", frame_id, 100.0 * changed / max(1, total),
                    box[0], box[1], box[2] - box[0], box[3] - box[1], "yes" if hits else "no")
    except Exception:  # noqa: BLE001 - the log only
        logger.debug("privacy: the changed-pixels log failed")



def _cached_region(frame_id: int, pixels: Image.Image, deadline: float, browser: bool,
                   area: tuple[int, int, int, int] | None = None,
                   own: tuple[tuple[int, int, int, int], ...] = ()) -> tuple[Region, bool]:
    """(`check_region`, or the window's last answer when its size and every pixel are the same; and
    whether it came from the cache). An early job stages what it reads; a real look that misses while an
    early job runs waits for it (up to `deadline`) before reading the window itself."""
    key = (pixels.size, browser, hashlib.blake2b(pixels.tobytes()).digest())
    job = current_job()
    found = _kept(frame_id, key)
    if found is None and job is None:
        _wait_for_early(deadline)
        found = _kept(frame_id, key)
    if found is not None:
        if job is not None:
            job.cached += 1
        return found, True
    if job is None and area is not None:
        _log_changed(frame_id, pixels, area, own)  # a real look that must read: why? (log only)
    found = check_region(pixels, deadline, browser)  # a failure raises and keeps nothing
    if "band not read" in found.rules:  # some cells were blacked unread (stuck or out of time): not kept whole,
        return found, False  # so the next look reads just those cells (the others are in the band cache)
    if found.rules_only:  # the local model didn't answer: not kept, so the next look asks it again
        return found, False
    if job is not None:
        if job.cancelled.is_set():
            raise OcrError("cancelled")
        job.staged[frame_id] = (key, found)
        if area is not None:
            try:
                job.staged_tiles[frame_id] = _tile_map(pixels, area)
            except Exception:  # noqa: BLE001 - the log's data only
                logger.debug("privacy: the tile map failed")
        job.read += 1
    else:
        with _cache_lock:
            _store(frame_id, key, found)
    return found, False


# ---------------------------------------------------------------------------------------------------
# The whole look: each painted window's visible pixels, read and judged


@dataclass(frozen=True)
class Screen:
    image: Image.Image  # the masked image with this check's blackouts
    private: dict[int, str]  # frame id → why that window turned out private
    unseen: frozenset[int]  # unread-inside windows with no visible pixel: nothing was checked for them
    blacked: bool  # something was blacked here
    spots: int = 0  # how many blackout boxes this check painted (a whole window counts as one); for the log
    unclear: bool = False  # something was blacked because the text wasn't clear enough to be sure
    other: bool = False  # something was blacked for another reason (a private phrase or number, a window)
    # Unsure spots: (ltrb box in the image, mask of the pixels it blacked, why, the line's ltrb box).
    asks: tuple = field(default=(), repr=False, compare=False)


def _visible(look: check.Look, index: int, size: tuple[int, int]) -> Image.Image:
    """Where the window at `index` shows: its box, minus every window drawn above it."""
    shown = Image.new("L", size, 0)
    draw = ImageDraw.Draw(shown)

    def fill(box: tuple[int, int, int, int], value: int, grow: int = 0) -> None:
        left, top = box[0] - look.origin[0] - grow, box[1] - look.origin[1] - grow
        right, bottom = left + box[2] + 2 * grow, top + box[3] + 2 * grow
        if right > left and bottom > top:
            draw.rectangle((left, top, right - 1, bottom - 1), fill=value)

    fill(look.verdicts[index].box, 255)
    for v in look.verdicts[index + 1:]:
        if v.box is not None and not v.desktop:
            fill(v.box, 0, mask.MARGIN_PX if v.verdict == check.PRIVATE else 0)
    return shown


def check_screen(image: Image.Image, look: check.Look) -> Screen:
    """OCR every painted window, topmost first. A window the deadline leaves unfinished is black (and
    private when its inside wasn't read); when none finished, or any read fails, OcrError."""
    deadline = look.deadline if look.deadline is not None else time.monotonic() + settings.ocr_timeout_s
    out = image.convert("RGB").copy()
    private: dict[int, str] = {}
    unseen: set[int] = set()
    started = time.monotonic()
    times: list[tuple[int, int, int, float, str]] = []  # (frame id, width, height, seconds, how): numbers only
    stopped = False
    stats: dict[str, int] = {}
    _stats_local.stats = stats
    try:
        return _check_windows(image, look, deadline, out, private, unseen, times)
    except BaseException:
        stopped = True  # an error ended the check (the caller sends nothing)
        raise
    finally:
        _stats_local.stats = None
        _log_windows(times, time.monotonic() - started, stopped, stats)


def _log_windows(times: list[tuple[int, int, int, float, str]], total: float, stopped: bool = False,
                 stats: dict[str, int] | None = None) -> None:
    """The timing lines of one OCR check: numbers and a how-word only, never screen text. An early job
    logs the same lines with an "early" mark; a real look adds the one `early: N cached, M re-read` line."""
    early = current_job() is not None
    mark = "early " if early else ""
    for frame_id, width, height, seconds, how in times:
        logger.info("privacy: %socr window: id %d, %dx%d px, %.2f s, %s", mark, frame_id, width, height, seconds, how)
    if times:
        frame_id, width, height, seconds, how = max(times, key=lambda t: t[3])
        logger.info("privacy: %socr timing: %d window(s), slowest id %d (%dx%d px, %.2f s, %s), total %.2f s",
                    mark, len(times), frame_id, width, height, seconds, how, total)
    elif stopped:
        logger.info("privacy: %socr timing: stopped before the first window finished, total %.2f s", mark, total)
    else:
        logger.info("privacy: %socr timing: no window to read, total %.2f s", mark, total)
    if stats and stats.get("total"):
        reused, from_early = stats.get("reused", 0), stats.get("reused_early", 0)
        odd = (f", {stats['failed']} not read" if stats.get("failed") else "")
        if early:
            logger.info("privacy: early bands: %d total, %d already known, %d read, %d blacked by backstop%s",
                        stats["total"], reused, stats.get("read", 0), stats.get("backstop", 0), odd)
        else:
            logger.info("privacy: bands: %d total, %d reused from early, %d re-read, %d blacked by backstop%s%s",
                        stats["total"], from_early, stats.get("read", 0), stats.get("backstop", 0),
                        f", {reused - from_early} reused from earlier looks" if reused > from_early else "", odd)
    elif not early and times:
        logger.info("privacy: bands: none cut (every window was answered whole from the cache)")
    if not early:
        cached = sum(1 for t in times if t[4] == "cached")
        logger.info("privacy: early: %d cached, %d re-read", cached, len(times) - cached)


def _check_windows(image: Image.Image, look: check.Look, deadline: float, out: Image.Image,
                   private: dict[int, str], unseen: set[int], times: list) -> Screen:
    done, late, blacked, painted_spots = 0, False, False, 0
    seen = {"lines": 0, "unsure": 0, "hidden": 0, "text": 0, "unclear": False, "other": False}
    job = current_job()
    own = tuple((x - look.origin[0], y - look.origin[1], w, h) for x, y, w, h in look.own_boxes)  # image coords
    offers: list[tuple] = []  # (x, y, w, h), painted mask, why, the line's (x, y, w, h)
    # Blacked for a clear reason, by the window check (private and unchecked windows, private controls) and,
    # below, by this check. An offer that touches one is dropped.
    clear: list[tuple[int, int, int, int]] = []
    for v in look.verdicts if not look.all_black else ():
        if mask.blacked(v):
            left, top, right, bottom = mask._black_box(v, image.size, look.origin)
            clear.append((left, top, right - left, bottom - top))
        clear.extend((a, b, c - a, d - b) for a, b, c, d in mask._control_rects(v, look.origin))
    for index in reversed(range(len(look.verdicts))):
        if job is not None:
            if job.cancelled.is_set():
                raise OcrError("cancelled")
            if job.finishing.is_set():  # Enter was pressed: the window before this one was the last
                break
        v = look.verdicts[index]
        if look.all_black or v not in mask.painted(look):
            continue
        shown = _visible(look, index, image.size)
        area = shown.getbbox()
        if area is None:
            if v.verdict == check.INSIDE_UNREAD:
                unseen.add(v.frame_id)
            continue
        part = shown.crop(area)
        pixels = Image.new("RGB", part.size, "white")
        pixels.paste(image.crop(area), (0, 0), part)
        unread = v.verdict == check.INSIDE_UNREAD
        began = time.monotonic()
        try:  # an unchanged window is answered from the cache, even once time has run out
            found, cached = _cached_region(v.frame_id, pixels, 0.0 if late else deadline,
                                           v.app_class.lower() in BROWSER_CLASSES, area, own)
            done += 1
            how = "cached" if cached else "read"
        except EarlyStop:
            break  # Enter: the bands this job finished are kept; this window is left to the look
        except OutOfTime:
            late = True
            how = "out of time"
            found = Region(((0, 0, *part.size),), "not read in time" if unread else "")
        except OcrError:
            raise  # the check couldn't run: nothing is sent
        except Exception as exc:  # noqa: BLE001 - a bug in the rules: only this window is blacked, whole
            how = "crashed"
            logger.error("privacy: a window's check crashed, the whole window is blacked: %s", describe_crash(exc))
            area_px = part.width * part.height
            found = Region(((0, 0, *part.size),), "", ("window check crashed",), 0, 1, area_px, area_px)
        times.append((v.frame_id, part.width, part.height, time.monotonic() - began, how))
        why = found.strong
        seen["lines"] += found.lines
        seen["unsure"] += found.unsure
        seen["hidden"] += found.hidden_px
        seen["text"] += found.text_px
        seen["unclear"] = seen["unclear"] or any(r in UNCLEAR_RULES for r in found.rules)
        seen["other"] = seen["other"] or bool(why) or any(r not in UNCLEAR_RULES for r in found.rules)
        if found.rules and not why:
            logger.info("privacy: ocr: parts of a window blacked: %s", ", ".join(found.rules))
        spots = [(0, 0, *part.size)] if why else list(found.boxes)
        unsure_here = {} if why else {a[0]: a[1:] for a in found.asks}
        for x, y, w, h in spots:
            box = (max(0, x), max(0, y), min(part.width, x + w), min(part.height, y + h))
            if box[2] > box[0] and box[3] > box[1]:
                out.paste(mask.BLACK, (area[0] + box[0], area[1] + box[1]), part.crop(box).convert("1"))
                blacked = True
                painted_spots += 1
                placed = (area[0] + box[0], area[1] + box[1], box[2] - box[0], box[3] - box[1])
                if (x, y, w, h) in unsure_here:
                    reason, (lx, ly, lw, lh) = unsure_here[(x, y, w, h)]
                    offers.append((placed, part.crop(box), reason, (area[0] + lx, area[1] + ly, lw, lh)))
                else:
                    clear.append(placed)
        if why:
            private[v.frame_id] = why
    logger.info("privacy: %socr lines: %d read, %d not sure, %.1f%% of the text area hidden",
                "early " if job is not None else "", seen["lines"], seen["unsure"],
                100.0 * seen["hidden"] / seen["text"] if seen["text"] else 0.0)
    asks = tuple(((x, y, x + w, y + h), painted, why, (lx, ly, lx + lw, ly + lh))
                 for (x, y, w, h), painted, why, (lx, ly, lw, lh) in offers
                 if not any(_touches((x, y, w, h), other) for other in clear))
    return Screen(out, private, frozenset(unseen), blacked, painted_spots, seen["unclear"], seen["other"], asks)


# ---------------------------------------------------------------------------------------------------
# The whole picture: one image read through the cell code, no window list. A strong finding blacks only its
# own block (its lines, a line height round them, cut to their cell), never a whole window or the picture.
# Only a failed read or the look's time limit sends nothing.


@dataclass(frozen=True)
class Picture:
    image: Image.Image  # the blacked picture; all black when `ok` is False, so it can't leak by mistake
    ok: bool  # False: the check failed or ran out of time, send nothing
    reasons: tuple[str, ...]  # words only (rule names, why a strong finding hid its block); never screen text
    spots: int = 0  # how many blackout boxes this check painted
    # Where strong findings were blacked (x, y, w, h). LOCAL ONLY: for the typing check. Never in a prompt,
    # a payload, a reason, a note or a log (a count at most), and never in the repr.
    strong_boxes: tuple = field(default=(), repr=False, compare=False)
    # Unsure spots: (ltrb box, None: the whole box was blacked, why, the line's ltrb box).
    asks: tuple = field(default=(), repr=False, compare=False)


def _failed_picture(size: tuple[int, int], reason: str) -> Picture:
    return Picture(Image.new("RGB", size, "black"), False, (reason,), 0)


def _private_values(rgb: Image.Image, areas: list[tuple[int, int, int, int]], deadline: float,
                    ) -> tuple[list[tuple[int, int, int, int]], dict[str, int]]:
    """Inside the private areas (ltrb boxes) only: the boxes of the lines that hold a personal value, and how
    many of each kind (money, number, pattern). A line counts as inside by its middle point. It is blacked
    alone (its box and a margin), never as a whole window. The cells were read a moment ago, so this read is
    mostly the cache; its counts go to a spare tally so the picture's own numbers stay true."""
    rules = _window_rules()
    saved = getattr(_stats_local, "stats", None)
    _stats_local.stats = {}
    try:
        lines = _read_cells(rgb, deadline, picture=True)[0]
    finally:
        _stats_local.stats = saved
    boxes: list[tuple[int, int, int, int]] = []
    kinds = {"money": 0, "number": 0, "pattern": 0}
    for line in lines:
        x, y, w, h = line.box
        mx, my = x + w / 2, y + h / 2
        if not any(a[0] <= mx < a[2] and a[1] <= my < a[3] for a in areas):
            continue
        if patterns.money_number(line.text):
            kind = "money"
        elif patterns.long_number(line.text, rules.min_digits):
            kind = "number"
        elif any(f.kind != patterns.SECRET_FILE for f in patterns.find(line.text)):
            kind = "pattern"
        else:
            continue
        kinds[kind] += 1
        boxes.append((x - MARGIN_PX, y - MARGIN_PX, w + 2 * MARGIN_PX, h + 2 * MARGIN_PX))
    return boxes, kinds


def check_picture(image: Image.Image, extra_boxes: tuple = (), deadline: float | None = None,
                  strips: tuple = (), private_areas: tuple = ()) -> Picture:
    """Read a whole image and black what must not be sent. `extra_boxes`: (x, y, width, height) boxes the
    caller wants blacked too. `strips`: boxes of browser windows in the picture; the address in the top strip
    of each is read, and a private one blacks that strip's line; a strip that can't be read is blacked whole
    (its top browser strip) and the rest is sent. `private_areas`: (x, y, width, height) boxes where a line
    with a money amount, a long number, a card, an IBAN or a labelled ID is blacked too. Never raises for a
    failed read: `ok` is then False and the image is all black. An Enter/early stop (EarlyStop) still goes
    up to the caller."""
    deadline = deadline if deadline is not None else time.monotonic() + settings.ocr_timeout_s
    began = time.monotonic()
    rgb = image.convert("RGB")
    stats: dict[str, int] = {}
    _stats_local.stats = stats
    try:
        region = check_region(rgb, deadline, picture=True)
        rules = _window_rules()
        spots = list(region.boxes) + list(region.strong_boxes)
        strong_spots = list(region.strong_boxes)
        reasons = list(region.rules) + ([region.strong] if region.strong else [])
        unboxed = region.unboxed
        for x, y, w, h in strips:
            left, top, right, bottom = _clamped((x, y, x + w, y + h), rgb.size)
            if right <= left or bottom <= top:
                continue
            try:
                why, box = _address_hit(rgb.crop((left, top, right, bottom)), deadline, rules)
            except OcrError as exc:  # OutOfTime too: that strip's top line is blacked, the rest is sent
                if str(exc) in ("cancelled", "stopped"):
                    raise
                height = min(rules.strip_px, bottom - top)
                spots.append((left, top, right - left, height))
                reasons.append("browser strip not read")
                logger.info("privacy: picture ocr: a browser strip couldn't be read, its top strip (%dx%d px) "
                            "is blacked and the rest is sent", right - left, height)
                continue
            if why:
                reasons.append(why)
                if box is None:
                    unboxed += 1
                else:
                    strip = (0, 0, right - left, min(rules.strip_px, bottom - top))
                    cx, cy, cw, ch = _cover(box, [strip], (right - left, bottom - top))
                    spots.append((left + cx, top + cy, cw, ch))
                    strong_spots.append((left + cx, top + cy, cw, ch))
        areas = [a for a in (_clamped((x, y, x + w, y + h), rgb.size) for x, y, w, h in private_areas)
                 if a[2] > a[0] and a[3] > a[1]]
        if areas:
            try:
                found, kinds = _private_values(rgb, areas, deadline)
            except OutOfTime:  # out of time before the private lines were read: those areas are blacked whole
                found = [(a[0], a[1], a[2] - a[0], a[3] - a[1]) for a in areas]
                kinds = {"money": 0, "number": 0, "pattern": 0}
                reasons.append("private area not read")
            spots.extend(found)
            if found:
                reasons.append("private value")
            logger.info("privacy: picture ocr: %d private area(s), %d line(s) blacked inside (money %d, number %d, "
                        "pattern %d), %d px", len(areas), len(found), kinds["money"], kinds["number"],
                        kinds["pattern"], sum(w * h for _, _, w, h in found))
    except EarlyStop:
        raise
    except OutOfTime:
        logger.info("privacy: picture ocr: out of time, nothing is sent")
        return _failed_picture(rgb.size, "not read in time")
    except OcrError as exc:
        logger.info("privacy: picture ocr: the read failed (%s), nothing is sent", "cancelled" if str(exc) in (
            "cancelled", "stopped") else "ocr error")
        return _failed_picture(rgb.size, "ocr failed")
    except Exception as exc:  # noqa: BLE001 - a bug in the rules: nothing is sent
        logger.error("privacy: picture ocr: the check crashed, nothing is sent: %s", describe_crash(exc))
        return _failed_picture(rgb.size, "check crashed")
    finally:
        _stats_local.stats = None
    if unboxed:
        logger.info("privacy: picture ocr: %d strong finding(s) without a box, nothing is sent", unboxed)
        return _failed_picture(rgb.size, "strong finding without a box")
    offered = {a[0] for a in region.asks}
    clear = [box for box in [*spots, *extra_boxes] if box not in offered]
    asks = []
    for (x, y, w, h), why, (lx, ly, lw, lh) in region.asks:
        left, top, right, bottom = _clamped((x, y, x + w, y + h), rgb.size)
        if right > left and bottom > top and not any(_touches((x, y, w, h), other) for other in clear):
            asks.append(((left, top, right, bottom), None, why, (lx, ly, lx + lw, ly + lh)))
    out = rgb.copy()
    draw = ImageDraw.Draw(out)
    painted = 0
    for x, y, w, h in [*spots, *extra_boxes]:
        left, top, right, bottom = _clamped((x, y, x + w, y + h), out.size)
        if right > left and bottom > top:
            draw.rectangle((left, top, right - 1, bottom - 1), fill=(0, 0, 0))
            painted += 1
    logger.info("privacy: picture ocr: %d spot(s) blacked, strong %s, %d cell(s) (%d read, %d reused), %.2f s",
                painted, "yes" if region.strong else "no", stats.get("total", 0), stats.get("read", 0),
                stats.get("reused", 0), time.monotonic() - began)
    return Picture(out, True, tuple(dict.fromkeys(reasons)), painted, tuple(strong_spots), tuple(asks))
