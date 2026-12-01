"""The mask (plan-privacy §4 step 3): only checked windows' pixels reach the image; the rest is black.

Pure image work over the window check's verdicts (`privacy/check.py`). Nothing here reads the screen,
sends anything or logs what a window shows. The output always starts black:

- **Own-pixels path** (`own_pixels`), only while the compositor is proven to redirect every painted
  window (check.choose_path): each `clear` / `inside_unread` window is drawn from ITS OWN pixels (its
  composite pixmap, alpha dropped, so a see-through window shows black behind it), in stacking order.
  Private and unchecked windows are never read: they are drawn as black rectangles at their place in
  the stack (a private one grown by MARGIN_PX). So a private or unchecked window above a clear one is
  black, and a hidden private window behind the front window costs the front window nothing. If the
  stacking were wrong, a clear window could cover another clear one, but nothing private can appear.
- **Screen-grab fallback** (`fallback`): painted area = the union of on-screen `clear` and
  `inside_unread` frames MINUS the union of every `private` frame (grown by MARGIN_PX) and every
  `unchecked` one, whatever the stacking, copied from one screen grab. A private or unchecked window
  behind the front window therefore blacks that part of the front window (over-blacking, never
  under-blacking).
- The desktop window (only the bottom-most on-screen window may be it, B3R R4b) paints nothing: it is
  black only where no painted window covers it (S35). Any other window claiming the desktop type is
  unchecked, so black.
- A control whose name matched the lists (check.Verdict.hidden_boxes, Q5) is black in both paths: its
  box grown by CONTROL_MARGIN_PX, clipped to its window's frame. On the own-pixels path it is blacked
  right after its window is drawn; on the fallback path it is taken out of the painted area.
- The X11 tree unreadable (`Look.all_black`) → the whole image black.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PIL import Image, ImageDraw

from . import check

MARGIN_PX = 8  # around a private window's frame (S6)
CONTROL_MARGIN_PX = 2  # around a matching control's box (Q5, F7)
PAINTED = (check.CLEAR, check.INSIDE_UNREAD)
BLACK = (0, 0, 0)

Box = tuple[int, int, int, int]  # x, y, width, height on the desktop


def _rect(box: Box, origin: tuple[int, int], grow: int = 0) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) in image pixels, right/bottom exclusive, grown by `grow`."""
    x, y, w, h = box
    ox, oy = origin
    return (x - ox - grow, y - oy - grow, x - ox + w + grow, y - oy + h + grow)


def _fill(draw: ImageDraw.ImageDraw, rect: tuple[int, int, int, int], value) -> None:
    left, top, right, bottom = rect
    if right > left and bottom > top:
        draw.rectangle((left, top, right - 1, bottom - 1), fill=value)


def painted(look: check.Look) -> list[check.Verdict]:
    """The windows whose pixels may show (bottom of the stack first)."""
    if look.all_black:
        return []
    return [v for v in look.verdicts if v.verdict in PAINTED and v.box is not None and not v.desktop]


def blacked(v: check.Verdict) -> bool:
    """A window that must be black wherever it is: private, or unchecked (the desktop excepted)."""
    return v.verdict == check.PRIVATE or (v.verdict == check.UNCHECKED and not v.desktop)


def _black_box(v: check.Verdict, size: tuple[int, int], origin: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where a blacked window goes: its frame (+ margin when private). A private window whose
    position can't be read blacks the whole image (fail closed)."""
    if v.box is None:
        return (0, 0, size[0], size[1])
    return _rect(v.box, origin, MARGIN_PX if v.verdict == check.PRIVATE else 0)


def _control_rects(v: check.Verdict, origin: tuple[int, int]) -> list[tuple[int, int, int, int]]:
    """Each matching control's box (+ CONTROL_MARGIN_PX) in image pixels, clipped to its window."""
    if not v.hidden_boxes or v.box is None:
        return []
    wl, wt, wr, wb = _rect(v.box, origin)
    out = []
    for box in v.hidden_boxes:
        left, top, right, bottom = _rect(box, origin, CONTROL_MARGIN_PX)
        out.append((max(left, wl), max(top, wt), min(right, wr), min(bottom, wb)))
    return out


def fallback(grab: Image.Image, origin: tuple[int, int], look: check.Look,
             extra_black: Sequence[tuple[int, int, int, int]] = ()) -> Image.Image:
    """The screen grab masked by the subtraction rule (any stacking). `extra_black`: more boxes
    (x, y, w, h in desktop pixels) that are always black, e.g. where Clicky's own windows moved to."""
    out = Image.new("RGB", grab.size, BLACK)
    if look.all_black:
        return out
    mask = Image.new("L", grab.size, 0)
    draw = ImageDraw.Draw(mask)
    for v in painted(look):
        _fill(draw, _rect(v.box, origin), 255)
    for v in look.verdicts:
        if blacked(v):
            _fill(draw, _black_box(v, grab.size, origin), 0)
    for v in painted(look):
        for rect in _control_rects(v, origin):
            _fill(draw, rect, 0)
    for box in extra_black:
        _fill(draw, _rect(box, origin), 0)
    out.paste(grab.convert("RGB"), (0, 0), mask)
    return out


def own_pixels(size: tuple[int, int], origin: tuple[int, int], look: check.Look,
               pixels: Mapping[int, Image.Image]) -> Image.Image | None:
    """Each painted window drawn from its own pixels in stacking order; private and unchecked windows
    as black rectangles at their place. None when a painted window's pixels are missing or the wrong
    size (the caller redoes the look on the fallback path, never a mix)."""
    out = Image.new("RGB", size, BLACK)
    if look.all_black:
        return out
    draw = ImageDraw.Draw(out)
    for v in look.verdicts:
        if v.verdict in PAINTED and v.box is not None and not v.desktop:
            image = pixels.get(v.frame_id)
            if image is None or image.size != (v.box[2], v.box[3]):
                return None
            left, top, _, _ = _rect(v.box, origin)
            out.paste(image.convert("RGB"), (left, top))  # alpha dropped: black (or what's drawn) behind
            for rect in _control_rects(v, origin):
                _fill(draw, rect, BLACK)
        elif blacked(v):
            _fill(draw, _black_box(v, size, origin), BLACK)
    return out


def anything_hidden(look: check.Look) -> bool:
    """Something on screen was blacked out or left out (for the bubble's one-line note)."""
    if look.all_black:
        return True
    return any(blacked(v) or v.hidden_elements or v.hidden_boxes for v in look.verdicts)
