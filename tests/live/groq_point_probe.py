"""Why does Groq's picture model point wrong? (plan-providers section 5, commit 0.)

RUN BY HAND ONLY, with the user's OK: it spends real calls on the Groq key in this checkout's .env.

    <python> tests/live/groq_point_probe.py                 # prints what it would do; no call is made
    <python> tests/live/groq_point_probe.py --run a         # Round A: 6 calls
    <python> tests/live/groq_point_probe.py --run b         # Round B: 6 calls, only if A is unclear

- Groq only. Gemini and OpenRouter are never built or called.
- Every picture is drawn in memory here. The real screen is never looked at.
- One call per case, no retry. A bad key or a limit stops the run. Calls are about a minute apart.
- It prints the returned x,y next to the button's true middle on the 0-1000 scale and in pixels, whether the
  code in the picture was read, and the failure kind. Never a key, a reply (only its [POINT] tag) or an error
  body. Nothing is written to disk.

Round A: the prompt Clicky uses today, three button places on a 1000x1000 picture and on a 1280x720 one. On
the square picture pixels and the 0-1000 scale are the same numbers; on the wide one they differ.
Round B: the 1280x720 places again, three asked for pixel coordinates, three with thinking switched on."""
from __future__ import annotations

import asyncio
import math
import random
import re
import sys

import provider_live as live  # puts the repo on sys.path and blanks the OpenRouter key
from PIL import Image, ImageDraw, ImageFont

from clicky.config import settings
from clicky.llm import door as D
from clicky.llm.gemini import GeminiRequest, LabeledImage
from clicky.llm.point_parser import parse_point_tag
from clicky.llm.prompts import COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT
from clicky.privacy import gate as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo

APART_S = 61.0
ROUND_CALLS = 6
BUTTON = (180, 70)
SQUARE, WIDE = (1000, 1000), (1280, 720)
PLACES = ((0.10, 0.75), (0.70, 0.40), (0.40, 0.60))  # the button's top-left, as a share of the picture
QUESTION = "read me the order code, and point at the save button."
PIXEL_QUESTION = (" this picture is {w}x{h} pixels. in the pointing tag, give x and y in pixels of this "
                  "picture, not on the 0-1000 scale.")
CASES = {
    "a": [(size, place, "today") for size in (SQUARE, WIDE) for place in PLACES],
    "b": [(WIDE, place, variant) for variant in ("pixels", "thinking") for place in PLACES],
}
_TAG = re.compile(r"\[POINT:[^\]\n]{0,60}\]")


class Thinking(live.SeeingGroq):
    """This script only: the same request with thinking on and kept out of the reply."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        post = self._http.stream

        def stream(method, url, **how):
            how["json"] = {**how["json"], "reasoning_effort": "low", "reasoning_format": "hidden"}
            return post(method, url, **how)

        self._http.stream = stream


def draw(size: tuple[int, int], place: tuple[float, float]):
    """A made-up window: (sealed-ready image, the code in it, the button's box in pixels)."""
    letters = "ACDEFHKMNPRTVWXY"
    code = f"{random.choice(letters)}{random.choice(letters)}-{''.join(random.choice('234679') for _ in range(4))}"
    image = Image.new("RGB", size, (235, 235, 238))
    pen = ImageDraw.Draw(image)
    big, small = ImageFont.load_default(size=56), ImageFont.load_default(size=28)
    pen.rectangle((60, 40, size[0] - 60, 100), fill=(60, 70, 90))
    pen.text((80, 55), "Practice window (made up)", font=small, fill=(255, 255, 255))
    pen.text((120, 180), f"Order code: {code}", font=big, fill=(20, 20, 20))
    x, y = round(place[0] * size[0]), round(place[1] * size[1])
    box = (x, y, x + BUTTON[0], y + BUTTON[1])
    pen.rectangle(box, fill=(40, 110, 220))
    pen.text((x + 48, y + 20), "SAVE", font=small, fill=(255, 255, 255))
    data = G.encode(G.from_mask(image, (0, 0), True))
    label = CapturedScreen(MonitorInfo(1, 0, 0, *size), data, *size, True).label_for_model()
    return LabeledImage(data, label), code, box


def readings(x: int, y: int, size: tuple[int, int], box: tuple[int, int, int, int]) -> dict:
    """For each way of reading the two numbers: (distance from the middle on 0-1000, on the button?)."""
    w, h = size
    cx, cy = (box[0] + box[2]) / 2 * 1000 / w, (box[1] + box[3]) / 2 * 1000 / h
    out = {}
    for name, (px, py) in (("0-1000", (x, y)), ("pixels", (x * 1000 / w, y * 1000 / h)), ("swapped", (y, x))):
        inside = (box[0] * 1000 / w <= px <= box[2] * 1000 / w) and (box[1] * 1000 / h <= py <= box[3] * 1000 / h)
        out[name] = (math.hypot(px - cx, py - cy), inside)
    return out


def report(text: str, size, box) -> tuple[str, dict | None]:
    w, h = size
    mx, my = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    truth = f"true middle 0-1000 ({mx * 1000 / w:.0f},{my * 1000 / h:.0f}) pixels ({mx:.0f},{my:.0f})"
    found = parse_point_tag(text)
    if not found.has_coordinate:
        tags = _TAG.findall(text)
        return f"returned {tags[-1] if tags else 'no tag'}  {truth}", None
    got = readings(found.x, found.y, size, box)
    parts = "  ".join(f"as {name}: {distance:.0f} off{' ON' if inside else ''}"
                      for name, (distance, inside) in got.items())
    return f"returned ({found.x},{found.y})  {truth}  {parts}", got


async def probe(round_name: str, plain: D.Door, thinking: D.Door, apart_s: float = APART_S,
                out=print) -> list[dict]:
    model, level = settings.groq_vision_model, settings.groq_fast_thinking_level
    rows: list[dict] = []
    for number, (size, place, variant) in enumerate(CASES[round_name][:ROUND_CALLS]):
        if number:
            await asyncio.sleep(apart_s)
        image, code, box = draw(size, place)
        question = QUESTION + (PIXEL_QUESTION.format(w=size[0], h=size[1]) if variant == "pixels" else "")
        request = GeminiRequest(user_prompt=G.user_words(question), images=[image])
        system = G.system_prompt(G.fixed(COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT))
        door = thinking if variant == "thinking" else plain
        r = await live.one_call(door, "groq", model, level, request, system)
        text = str(r["reply"].text)
        line, got = report(text, size, box)
        read = live.plain(code) in live.plain(text)
        first = "-" if r["first"] is None else f"{r['first']:.1f}"
        out(f"{number + 1} {size[0]}x{size[1]} {variant:8} code {'read' if read else 'NOT read'}  first {first} s  "
            f"{r['error'] or line}")
        rows.append({"size": size, "variant": variant, "read": read, "got": got, "error": r["error"]})
        if r["kind"] in live.STOPS_PROVIDER:
            out(f"stopped after {number + 1} call(s): {r['kind'].value}")
            break
    summary(rows, out)
    return rows


def summary(rows: list[dict], out=print) -> None:
    out(f"\n{len(rows)} call(s) made; code read in {sum(r['read'] for r in rows)}")
    for key in dict.fromkeys((r["size"], r["variant"]) for r in rows):
        group = [r["got"] for r in rows if (r["size"], r["variant"]) == key and r["got"]]
        counts = ", ".join(f"{name} {sum(g[name][1] for g in group)}/{len(group)}"
                           for name in ("0-1000", "pixels", "swapped"))
        out(f"{key[0][0]}x{key[0][1]} {key[1]}: on the button when read as {counts}")


async def run(round_name: str) -> int:
    if not settings.groq_api_key.strip() or not settings.groq_vision_model.strip():
        print("GROQ_API_KEY or GROQ_VISION_MODEL is missing. No call was made.")
        return 1
    clients = [live.SeeingGroq(settings.groq_api_key), Thinking(settings.groq_api_key)]
    doors = [D.Door(provider=lambda: None, providers=lambda c=c: [("groq", c)]) for c in clients]
    try:
        rows = await probe(round_name, *doors)
    finally:
        for door in doors:
            await door.aclose()
    return 0 if rows and not any(r["error"] for r in rows) else 1


def main(argv: list[str]) -> int:
    live.logging.disable(live.logging.CRITICAL)  # no library may print a request, a reply or an error body
    if len(argv) != 2 or argv[0] != "--run" or argv[1] not in CASES:
        for name, cases in CASES.items():
            print(f"round {name}: {len(cases)} Groq call(s), {settings.groq_vision_model}: " +
                  ", ".join(dict.fromkeys(f"{size[0]}x{size[1]} {variant}" for size, _, variant in cases)))
        print("No call was made. Add --run a or --run b to make them.")
        return 0
    return asyncio.run(run(argv[1]))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
