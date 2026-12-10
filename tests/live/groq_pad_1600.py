"""Commit 4a: does Groq's picture model point right on a 1600x900 screenshot, through the app's own padding path?
(plan-providers section 6, commit 4a.)

RUN BY HAND ONLY, with the user's OK: it spends real calls on the Groq key in this checkout's .env.

    <python> tests/live/groq_pad_1600.py          # preview: prints what it would do; no call is made
    <python> tests/live/groq_pad_1600.py --run    # 6 Groq calls, 0 Gemini calls

- Groq's picture model only. Gemini and OpenRouter are never built or called. At most 6 Groq requests: the cap is
  counted where the HTTP request leaves, so a retry anywhere would hit it too. No retries are made.
- The pointing probe's made-up window, drawn 1600x900 and encoded at quality 75 by the gate (what the app does).
  The client gets the UNPADDED 1600x900 picture. `TRUSTED_SIZES` holds 1600x900 for this run only, so the
  client's own gate pads it to 1600x1600 and says so in the reply's `point_y_scale`. A picture that would go out
  at any other size is refused before it is sent. The real screen is never looked at.
- Three button places, each twice. The returned point is mapped back to 0-1000 of the 1600x900 picture with the
  reply's own `point_y_scale`. A missing scale, a missing point or an error counts as a miss.
- PASS = 6 of 6 on the button. The code in the picture must be read 6 of 6 as well.
- Prints only [POINT] tags, numbers and the failure kind: never a key, a reply or an error body.
- The numbers (no reply text, no key) are saved to .claude/groq-pad-1600-result.txt in this checkout."""
from __future__ import annotations

import asyncio
import base64
import io
import os
import sys

import groq_point_probe as P
from PIL import Image

live, G, D, settings = P.live, P.G, P.D, P.settings
from clicky.llm.providers import groq as GQ

SIZE = (1600, 900)
PADDED = (SIZE[0], SIZE[0])
MAX_CALLS = 6
CASES = list(P.PLACES) * 2
RESULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".claude",
                      "groq-pad-1600-result.txt")

if len(CASES) > MAX_CALLS:  # a bad edit of CASES must not reach the network
    raise SystemExit(f"{len(CASES)} cases is more than the {MAX_CALLS}-call cap")


class OverCap(Exception):
    """The run asked for a request past the cap. Nothing was sent for it."""


class WrongPicture(Exception):
    """The picture about to leave is not the padded square. Nothing was sent for it."""


def sent_size(body: dict) -> tuple[int, int] | None:
    """The size of the one picture in a request body, read from the JPEG itself."""
    for message in body.get("messages", []):
        content = message.get("content")
        for part in content if isinstance(content, list) else []:
            if part.get("type") == "image_url":
                url = part["image_url"]["url"]
                return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).size
    return None


class CappedGroq(live.SeeingGroq):
    """This script only: counts every request where it leaves, refuses the 7th, and refuses a picture that
    is not the padded square before it is sent."""

    def __init__(self, *args, max_calls: int = MAX_CALLS, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.max_calls, self.calls, self.sizes = max_calls, 0, []
        post = self._http.stream

        def stream(method, url, **how):
            size = sent_size(how["json"])
            if size != PADDED:
                raise WrongPicture(f"{size} would be sent, not {PADDED}")
            if self.calls >= self.max_calls:
                raise OverCap(f"request {self.calls + 1} is past the cap of {self.max_calls}")
            self.calls += 1
            self.sizes.append(size)
            return post(method, url, **how)

        self._http.stream = stream


class trusted:
    """`TRUSTED_SIZES` is 1600x900 inside this block and put back after it."""

    def __enter__(self):
        self.was = GQ.TRUSTED_SIZES
        GQ.TRUSTED_SIZES = frozenset({SIZE})

    def __exit__(self, *_):
        GQ.TRUSTED_SIZES = self.was


def request_for(place: tuple[float, float]):
    image, code, box = P.draw(SIZE, place)  # encoded by the gate at quality 75, unpadded
    request = P.GeminiRequest(user_prompt=G.user_words(P.QUESTION), images=[image])
    return request, code, box


def map_back(x: int, y: int, scale: float | None) -> tuple[float, float] | None:
    """0-1000 on the square -> 0-1000 on the 1600x900 picture, by the reply's own scale. None: no scale."""
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or scale <= 0:
        return None
    return x, y * scale


def report(text: str, scale: float | None, box: tuple[int, int, int, int]) -> tuple[str, bool]:
    """(the line, on the button?). A missing point or a missing scale is a miss."""
    w, h = SIZE
    mx, my = (box[0] + box[2]) / 2 * 1000 / w, (box[1] + box[3]) / 2 * 1000 / h
    truth = f"true middle ({mx:.0f},{my:.0f})"
    found = P.parse_point_tag(text)
    if not found.has_coordinate:
        tags = P._TAG.findall(text)
        return f"MISS returned {tags[-1] if tags else 'no tag'}  {truth}", False
    mapped = map_back(found.x, found.y, scale)
    if mapped is None:
        return f"MISS returned ({found.x},{found.y}) but the reply has no usable point_y_scale  {truth}", False
    distance, inside = P.readings(round(mapped[0]), round(mapped[1]), SIZE, box)["0-1000"]
    where = "ON the button" if inside else ("OFF, in the black" if mapped[1] > 1000 else "OFF")
    line = (f"returned ({found.x},{found.y})  scale {scale:.4f}  mapped ({mapped[0]:.0f},{mapped[1]:.0f})  "
            f"{truth}  {distance:.0f} off  {where}")
    return line, bool(inside)


def verdict(rows: list[dict]) -> tuple[bool, str]:
    """PASS = every one of the 6 calls on the button and the code read in each."""
    hits = sum(r["inside"] for r in rows)
    read = sum(r["read"] for r in rows)
    ok = len(rows) == len(CASES) and hits == len(CASES) and read == len(CASES)
    return ok, (f"{len(rows)} call(s) made; on the button {hits}/{len(CASES)}; code read {read}/{len(CASES)}; "
                f"{'PASS' if ok else 'FAIL'}")


def save(lines: list[str]) -> None:
    """Numbers only (no reply text, no key); a few hundred bytes."""
    try:
        os.makedirs(os.path.dirname(RESULT), exist_ok=True)
        with open(RESULT, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as exc:
        print(f"(result not saved: {type(exc).__name__})")


async def probe(door: D.Door, client: CappedGroq, apart_s: float = P.APART_S, out=print) -> list[dict]:
    model, level = settings.groq_vision_model, settings.groq_fast_thinking_level
    rows: list[dict] = []
    log: list[str] = []

    def say(line: str) -> None:
        out(line)
        log.append(line)

    with trusted():
        for number, place in enumerate(CASES):
            if number:
                await asyncio.sleep(apart_s)
            request, code, box = request_for(place)
            system = G.system_prompt(G.fixed(P.COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT))
            r = await live.one_call(door, "groq", model, level, request, system)
            reply = r["reply"]
            text = str(reply.text)
            scale = getattr(reply, "point_y_scale", None)
            line, inside = report(text, scale, box)
            read = live.plain(code) in live.plain(text)
            first = "-" if r["first"] is None else f"{r['first']:.1f}"
            sent = "x".join(map(str, client.sizes[-1])) if len(client.sizes) > number else "none"
            say(f"{number + 1} sent {sent}  code {'read' if read else 'NOT read'}  first {first} s  "
                f"{r['error'] or line}")
            rows.append({"read": read, "inside": inside and not r["error"], "error": r["error"]})
            if r["kind"] in live.STOPS_PROVIDER:
                say(f"stopped after {number + 1} call(s): {r['kind'].value}")
                break
    say("\n" + verdict(rows)[1])
    say(f"Groq requests sent: {client.calls} (cap {client.max_calls}); Gemini calls: 0")
    save(log)
    return rows


def preview(out=print) -> int:
    """No call. Draws the pictures and runs the client's own padding on each, so the path is shown to work."""
    model = settings.groq_vision_model
    out(f"{len(CASES)} Groq call(s) at most (hard cap {MAX_CALLS}), 0 Gemini calls. Model: {model or '(none)'}")
    out(f"Each picture: {SIZE[0]}x{SIZE[1]}, quality 75, given to the client unpadded; "
        f"the client pads it to {PADDED[0]}x{PADDED[1]}.")
    if model != GQ.POINT_MODEL:
        out(f"NOTE: the client pads only for {GQ.POINT_MODEL}. With this model --run would refuse to start.")
    with trusted():
        for number, place in enumerate(CASES):
            request, _, box = request_for(place)
            got = GQ._padded(request, GQ.POINT_MODEL)
            if got is None:
                out(f"{number + 1} NOT padded: the client's gate gave nothing back")
                return 1
            picture, scale = got
            out(f"{number + 1} in {request.images[0].data.width}x{request.images[0].data.height} -> out "
                f"{picture.width}x{picture.height}  scale {scale:.4f}  button box {box}")
    out("No call was made. Add --run to make them.")
    return 0


async def run() -> int:
    if not settings.groq_api_key.strip() or not settings.groq_vision_model.strip():
        print("GROQ_API_KEY or GROQ_VISION_MODEL is missing. No call was made.")
        return 1
    if settings.groq_vision_model != GQ.POINT_MODEL:
        print(f"GROQ_VISION_MODEL is not {GQ.POINT_MODEL}, the one model the client pads for. No call was made.")
        return 1
    client = CappedGroq(settings.groq_api_key)
    door = D.Door(provider=lambda: None, providers=lambda: [("groq", client)])
    try:
        rows = await probe(door, client)
    finally:
        await door.aclose()
    return 0 if rows and verdict(rows)[0] else 1


def main(argv: list[str]) -> int:
    live.logging.disable(live.logging.CRITICAL)  # no library may print a request, a reply or an error body
    if argv == []:
        return preview()
    if argv != ["--run"]:
        print("Usage: groq_pad_1600.py [--run]. No call was made.")
        return 2
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
