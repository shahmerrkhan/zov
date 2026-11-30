"""A window's own pixels (plan-privacy §4 step 3, own-pixels path).

Pixel reads live only in `clicky/privacy/` (and `screen/capture.py raw_grab`, which only
`privacy/capture.py` calls); the no-bypass scan checks it. Nothing read here is stored, logged or sent:
the caller masks it first (`privacy/mask.py`) and the gate decides what may leave.
"""

from __future__ import annotations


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
