"""The spots hidden only because the check wasn't sure, held so the user can be asked about them.

A `Spot` is one row of the question: the touching pieces, each with its original pixels and the mask of
exactly what was blacked. Memory only, for one request: nothing here is written, logged or sent, and the repr
shows no pixels. Only `privacy/gate.py` turns an approved spot back into pixels that can be sent.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from PIL import Image

Box = tuple[int, int, int, int]  # left, top, right, bottom in the image


@dataclass(frozen=True)
class Part:
    box: Box
    original: Image.Image = field(repr=False)  # the box's pixels before they were blacked
    painted: Image.Image = field(repr=False)  # "L": 255 where the check blacked them


@dataclass(frozen=True)
class Spot:
    why: str  # one of the fixed phrases in privacy/ocr.py, never screen text
    parts: tuple[Part, ...] = field(repr=False)

    @property
    def box(self) -> Box:
        boxes = [p.box for p in self.parts]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))


def _touching(a: Box, b: Box) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def collect(original: Image.Image, asks: Sequence) -> tuple[Spot, ...]:
    """The check's asks ((ltrb box, mask or None for the whole box, why)) as spots, touching ones in one,
    top to bottom."""
    groups: list[list[tuple]] = []
    for ask in asks:
        joined = [g for g in groups if any(_touching(ask[0], other[0]) for other in g)]
        groups = [g for g in groups if g not in joined] + [[ask] + [a for g in joined for a in g]]
    out = []
    for group in groups:
        group.sort(key=lambda a: (a[0][1], a[0][0]))
        parts = tuple(Part(box, original.crop(box).convert("RGB"),
                           painted.copy() if painted is not None else Image.new("L", (box[2] - box[0], box[3] - box[1]),
                                                                               255))
                      for box, painted, _ in group)
        out.append(Spot(group[0][2], parts))
    return tuple(sorted(out, key=lambda s: (s.box[1], s.box[0])))


def paste(onto: Image.Image, parts: Sequence[Part], offset: tuple[int, int] = (0, 0),
          keep: Sequence[Part] = ()) -> None:
    """Put the parts' original pixels back where they were blacked, except any pixel a kept part also
    blacked. `offset`: where `onto`'s top-left sits in the image."""
    ox, oy = offset
    allowed = Image.new("L", onto.size, 0)
    colours = Image.new("RGB", onto.size)
    for part in parts:
        at = (part.box[0] - ox, part.box[1] - oy)
        allowed.paste(255, at, part.painted)
        colours.paste(part.original, at, part.painted)
    for part in keep:
        allowed.paste(0, (part.box[0] - ox, part.box[1] - oy), part.painted)
    onto.paste(colours, (0, 0), allowed)
