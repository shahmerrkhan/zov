"""Is there writing in this piece of screen? A small local text detector (models/README.md) answers that,
and nothing else: it reads no words. All of it stays on this computer, and no pixel or text is logged.

The piece is first redrawn as dark-on-white with each pixel measured against the strongest mark near it,
so writing only a few shades off its background is seen, also next to a black shape."""
import logging
import threading
import time
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)

MODEL = Path(__file__).resolve().parent / "models" / "pp-ocrv5_mobile_det.onnx"
WRITING = 0.5  # the detector's certainty at any pixel, from which the piece holds writing
NEAR_PX = 15  # how wide "near" is, for the contrast
FLOOR = 4  # shades: a weaker mark than this is not stretched to full black
TILE_PX = 960  # a bigger piece is looked at in tiles of this size (bounds one run's time and memory)
OVERLAP_PX = 64  # ... that overlap, so a line on a seam is whole in one of them
_MEAN, _STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)  # the model's own input scaling

_session = None
_lock = threading.Lock()


def _load():
    global _session
    with _lock:
        if _session is None:
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1
            options.enable_cpu_mem_arena = False  # give the memory back after each run
            options.log_severity_level = 3
            _session = ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])
        return _session


def _contrasted(piece: Image.Image):
    """The piece as a grey array, dark on white: each pixel's distance from the piece's most common shade,
    over the largest such distance near it."""
    import numpy as np

    grey = np.asarray(piece.convert("L"), np.int16)
    far = np.abs(grey - np.bincount(grey.ravel(), minlength=256).argmax())
    near = far
    for axis in (0, 1):  # the largest value in a NEAR_PX square, one direction at a time
        line = np.moveaxis(near, axis, 0)
        best = line.copy()
        for k in range(1, NEAR_PX // 2 + 1):
            np.maximum(best[k:], line[:-k], out=best[k:])
            np.maximum(best[:-k], line[k:], out=best[:-k])
        near = np.moveaxis(best, 0, axis)
    return (255 - far * 255 // np.maximum(near, FLOOR)).astype(np.uint8)


def _starts(length: int) -> list[int]:
    if length <= TILE_PX:
        return [0]
    return [*range(0, length - TILE_PX, TILE_PX - OVERLAP_PX), length - TILE_PX]


def _certainty(session, grey) -> float:
    """The detector's highest certainty of writing anywhere in this tile."""
    import numpy as np

    height, width = grey.shape
    full = np.full((-(-height // 32) * 32, -(-width // 32) * 32), 255, np.uint8)  # the model wants 32s
    full[:height, :width] = grey
    x = full.astype(np.float32) / 255
    x = np.stack([(x - m) / s for m, s in zip(_MEAN, _STD)])[None].astype(np.float32)
    return float(session.run(None, {session.get_inputs()[0].name: x})[0][0, 0, :height, :width].max())


def has_writing(piece: Image.Image, deadline: float) -> bool | None:
    """True or False, or None when it can't tell: the detector is missing or failed, or time ran out.
    The caller treats None as writing."""
    try:
        if time.monotonic() >= deadline:
            return None
        session = _load()
        grey = _contrasted(piece)
        for top in _starts(grey.shape[0]):
            for left in _starts(grey.shape[1]):
                if time.monotonic() >= deadline:
                    return None
                if _certainty(session, grey[top:top + TILE_PX, left:left + TILE_PX]) >= WRITING:
                    return True
        return False
    except Exception as exc:  # noqa: BLE001 - whatever goes wrong, the piece stays blacked
        logger.warning("privacy: the text detector failed (%s)", type(exc).__name__)
        return None
