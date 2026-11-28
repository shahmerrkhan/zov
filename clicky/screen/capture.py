from __future__ import annotations

from dataclasses import dataclass

import mss
from PIL import Image

from .monitors import MonitorInfo


# Upper bound of the normalized coordinate space the model points in (0..1000).
NORMALIZED_COORDINATE_MAX = 1000


@dataclass
class CapturedScreen:
    monitor: MonitorInfo
    image_data: bytes  # JPEG-encoded
    width_pixels: int
    height_pixels: int
    is_primary_focus: bool
    is_user_region: bool = False  # True when this came from a manual area selection
    note: str = ""  # the privacy look's bubble note ("Part of the screen was hidden (private).")

    def label_for_model(self) -> str:
        """The text label sent alongside the image so the LLM knows what this is.

        Deliberately has no pixel dimensions: the model answers in a normalized
        0-1000 space (see the system prompt), and pixel sizes next to the image
        invite it to mix the two up.
        """
        from ..privacy import gate

        if self.is_user_region:
            return gate.fixed(
                "user-selected region. "
                "the user explicitly picked this area — focus your answer on what's inside."
            )
        focus = gate.fixed(" — primary focus" if self.is_primary_focus else "")
        return gate.fill("screen{n}{focus}", n=self.monitor.index, focus=focus)

    def global_point_from_normalized(self, norm_x: int, norm_y: int) -> tuple[int, int]:
        """Map a model coordinate (0-1000 across, 0-1000 down) to global screen pixels.

        This is the single place where model coordinates become real pixels,
        for full-monitor captures and user-selected regions alike. Values
        outside 0-1000 are clamped so the cursor can never leave the captured area.
        """
        clamped_x = min(max(norm_x, 0), NORMALIZED_COORDINATE_MAX)
        clamped_y = min(max(norm_y, 0), NORMALIZED_COORDINATE_MAX)
        local_x = round(clamped_x / NORMALIZED_COORDINATE_MAX * (self.monitor.width - 1))
        local_y = round(clamped_y / NORMALIZED_COORDINATE_MAX * (self.monitor.height - 1))
        return self.monitor.global_from_local(local_x, local_y)


def raw_grab(left: int, top: int, width: int, height: int) -> Image.Image:
    """The desktop area's pixels at full size, as an RGB image: never shrunk, encoded, stored, logged
    or sent. Only `clicky/privacy/capture.py` may call this (the no-bypass scan checks it); everything
    else gets its screenshot from there, masked."""
    with mss.mss() as sct:
        grabbed = sct.grab({"left": int(left), "top": int(top), "width": max(1, int(width)),
                            "height": max(1, int(height))})
        return Image.frombytes("RGB", grabbed.size, grabbed.rgb)


def clip_to_desktop(
    x: int, y: int, width: int, height: int, monitors: list[MonitorInfo]
) -> tuple[int, int, int, int] | None:
    """The part of a rectangle that lies on the desktop (all monitors' bounding box), or None."""
    if not monitors or width <= 0 or height <= 0:
        return None
    left = max(x, min(m.x for m in monitors))
    top = max(y, min(m.y for m in monitors))
    right = min(x + width, max(m.x + m.width for m in monitors))
    bottom = min(y + height, max(m.y + m.height for m in monitors))
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top

