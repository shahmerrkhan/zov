"""A second finder next to the rules: a small local model (GLiNER PII, models/README.md) is given the words
tesseract read and says which of them are private. Its boxes are blacked as well as the rules' ones.

The model is big in memory (about 1 GB), so it runs in a helper process of its own: this file run as a
script. The helper starts when it is first needed and ends after IDLE_S without work, or when Zov ends.
Words and boxes go over a pipe: nothing is written to disk, nothing uses the network, nothing read from the
screen is logged. The helper imports nothing of Zov's.

The rules never depend on it. `find` never raises; when the model can't answer it returns None and the
caller keeps what the rules found."""
import json
import logging
import os
import re
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

logger = logging.getLogger("clicky.privacy.pii")

# Module constants only tests replace.
MODEL_DIR = Path(__file__).resolve().parent / "models" / "gliner-pii"
FILES = ("model.onnx", "tokenizer.json")
WORKER = Path(__file__).resolve()

# The model and these settings are the ones scored on the fake screens: changing one changes the score.
LABELS = ("one-time code", "password", "credit card number", "api key", "phone number", "email address")
THRESHOLD = 0.3
SPAN_WORDS = 12  # the longest hit, in words
PAD_PX = 3

CHUNK_WORDS = 300  # a fuller screen is given in pieces: time grows much faster than the number of words
MAX_TOKENS = 2048  # the model's own limit
IDLE_S = 600.0  # the helper ends after this long without work
RESERVE_S = 4.0  # never waits into the last seconds of a look: they belong to the rules' reading
REQUEST_S = 8.0  # the longest one answer is waited for
HUNG_S = 30.0  # no answer to anything for this long: the helper is killed
COOLDOWN_S = 30.0  # after the helper failed, how long before it is started again
TICK_S = 0.05


# ---------------------------------------------------------------------------------------------------
# Zov's side

_lock = threading.Lock()  # one question at a time; guards everything below
_proc = None  # the helper process
_unread = b""  # what the helper sent that isn't a whole line yet
_waiting_since: float | None = None  # the oldest question with no answer
_failed_at: float | None = None
_asked = 0
_told_missing = False


def installed() -> bool:
    return all((MODEL_DIR / name).is_file() for name in FILES)


def _start():
    """The running helper, or a new one (the caller holds `_lock`). Raises OSError."""
    global _proc, _unread, _waiting_since
    if _proc is not None and _proc.poll() is None:
        return _proc
    _drop()
    _proc = subprocess.Popen([sys.executable, "-I", "-B", str(WORKER), str(MODEL_DIR), str(IDLE_S)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env={"LANG": "C.UTF-8"}, bufsize=0)
    os.set_blocking(_proc.stdin.fileno(), False)
    _unread, _waiting_since = b"", None
    return _proc


def _drop() -> None:
    """End the helper, if there is one (the caller holds `_lock`)."""
    global _proc, _unread, _waiting_since
    proc, _proc, _unread, _waiting_since = _proc, None, b"", None
    if proc is None:
        return
    for end in (proc.kill, proc.stdin.close, proc.stdout.close, proc.wait):
        try:
            end()
        except OSError:
            pass


def _exit_code() -> int | None:
    """How the helper ended (the caller holds `_lock`), or None if it hasn't."""
    try:
        return None if _proc is None else _proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        return None


def stop() -> None:
    with _lock:
        _drop()


def _cooling() -> bool:
    return _failed_at is not None and time.monotonic() - _failed_at < COOLDOWN_S


def warm() -> None:
    """Start the helper ahead of a question, so it loads while the user types. Never waits, never raises."""
    if not installed() or not _lock.acquire(blocking=False):
        return
    try:
        if not _cooling():
            _send(_start(), [], time.monotonic())  # an empty question also restarts its idle clock
    except Exception as exc:  # noqa: BLE001 - `find` says what is wrong
        logger.debug("privacy: the model couldn't be warmed up (%s)", type(exc).__name__)
    finally:
        _lock.release()


def _send(proc, words: list, ends: float, cancelled=lambda: False) -> int | None:
    """Hand one question over: its number, or None when it couldn't be written in time (the helper is then
    ended: half a question can't be taken back)."""
    global _asked, _waiting_since
    _asked += 1
    data = memoryview((json.dumps({"id": _asked, "words": words}) + "\n").encode())
    fd = proc.stdin.fileno()
    while data:
        if select.select([], [fd], [], TICK_S)[1]:
            data = data[os.write(fd, data):]
        elif time.monotonic() >= ends or cancelled():
            _drop()
            return None
    if _waiting_since is None:
        _waiting_since = time.monotonic()
    return _asked


def _answer(proc, number: int, ends: float, cancelled) -> dict | None:
    """The reply to question `number` (older ones are thrown away), or None when time ran out or the caller
    gave up. Raises EOFError when the helper ended."""
    global _unread, _waiting_since
    fd = proc.stdout.fileno()
    while True:
        while b"\n" in _unread:
            line, _unread = _unread.split(b"\n", 1)
            reply = json.loads(line)
            _waiting_since = time.monotonic()
            if "error" in reply:
                raise EOFError(reply["error"])
            if reply.get("id") == number:
                _waiting_since = None
                return reply
        if time.monotonic() >= ends or cancelled():
            return None
        if select.select([fd], [], [], TICK_S)[0]:
            more = os.read(fd, 65536)
            if not more:
                raise EOFError("ended")
            _unread += more


def find(words: list[tuple[str, tuple[int, int, int, int]]], deadline: float,
         cancelled=lambda: False) -> list[tuple[int, int, int, int]] | None:
    """The (x, y, width, height) boxes the model says to black, for words given as (text, their box).
    [] with no model installed. None when it is installed and couldn't answer in time. Never raises."""
    global _failed_at, _told_missing
    if not words:
        return []
    if not installed():
        if not _told_missing:
            _told_missing = True
            logger.warning("privacy: no local model in %s: only the rules run", MODEL_DIR)
        return []
    began = time.monotonic()
    ends = min(deadline - RESERVE_S, began + REQUEST_S)
    if ends <= began or not _lock.acquire(timeout=ends - began):
        logger.warning("privacy: no time left for the model: only the rules ran")
        return None
    try:
        if _cooling():
            return None
        boxes = None
        for again in (True, False):  # a helper that had just gone idle is started once more
            reused = _proc is not None
            try:
                proc = _start()
                number = _send(proc, [[text, list(box)] for text, box in words], ends, cancelled)
                reply = None if number is None else _answer(proc, number, ends, cancelled)
            except (OSError, EOFError, ValueError) as exc:
                clean_exit = _exit_code() == 0
                _drop()
                if again and reused and clean_exit:
                    continue
                _failed_at = time.monotonic()
                logger.warning("privacy: the model failed (%s): only the rules ran", str(exc)
                               if isinstance(exc, EOFError) else type(exc).__name__)
                return None
            if reply is not None:
                boxes = [tuple(box) for box in reply["boxes"]]
            break
        if boxes is None:
            if not cancelled():
                logger.warning("privacy: the model didn't answer in %.1f s: only the rules ran",
                               time.monotonic() - began)
            if _waiting_since is not None and time.monotonic() - _waiting_since >= HUNG_S:
                _drop()
                _failed_at = time.monotonic()
            return None
        logger.info("privacy: model: %d word(s), %d box(es), %.2f s", len(words), len(boxes),
                    time.monotonic() - began)
        return boxes
    except Exception as exc:  # noqa: BLE001 - whatever goes wrong, the rules' answer stands
        _drop()
        _failed_at = time.monotonic()
        logger.warning("privacy: the model failed (%s): only the rules ran", type(exc).__name__)
        return None
    finally:
        _lock.release()


# ---------------------------------------------------------------------------------------------------
# The helper's side (this file run as a script)


def _segments(words: list) -> list[list]:
    """Words -> visual lines, split at wide gaps (columns), in reading order. Positions only."""
    rows: list = []
    for word in sorted(words, key=lambda w: w[1][1] + w[1][3] / 2):
        middle = word[1][1] + word[1][3] / 2
        if rows and abs(middle - rows[-1][0]) <= 8:
            rows[-1][1].append(word)
        else:
            rows.append([middle, [word]])
    out = []
    for _, row in rows:
        row.sort(key=lambda w: w[1][0])
        current = [row[0]]
        for word in row[1:]:
            last = current[-1][1]
            if word[1][0] - (last[0] + last[2]) > 2 * max(last[3], word[1][3]):
                out.append(current)
                current = [word]
            else:
                current.append(word)
        out.append(current)
    return out


def _chunks(words: list) -> list[list[tuple[str, int]]]:
    """(piece of text, which word it is from), in pieces of CHUNK_WORDS, cut between lines where it can be."""
    chunks: list = [[]]
    for segment in _segments([(text, box, i) for i, (text, box) in enumerate(words)]):
        pieces = [(m[0], i) for text, _, i in segment for m in re.finditer(r"\w+(?:[-_]\w+)*|\S", text)]
        if chunks[-1] and len(chunks[-1]) + len(pieces) > CHUNK_WORDS:
            chunks.append([])
        for piece in pieces:
            if len(chunks[-1]) >= CHUNK_WORDS:
                chunks.append([])
            chunks[-1].append(piece)
    return [c for c in chunks if c]


def _hits(session, tokenizer, chunk: list[tuple[str, int]]) -> set[int]:
    """The numbers of the words with a hit in this piece."""
    import numpy as np

    prompt = [x for label in LABELS for x in ("<<ENT>>", label)] + ["<<SEP>>"]
    encoded = tokenizer.encode(prompt + [text for text, _ in chunk], is_pretokenized=True)
    if len(encoded.ids) > MAX_TOKENS:
        if len(chunk) == 1:
            return {chunk[0][1]}  # one word too long for the model to look at: hidden
        half = len(chunk) // 2
        return _hits(session, tokenizer, chunk[:half]) | _hits(session, tokenizer, chunk[half:])
    mask, previous = [], None
    for word in encoded.word_ids:
        first = word is not None and word != previous and word >= len(prompt)
        mask.append(word - len(prompt) + 1 if first else 0)
        previous = word
    count = len(chunk)
    spans = np.array([[(i, i + k) for i in range(count) for k in range(SPAN_WORDS)]], np.int64)
    feed = {"input_ids": np.array([encoded.ids], np.int64),
            "attention_mask": np.ones((1, len(encoded.ids)), np.int64),
            "words_mask": np.array([mask], np.int64), "text_lengths": np.array([[count]], np.int64),
            "span_idx": spans, "span_mask": spans[:, :, 1] < count}
    logits = session.run(None, {i.name: feed[i.name] for i in session.get_inputs()})[0][0]
    sure = 1 / (1 + np.exp(-logits.astype(np.float32)))
    found = sorted(((sure[i, k, c], i, i + k) for i, k, c in zip(*np.where(sure > THRESHOLD))
                    if i + k < count), reverse=True)
    used: set = set()
    hit: set = set()
    for _, first, last in found:  # best first, no overlaps
        if used & set(range(first, last + 1)):
            continue
        used |= set(range(first, last + 1))
        hit |= {chunk[j][1] for j in range(first, last + 1)}
    return hit


def _serve(model_dir: Path, idle_s: float) -> None:
    out = sys.stdout.buffer

    def say(reply: dict) -> None:
        out.write((json.dumps(reply) + "\n").encode())
        out.flush()

    try:
        try:  # if memory runs out, the kernel should end this helper and not Zov
            Path("/proc/self/oom_score_adj").write_text("500")
        except OSError:
            pass
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        options = ort.SessionOptions()
        options.enable_cpu_mem_arena = False  # give working memory back after each run
        options.log_severity_level = 3
        session = ort.InferenceSession(str(model_dir / "model.onnx"), options,
                                       providers=["CPUExecutionProvider"])
        unread = b""
        while True:
            while b"\n" not in unread:
                if not select.select([0], [], [], idle_s)[0]:
                    return  # idle: the memory goes back
                more = os.read(0, 65536)
                if not more:
                    return  # Zov ended
                unread += more
            line, unread = unread.split(b"\n", 1)
            question = json.loads(line)
            words = question["words"]
            hit: set = set()
            for chunk in _chunks(words):
                hit |= _hits(session, tokenizer, chunk)
            say({"id": question["id"], "boxes": [
                [x - PAD_PX, y - PAD_PX, w + 2 * PAD_PX, h + 2 * PAD_PX]
                for x, y, w, h in (words[i][1] for i in sorted(hit))]})
    except BaseException as exc:  # noqa: BLE001 - only the type: a message could hold screen text
        say({"error": type(exc).__name__})
        raise SystemExit(1) from None


if __name__ == "__main__":
    _serve(Path(sys.argv[1]), float(sys.argv[2]))
