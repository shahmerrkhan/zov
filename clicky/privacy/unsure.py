"""The spots hidden only because the check wasn't sure, so the user can unhide them for later prompts.

A `Spot` is one line of the picture, trimmed to its visible marks: exactly the pixels unhiding would send, and a
fingerprint of them. The user's choice is remembered by that fingerprint alone, so the same pixels anywhere are
the same piece and any changed pixel is a new one. Memory only: nothing here is written, logged or sent, and the
repr shows no pixels. Only `privacy/gate.py` turns a chosen spot back into pixels that can be sent.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field

from PIL import Image, ImageChops

Box = tuple[int, int, int, int]  # left, top, right, bottom in the image

INK = 24  # a pixel this far from the background colour (any channel) is part of a mark


@dataclass(frozen=True)
class Spot:
    why: str  # one of the fixed phrases in privacy/ocr.py, never screen text
    box: Box  # what unhiding uncovers
    pixels: Image.Image = field(repr=False)  # that box's own pixels, black where the check didn't paint
    painted: Image.Image = field(repr=False)  # "L": 255 where the check blacked them
    key: bytes = field(repr=False)  # the fingerprint of `pixels`


def _runs(used: list[bool]) -> list[tuple[int, int]]:
    out, start = [], None
    for i, on in enumerate([*used, False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            out.append((start, i))
            start = None
    return out


def _marks(area: Image.Image, line: Box) -> Box | None:
    """The visible marks that belong to `line` (a box inside `area`): the unbroken rows of ink that overlap it,
    and their ink from side to side. So a line box a few pixels off still gives the same rectangle."""
    colours = area.getcolors(area.width * area.height)
    background = max(colours)[1]
    red, green, blue = ImageChops.difference(area, Image.new("RGB", area.size, background)).split()
    ink = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v > INK else 0)
    rows = [bool(ink.crop((0, y, area.width, y + 1)).getbbox()) for y in range(area.height)]
    mine = [(a, b) for a, b in _runs(rows) if a < line[3] and line[1] < b]
    if not mine:
        return None
    top, bottom = mine[0][0], mine[-1][1]
    left, _, right, _ = ink.crop((0, top, area.width, bottom)).getbbox()
    return (max(0, left - 1), max(0, top - 1), min(area.width, right + 1), min(area.height, bottom + 1))


def collect(original: Image.Image, asks: Sequence) -> tuple[Spot, ...]:
    """The check's asks ((ltrb box, mask or None for the whole box, why, the line's ltrb box)) as spots, the
    largest first. One with nothing visible in it is left out (it stays black)."""
    out = []
    for box, painted, why, line in asks:
        area = Image.new("RGB", (box[2] - box[0], box[3] - box[1]))
        mask = painted if painted is not None else Image.new("L", area.size, 255)
        area.paste(original.crop(box).convert("RGB"), (0, 0), mask)
        found = _marks(area, (line[0] - box[0], line[1] - box[1], line[2] - box[0], line[3] - box[1]))
        if found is None:
            continue
        pixels, mask = area.crop(found), mask.crop(found)
        key = hashlib.blake2b(f"{pixels.size}".encode() + pixels.tobytes() + mask.tobytes()).digest()
        where = (box[0] + found[0], box[1] + found[1], box[0] + found[2], box[1] + found[3])
        out.append(Spot(why, where, pixels, mask, key))
    return tuple(sorted(out, key=lambda s: (-(s.box[2] - s.box[0]) * (s.box[3] - s.box[1]), s.box[1], s.box[0])))


def uncover(image: Image.Image, chosen: Sequence[Spot], kept: Sequence[Spot]) -> None:
    """Put the chosen spots' pixels back where they were blacked, except any a kept spot also covers."""
    allowed = Image.new("L", image.size, 0)
    colours = Image.new("RGB", image.size)
    for spot in chosen:
        allowed.paste(255, spot.box[:2], spot.painted)
        colours.paste(spot.pixels, spot.box[:2], spot.painted)
    for spot in kept:
        allowed.paste(0, spot.box[:2], spot.painted)
    image.paste(colours, (0, 0), allowed)
