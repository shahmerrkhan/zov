"""Does Groq's picture model point right on a wide picture padded to a square? (plan-providers section 5.)

RUN BY HAND ONLY, with the user's OK: it spends real calls on the Groq key in this checkout's .env.

    <python> tests/live/groq_pad_probe.py          # prints what it would do; no call is made
    <python> tests/live/groq_pad_probe.py --run    # 6 calls

- Groq only. Gemini and OpenRouter are never built or called.
- The pointing probe's made-up 1280x720 picture, with black added below it to 1280x1280. The picture stays top
  left. The real screen is never looked at.
- Its three button places, each twice, with today's prompt. One call per case, no retry. A bad key or a limit
  stops the run. Calls are about a minute apart.
- The returned point is read as 0-1000 of the square and mapped back to 0-1000 of the original picture. It
  prints both beside the button's true middle, whether the code was read, and the failure kind. Never a key, a
  reply (only its [POINT] tag) or an error body. Nothing is written to disk."""
from __future__ import annotations

import asyncio
import sys

import groq_point_probe as P
from PIL import Image

live, G, D, settings = P.live, P.G, P.D, P.settings
SIDE = P.WIDE[0]
CASES = list(P.PLACES) * 2


def draw(place: tuple[float, float]):
    """The pointing probe's wide picture, padded before it is encoded: (image, code, box on the original)."""
    real = G.from_mask

    def padded(image, origin, sendable):
        square = Image.new("RGB", (SIDE, SIDE), (0, 0, 0))
        square.paste(image, (0, 0))
        return real(square, origin, sendable)

    G.from_mask = padded  # this script only, and only while this one picture is drawn
    try:
        return P.draw(P.WIDE, place)
    finally:
        G.from_mask = real


def map_back(x: int, y: int) -> tuple[float, float]:
    """0-1000 on the square -> 0-1000 on the original. Past 1000 down means it landed in the black."""
    return x, y * SIDE / P.WIDE[1]


def report(text: str, box: tuple[int, int, int, int]) -> tuple[str, bool | None]:
    w, h = P.WIDE
    mx, my = (box[0] + box[2]) / 2 * 1000 / w, (box[1] + box[3]) / 2 * 1000 / h
    truth = f"true middle ({mx:.0f},{my:.0f})"
    found = P.parse_point_tag(text)
    if not found.has_coordinate:
        tags = P._TAG.findall(text)
        return f"returned {tags[-1] if tags else 'no tag'}  {truth}", None
    px, py = map_back(found.x, found.y)
    distance, inside = P.readings(px, py, P.WIDE, box)["0-1000"]
    where = "ON the button" if inside else ("OFF, in the black" if py > 1000 else "OFF")
    return (f"returned ({found.x},{found.y})  mapped ({px:.0f},{py:.0f})  {truth}  {distance:.0f} off  {where}",
            inside)


async def probe(door: D.Door, apart_s: float = P.APART_S, out=print) -> list[dict]:
    model, level = settings.groq_vision_model, settings.groq_fast_thinking_level
    rows: list[dict] = []
    for number, place in enumerate(CASES):
        if number:
            await asyncio.sleep(apart_s)
        image, code, box = draw(place)
        request = P.GeminiRequest(user_prompt=G.user_words(P.QUESTION), images=[image])
        system = G.system_prompt(G.fixed(P.COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT))
        r = await live.one_call(door, "groq", model, level, request, system)
        text = str(r["reply"].text)
        line, inside = report(text, box)
        read = live.plain(code) in live.plain(text)
        first = "-" if r["first"] is None else f"{r['first']:.1f}"
        out(f"{number + 1} code {'read' if read else 'NOT read'}  first {first} s  {r['error'] or line}")
        rows.append({"read": read, "inside": inside, "error": r["error"]})
        if r["kind"] in live.STOPS_PROVIDER:
            out(f"stopped after {number + 1} call(s): {r['kind'].value}")
            break
    pointed = [r["inside"] for r in rows if r["inside"] is not None]
    out(f"\n{len(rows)} call(s) made; code read in {sum(r['read'] for r in rows)}; "
        f"on the button {sum(pointed)}/{len(pointed)}")
    return rows


async def run() -> int:
    if not settings.groq_api_key.strip() or not settings.groq_vision_model.strip():
        print("GROQ_API_KEY or GROQ_VISION_MODEL is missing. No call was made.")
        return 1
    client = live.SeeingGroq(settings.groq_api_key)
    door = D.Door(provider=lambda: None, providers=lambda: [("groq", client)])
    try:
        rows = await probe(door)
    finally:
        await door.aclose()
    return 0 if rows and not any(r["error"] for r in rows) else 1


def main(argv: list[str]) -> int:
    live.logging.disable(live.logging.CRITICAL)  # no library may print a request, a reply or an error body
    if argv != ["--run"]:
        print(f"{len(CASES)} Groq call(s), {settings.groq_vision_model}: {P.WIDE[0]}x{P.WIDE[1]} padded to "
              f"{SIDE}x{SIDE}")
        print("No call was made. Add --run to make them.")
        return 0
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
