"""Numbers drawn on the screenshot (plan-hands D5): one badge per element, centred on it.

The brain points at an element by the number it sees here; only numbers drawn in the last
observation are accepted (api.py). Pure drawing: no X11, no screen grab.
"""

from __future__ import annotations

from collections.abc import Iterable

from PIL import Image, ImageDraw, ImageFont

MARK_LIMIT = 80  # numbers per observation (S10)
BADGE = (230, 20, 120)  # the badge fill and the element outline
DIGITS = (255, 255, 255)
FONT_SIZE = 14
PAD = 3  # badge padding around the digits
OUTLINE = 2

Box = tuple[int, int, int, int]  # x, y, width, height in screen pixels


def _font() -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=FONT_SIZE)
    except TypeError:  # an old Pillow: its one bitmap font
        return ImageFont.load_default()


def centre(box: Box) -> tuple[int, int]:
    x, y, w, h = box
    return x + w // 2, y + h // 2


def badge_box(number: int, box: Box, origin: tuple[int, int], size: tuple[int, int],
              font=None) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the badge in image pixels: centred on the element's centre,
    pushed inside the image when the element sits at an edge."""
    font = font or _font()
    left, top, right, bottom = font.getbbox(str(number))
    bw, bh = right - left + 2 * PAD, bottom - top + 2 * PAD
    cx, cy = centre(box)
    cx, cy = cx - origin[0], cy - origin[1]
    x0 = min(max(cx - bw // 2, 0), max(size[0] - bw, 0))
    y0 = min(max(cy - bh // 2, 0), max(size[1] - bh, 0))
    return x0, y0, x0 + bw, y0 + bh


def draw_marks(image: Image.Image, marks: Iterable[tuple[int, Box]],
               origin: tuple[int, int] = (0, 0)) -> Image.Image:
    """A copy of `image` (whose top-left is `origin` on the screen) with each element outlined and
    its number on a badge at its centre. At most MARK_LIMIT; outlines first, badges on top."""
    marks = list(marks)[:MARK_LIMIT]
    out = image.convert("RGB")
    draw = ImageDraw.Draw(out)
    font = _font()
    for _, (x, y, w, h) in marks:
        x0, y0 = x - origin[0], y - origin[1]
        draw.rectangle((x0, y0, x0 + w - 1, y0 + h - 1), outline=BADGE, width=OUTLINE)
    for number, box in marks:
        x0, y0, x1, y1 = badge_box(number, box, origin, out.size, font)
        draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=BADGE)
        left, top, _, _ = font.getbbox(str(number))
        draw.text((x0 + PAD - left, y0 + PAD - top), str(number), fill=DIGITS, font=font)
    return out
