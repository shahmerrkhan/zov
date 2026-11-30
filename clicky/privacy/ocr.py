"""The local OCR check (plan-privacy §5): tesseract on this machine, never the network.

The runner: every read is a new `tesseract` process that exits when done, one at a time, with a time limit,
a hard memory cap (its own systemd scope, else a watcher on its RSS), one thread by default, a clean
environment, the image on stdin and the result on stdout. Nothing is written to disk. Any failure raises
`OcrError`, and the caller sends no screenshot (N2). Never logs text read from the screen.

The recheck (`check_region`): one read of a window's pixels with the Latin pack; every unreadable line is
cut out, enlarged and read again; doubtful lines are tried with the Cyrillic and Greek packs (and, when
script detection names one, another pack); every suspicious line (a list phrase or a near-miss, a web
address, a weak word, a long number) is read a second time in black and white; a browser's toolbar strip
is read for its address. Cut-out lines are stacked into one image, so each of these is one run, not one
per line. What comes back is only where to black and why.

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
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageOps

from ..acting import words as word_lists
from ..config import settings
from ..writing.browsers import KNOWN_CLASSES as BROWSER_CLASSES
from . import check, mask, patterns

logger = logging.getLogger(__name__)

# Fixed on purpose, not settings: a setting must not be able to swap the program that sees the screen.
# Module constants only tests replace.
TESSERACT = "/usr/bin/tesseract"
SYSTEMD_RUN = "/usr/bin/systemd-run"
WATCH_S = 0.05  # how often the run is looked at (time limit, stop, RSS without a scope)

_one_at_a_time = threading.Lock()
_state = threading.Lock()  # guards _running and _scope
_running = None  # the tesseract process running now
_stopped = None  # the one stop() killed
_scope: bool | None = None  # may a run get its own systemd scope? asked once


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
    """Kill the tesseract running now, if any (the look time limit's hook, S29). Never raises."""
    global _stopped
    try:
        with _state:
            if _running is not None:
                _stopped = _running
                _running.kill()
    except Exception:  # noqa: BLE001 - the look still ends, sending nothing
        logger.warning("privacy: tesseract couldn't be stopped")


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
    global _running
    data = _encode(image)
    cap_mb = settings.ocr_memory_cap_mb
    scoped = _scope_works()
    argv = [TESSERACT, "stdin", "stdout", "-l", lang, "--psm", str(psm)] + (["tsv"] if tsv else [])
    env = {"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": str(settings.ocr_threads)}
    if scoped:
        argv = _scope_prefix(cap_mb) + argv
        env.update(_scope_env())
    if not _one_at_a_time.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise OutOfTime("another read held the slot too long")
    try:
        ends = min(deadline, time.monotonic() + settings.ocr_timeout_s)
        if time.monotonic() >= ends:
            raise OutOfTime("out of time")
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, env=env)
        except OSError as exc:
            raise OcrError(f"tesseract couldn't start ({type(exc).__name__})") from None
        with _state:
            _running = proc
        try:
            out, why = _watch(proc, data, ends, None if scoped else cap_mb)
        finally:
            with _state:
                _running = None
        if why:
            late = why.endswith("time limit") and time.monotonic() >= deadline
            raise (OutOfTime if late else OcrError)(why)
        if proc is _stopped:
            raise OcrError("stopped")
        if proc.returncode < 0:  # killed from outside: in a scope, the memory cap
            raise OcrError(f"tesseract was killed (signal {-proc.returncode})")
        return proc.returncode, out.decode("utf-8", errors="replace")
    finally:
        _one_at_a_time.release()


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
# blacked, and only a spot near a sensitive word, a long number or password dots makes its whole window
# private; a weak word blacks its block only next to a number that looks like money.

CONF_OK = 60.0  # a line whose words average less is unreadable
MIN_CHARS = 3  # shorter unreadable scraps are left alone
ZOOM = 3
MARGIN_PX = 6  # around a line that is cut out
THRESHOLD = 150  # black-and-white for the second read of a suspicious line
HEADING = 1.4  # a line this much taller than the usual one counts as a heading
APART = 2.0  # rows further apart than this many line heights aren't neighbours
CARD_LIKE = 12  # digits on a line that get it read again (a misread card fails its checksum)
NEAR_MISS_MIN = 6  # letters: the shortest list word a one-letter-off read is compared with
DOUBTFUL_CONF = 75.0  # below this the Latin read may be Cyrillic or Greek read as look-alikes
SCRIPT_SHARE = 0.6  # of a pack's letters in its own alphabet, for its read to be believed
OSD_CONF = 2.0  # script detection's confidence, to believe the script it names
GAP_PX = 30  # white space between cut-out lines stacked into one image
TOOLBAR_PX = 110  # a browser window's toolbar strip, read for its address

# Pack → the start of its letters' Unicode names.
_ALPHABETS = {"Cyrillic": ("CYRILLIC",), "Greek": ("GREEK",), "Arabic": ("ARABIC",), "Hebrew": ("HEBREW",),
              "Devanagari": ("DEVANAGARI",), "Thai": ("THAI",), "HanS": ("CJK",), "HanT": ("CJK",),
              "Japanese": ("CJK", "HIRAGANA", "KATAKANA"), "Hangul": ("HANGUL",)}
# The script that detection names → the packs to try (Latin, Cyrillic and Greek are tried without it).
_OSD_PACKS = {"Arabic": ("Arabic",), "Hebrew": ("Hebrew",), "Devanagari": ("Devanagari",), "Thai": ("Thai",),
              "Han": ("HanS", "HanT"), "Japanese": ("Japanese",), "Korean": ("Hangul",), "Hangul": ("Hangul",)}

_DOTS = re.compile(r"[•●∙*]{4,}")
_URL = re.compile(r"\S*(?:://|www\.|[A-Za-z0-9-]\.[A-Za-z]{2,}/)\S*")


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
    hit: str = ""  # why a window whose inside couldn't be read is private (N6)
    strong: str = ""  # why any window is private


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
    cuts = []
    for line in lines:
        x, y, w, h = line.box
        cut = image.crop((max(0, x - MARGIN_PX), max(0, y - MARGIN_PX), min(image.width, x + w + MARGIN_PX),
                          min(image.height, y + h + MARGIN_PX))).convert("L")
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


def _read_lines(image: Image.Image, deadline: float) -> list[_Line]:
    """The region's lines. Order for a doubtful one: zoomed Latin read, then the other packs, and only
    then does it stay unreadable."""
    lines = [li for li in _lines(read(image, "Latin", 3, deadline)) if li.text]
    low = [li for li in lines if li.conf < CONF_OK and _chars(li.text) >= MIN_CHARS]
    for line, (text, conf) in zip(low, _zoom_all(image, low, False, deadline)):
        if text and conf >= CONF_OK:
            line.text, line.conf = text, conf
        else:
            line.unread = True
    doubtful = [li for li in lines if _chars(li.text) >= MIN_CHARS
                and (li.unread or li.conf < DOUBTFUL_CONF or _odd(li.text))]
    for lang in ("Cyrillic", "Greek"):
        if doubtful:
            _try_pack(image, doubtful, lang, deadline)
            doubtful = [li for li in doubtful if li.lang == "Latin"]
    left = [li for li in lines if li.unread]
    if left:
        for lang in _OSD_PACKS.get(_named_script(image, left, deadline), ()):
            _try_pack(image, [li for li in left if li.unread], lang, deadline)
            if not any(li.unread for li in left):
                break
    return lines


def _toolbar_address(image: Image.Image, deadline: float) -> str:
    """Why the address in a browser's toolbar strip makes the window private, or ""."""
    strip = image.crop((0, 0, image.width, min(TOOLBAR_PX, image.height)))
    for word in read(strip, "Latin", 6, deadline):
        if "." in word.text or "/" in word.text:
            category = check.address_category(word.text)
            if category:
                return category
    return ""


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


def _address_hit(text: str) -> str:
    return next((c for c in (check.address_category(t) for t in _URL.findall(text)) if c), "")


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


def check_region(image: Image.Image, deadline: float, browser: bool = False) -> Region:
    """Read one window's pixels and say what to black and whether the window is private. `browser`: its
    toolbar strip is read for the address too. Raises OcrError when any read fails (nothing is sent)."""
    if not patterns.rules_readable():
        raise OcrError("the number rules couldn't be read")
    address_of_window = _toolbar_address(image, deadline) if browser else ""
    lines = _read_lines(image, deadline)
    if not lines:
        return Region(strong=address_of_window, hit=address_of_window)
    rows = _rows(lines)
    boxes: list[tuple[int, int, int, int]] = []
    hits: list[str] = []
    strong: list[str] = []

    def black_block(line: _Line) -> None:
        boxes.append(_union([li.box for li in lines if li.block == line.block]))

    def around(i: int, far: int = 1) -> list[_Line]:
        return [li for row in rows[max(0, i - far):i + far + 1] for li in row]

    for kind, where in _patterns_in(rows, {}):
        for line in where:
            black_block(line)
        strong.append(kind)
    usual = statistics.median(li.box[3] for li in lines)
    confirmed: set[str] = set()
    suspicious = [li for li in lines if not li.unread and (
        word_lists.privacy_hits(li.text) or word_lists.weak_hits(li.text) or _URL.search(li.text)
        or _near_miss(li.text) or sum(c.isdigit() for c in li.text) >= CARD_LIKE)]
    reads: dict[int, tuple[str, float]] = {}
    for lang in dict.fromkeys(li.lang for li in suspicious):
        group = [li for li in suspicious if li.lang == lang]
        reads.update(zip(map(id, group), _zoom_all(image, group, True, deadline, lang)))
    second = {key: text for key, (text, _) in reads.items()}
    for i, row in enumerate(rows):
        for line in row:
            if _DOTS.search(line.text):
                black_block(line)
                strong.append(check.PASSWORD_BOX)
            if line.unread:
                x, y, w, h = line.box
                boxes.append((x - MARGIN_PX, y - MARGIN_PX, w + 2 * MARGIN_PX, h + 2 * MARGIN_PX))
                if any(word_lists.privacy_hits(li.text) or patterns.long_number(li.text) or _DOTS.search(li.text)
                       for li in around(i)):
                    hits.append("unreadable text near private text")
                continue
            if id(line) not in reads:
                continue
            again, conf = reads[id(line)]
            phrases = word_lists.privacy_hits(line.text)
            weak = bool(word_lists.weak_hits(line.text))
            near = not phrases and _near_miss(line.text)
            address = _address_hit(line.text) or _address_hit(again)
            if address:
                black_block(line)
                hits.append(address)
            if phrases:  # confirmed by both reads, or the reads disagree: blacked either way
                black_block(line)
                hits.append(phrases[0][0])
                if word_lists.privacy_hits(again):
                    raws = {raw for _, raw in phrases}
                    confirmed |= raws
                    if line.box[3] >= HEADING * usual or any(c.isdigit() for li in around(i, 2) for c in li.text):
                        strong.append(phrases[0][0])
            elif near and (conf < CONF_OK or word_lists.privacy_hits(again)):
                black_block(line)
                hits.append("unclear text near a private word")
            if weak:
                for other in around(i):
                    texts = (other.text, again) if other is line else (other.text,)
                    if any(patterns.money_number(t) for t in texts):
                        black_block(line)
                        black_block(other)
    if second:  # a number only the second read got right
        for kind, where in _patterns_in(rows, second):
            for line in where:
                black_block(line)
            strong.append(kind)
    if len({r for r in confirmed if not any(r != o and r in o for o in confirmed)}) >= 2:
        strong.append("two private phrases")
    if address_of_window:
        strong.append(address_of_window)
    why = strong[0] if strong else ""
    return Region(tuple(dict.fromkeys(boxes)), why or (hits[0] if hits else ""), why)


# ---------------------------------------------------------------------------------------------------
# The cache

CACHE_WINDOWS = 20  # at most this many windows' last answers
_cache: OrderedDict[int, tuple[tuple, Region]] = OrderedDict()  # frame id → (key, answer)
_cache_lock = threading.Lock()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _cached_region(frame_id: int, pixels: Image.Image, deadline: float, browser: bool) -> Region:
    """`check_region`, or the window's last answer when its size and every pixel are the same."""
    key = (pixels.size, browser, hashlib.blake2b(pixels.tobytes()).digest())
    with _cache_lock:
        kept = _cache.get(frame_id)
        if kept is not None and kept[0] == key:
            _cache.move_to_end(frame_id)
            return kept[1]
    found = check_region(pixels, deadline, browser)  # a failure raises and keeps nothing
    with _cache_lock:
        _cache[frame_id] = (key, found)
        _cache.move_to_end(frame_id)
        while len(_cache) > CACHE_WINDOWS:
            _cache.popitem(last=False)
    return found


# ---------------------------------------------------------------------------------------------------
# The whole look: each painted window's visible pixels, read and judged


@dataclass(frozen=True)
class Screen:
    image: Image.Image  # the masked image with this check's blackouts
    private: dict[int, str]  # frame id → why that window turned out private
    unseen: frozenset[int]  # unread-inside windows with no visible pixel: nothing was checked for them
    blacked: bool  # something was blacked here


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
    done, late, blacked = 0, False, False
    for index in reversed(range(len(look.verdicts))):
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
        try:  # an unchanged window is answered from the cache, even once time has run out
            found = _cached_region(v.frame_id, pixels, 0.0 if late else deadline,
                                   v.app_class.lower() in BROWSER_CLASSES)
            done += 1
        except OutOfTime:
            late = True
            found = Region(((0, 0, *part.size),), hit="not read in time" if unread else "")
        why = found.strong or (found.hit if unread else "")
        spots = [(0, 0, *part.size)] if why else list(found.boxes)
        for x, y, w, h in spots:
            box = (max(0, x), max(0, y), min(part.width, x + w), min(part.height, y + h))
            if box[2] > box[0] and box[3] > box[1]:
                out.paste(mask.BLACK, (area[0] + box[0], area[1] + box[1]), part.crop(box).convert("1"))
                blacked = True
        if why:
            private[v.frame_id] = why
    if late and not done:
        raise OutOfTime("no window was read in time")
    return Screen(out, private, frozenset(unseen), blacked)
