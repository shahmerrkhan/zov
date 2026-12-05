"""The live check of the provider chain (plan-providers step 8): Groq and Gemini, text and screenshots.

RUN BY HAND ONLY, with the user's OK: it spends real calls on the keys in this checkout's .env.

    <python> tests/live/provider_live.py         # prints what it would do; no call is made
    <python> tests/live/provider_live.py --run   # makes the calls (about 10 minutes)
    <python> tests/live/provider_live.py --run --groq-images   # only Groq's 5 picture tries (about 4 minutes)

--groq-images keeps the same pass rule and also saves what it prints to RESULT_FILE (without --run: no call).

- Everything sent is made up: the questions, and screenshots drawn in memory here. The real screen is never
  looked at. Requests are built from the privacy gate's types and go through the provider door.
- Groq images are switched on inside this script only (a subclass); the app's client is untouched.
- Each try is one call: no retry anywhere. At most MAX_CALLS per provider. A provider's image run stops at
  its first failure; a bad key or a limit stops that provider. Groq calls are about a minute apart (its
  tokens-per-minute limit), so a limit isn't hit by the test itself.
- It prints pass/fail, times, the HTTP status and the error code. Never a key, a reply or an error body, and
  only --groq-images writes to disk. OpenRouter is never loaded or called.
- An image try passes when, within PASS_WITHIN_S, the reply contains the code drawn in the picture and no
  thinking text. The pointing tag is reported, not judged."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ["OPENROUTER_API_KEY"] = ""  # before the settings are read: this run has no use for it

from PIL import Image, ImageDraw, ImageFont

from clicky.config import settings
from clicky.llm import door as D
from clicky.llm.gemini import GeminiClient, GeminiReply, GeminiRequest, LabeledImage, shared_failure
from clicky.llm.point_parser import parse_point_tag
from clicky.llm.prompts import COMPANION_NO_SCREEN_SYSTEM_PROMPT, COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT
from clicky.llm.providers import errors
from clicky.llm.providers.chain import DEFAULT_CAPS, STRONG_CAP_S
from clicky.llm.providers.groq import GroqClient
from clicky.privacy import gate as G
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo

MAX_CALLS = 10  # per provider: 3 fast text, 2 strong text, 5 images
PASS_WITHIN_S = 30.0
GIVE_UP_S = 60.0
APART_S = {"groq": 61.0, "gemini": 5.0}
SIZE = (1280, 720)
RESULT_FILE = Path(__file__).resolve().parents[2] / ".claude" / "groq-images-result.txt"
STOPS_PROVIDER = (errors.FailureKind.BAD_KEY, errors.FailureKind.RATE, errors.FailureKind.DAILY)

QUESTIONS = (  # (question, what a right answer contains)
    ("what is 17 plus 25? answer with the number.", "42"),
    ("what is the capital city of japan?", "tokyo"),
    ("spell the word 'cat' backwards.", "tac"),
)


class SeeingGroq(GroqClient):
    TAKES_IMAGES = True  # this script only


def made_up_screen() -> tuple[LabeledImage, str, tuple[float, float, float, float]]:
    """A drawn window with a random code and a SAVE button: the sealed-ready image, the code, and the
    button's box on the 0-1000 scale."""
    letters = "ACDEFHKMNPRTVWXY"
    code = f"{random.choice(letters)}{random.choice(letters)}-{''.join(random.choice('234679') for _ in range(4))}"
    image = Image.new("RGB", SIZE, (235, 235, 238))
    draw = ImageDraw.Draw(image)
    big, small = ImageFont.load_default(size=56), ImageFont.load_default(size=28)
    draw.rectangle((60, 40, 1220, 100), fill=(60, 70, 90))
    draw.text((80, 55), "Practice window (made up)", font=small, fill=(255, 255, 255))
    draw.text((120, 180), f"Order code: {code}", font=big, fill=(20, 20, 20))
    x, y = random.choice(((140, 520), (560, 520), (980, 520), (980, 300)))
    draw.rectangle((x, y, x + 180, y + 70), fill=(40, 110, 220))
    draw.text((x + 48, y + 20), "SAVE", font=small, fill=(255, 255, 255))
    data = G.encode(G.from_mask(image, (0, 0), True))
    label = CapturedScreen(MonitorInfo(1, 0, 0, *SIZE), data, *SIZE, True).label_for_model()
    box = (x * 1000 / SIZE[0], y * 1000 / SIZE[1], (x + 180) * 1000 / SIZE[0], (y + 70) * 1000 / SIZE[1])
    return LabeledImage(data, label), code, box


def plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def short(value: object) -> str:
    """An error code fit to print: a short word or number, nothing else."""
    text = str(value)
    return text if re.fullmatch(r"[A-Za-z0-9_.\-]{1,60}", text) else "-"


def describe(exc: BaseException) -> tuple[errors.FailureKind, str]:
    failure = errors.classify(exc)
    if failure.kind is errors.FailureKind.OTHER:
        failure = shared_failure(exc)
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) or getattr(exc, "code", None)
    code = getattr(exc, "status", None)  # Gemini's own errors
    if code is None and response is not None:
        try:
            error = response.json()["error"]
            code = error.get("code") or error.get("type")
        except Exception:  # noqa: BLE001 - no readable code
            code = None
    return failure.kind, f"{failure.kind.value} {type(exc).__name__} http={short(status)} code={short(code)}"


def pointing(text: str, box: tuple[float, float, float, float]) -> str:
    found = parse_point_tag(text)
    if not found.has_coordinate:
        return "point: none"
    inside = box[0] <= found.x <= box[2] and box[1] <= found.y <= box[3]
    off = math.hypot(found.x - (box[0] + box[2]) / 2, found.y - (box[1] + box[3]) / 2)
    return f"point: {'on the button' if inside else 'OFF'} ({off:.0f}/1000 from its middle)"


async def one_call(door, provider: str, model: str, level: str, request, system) -> dict:
    loop = asyncio.get_running_loop()
    began = loop.time()
    first, reply = None, GeminiReply()
    result = {"kind": None, "error": "", "reply": reply}
    stream = door.stream_response(request, system, model, level, provider=provider)
    try:
        async with asyncio.timeout(GIVE_UP_S):
            async for reply in stream:
                if reply.text and first is None:
                    first = loop.time() - began
        result["reply"] = reply
    except Exception as exc:  # noqa: BLE001 - every failure is a result
        result["kind"], result["error"] = describe(exc)
    finally:
        with contextlib.suppress(Exception):  # closing a broken stream may fail; the result stands
            await stream.aclose()
    result["first"], result["total"] = first, loop.time() - began
    return result


def tries(provider: str) -> list[tuple[str, str, str]]:
    """(group, model, thinking level), in the order they run."""
    if provider == "groq":
        fast = (settings.groq_fast_model, settings.groq_fast_thinking_level)
        strong = (settings.groq_model, settings.groq_thinking_level)
        image = (settings.groq_vision_model, settings.groq_fast_thinking_level)
    else:
        fast = (settings.gemini_fast_model, settings.gemini_fast_thinking_level)
        strong = (settings.gemini_model, settings.gemini_thinking_level)
        image = fast
    out = [("text", *fast)] * 3 + [("text strong", *strong)] * 2 + [("image", *image)] * 5
    return [t for t in out if t[1].strip()]


async def check_provider(door, provider: str, rows: list, only: str | None = None) -> None:
    calls, image_failed = 0, False
    for number, (group, model, level) in enumerate(tries(provider)):
        if only and group != only:
            continue
        if group == "image" and image_failed:
            continue
        if calls >= MAX_CALLS:
            break
        if calls:
            await asyncio.sleep(APART_S[provider])
        if group == "image":
            image, code, box = made_up_screen()
            request = GeminiRequest(
                user_prompt=G.user_words("read me the order code, and point at the save button."), images=[image])
            system = G.system_prompt(G.fixed(COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT))
            want = code
        else:
            question, want = QUESTIONS[number % len(QUESTIONS)]
            request = GeminiRequest(user_prompt=G.user_words(question))
            system = G.system_prompt(G.fixed(COMPANION_NO_SCREEN_SYSTEM_PROMPT))
        calls += 1
        r = await one_call(door, provider, model, level, request, system)
        text = str(r["reply"].text)
        why = r["error"]
        if not why and not text:
            why = "blocked" if r["reply"].was_blocked else "empty reply"
        if not why and plain(want) not in plain(text):
            why = "wrong answer"
        if not why and ("<think" in text or "</think" in text):
            why = "thinking text in the reply"
        if not why and group == "image" and r["total"] > PASS_WITHIN_S:
            why = f"slower than {PASS_WITHIN_S:.0f} s"
        cap = STRONG_CAP_S if group == "text strong" else DEFAULT_CAPS[provider]
        row = {"provider": provider, "group": group, "model": model, "ok": not why, "why": why,
               "first": r["first"], "total": r["total"], "over": r["first"] is not None and r["first"] > cap}
        rows.append(row)
        extra = f"  {pointing(text, box)}" if group == "image" and text else ""
        first = "-" if r["first"] is None else f"{r['first']:.1f}"
        print(f"{provider:7} {group:11} {model:26} {'pass' if row['ok'] else 'FAIL'}  first {first} s  "
              f"total {r['total']:.1f} s{'  OVER the chain cap' if row['over'] else ''}  {why}{extra}", flush=True)
        if why and group == "image":
            image_failed = True
        if r["kind"] in STOPS_PROVIDER:
            print(f"{provider}: stopped after {calls} call(s): {r['kind'].value}", flush=True)
            return
    print(f"{provider}: {calls} call(s) made", flush=True)


def span(rows: list, name: str) -> str:
    values = [r[name] for r in rows if r[name] is not None]
    return f"{min(values):.1f}-{max(values):.1f} s" if values else "-"


def summary(rows: list, providers: tuple[str, ...] = ("groq", "gemini")) -> None:
    print("\nprovider group       model                      passed  first word     total          over cap  errors")
    keys = list(dict.fromkeys((r["provider"], r["group"], r["model"]) for r in rows))
    for key in keys:
        group = [r for r in rows if (r["provider"], r["group"], r["model"]) == key]
        failed = "; ".join(dict.fromkeys(r["why"] for r in group if r["why"]))
        print(f"{key[0]:8} {key[1]:11} {key[2]:26} {sum(r['ok'] for r in group)}/{len(group):<5} "
              f"{span(group, 'first'):14} {span(group, 'total'):14} {sum(r['over'] for r in group):<9} {failed}")
    for provider in providers:
        passed = sum(r["ok"] for r in rows if r["provider"] == provider and r["group"] == "image")
        print(f"{provider} images: {'PASSED 5 of 5' if passed == 5 else f'NOT passed ({passed} of 5)'}")


async def run() -> int:
    groq = SeeingGroq(settings.groq_api_key) if settings.groq_api_key.strip() else None
    gemini = (GeminiClient(settings.gemini_api_key, max_tokens=settings.max_tokens)
              if settings.gemini_api_key.strip() else None)
    door = D.Door(provider=lambda: gemini, providers=lambda: [("groq", groq)] if groq else [])
    rows: list = []
    try:
        for provider, client in (("groq", groq), ("gemini", gemini)):
            if client is None:
                print(f"{provider}: no key in .env, skipped")
                continue
            await check_provider(door, provider, rows)
    finally:
        await door.aclose()
        summary(rows)
    return 0 if rows and all(r["ok"] for r in rows) else 1


class Tee:
    """Everything printed goes to the screen and to the result file."""

    def __init__(self, *streams) -> None:
        self.streams = streams

    def write(self, text: str) -> int:
        for stream in self.streams:
            stream.write(text)
        return len(text)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()


async def run_groq_images() -> int:
    if not settings.groq_api_key.strip() or not settings.groq_vision_model.strip():
        print("GROQ_API_KEY or GROQ_VISION_MODEL is missing. No call was made.")
        return 1
    RESULT_FILE.parent.mkdir(exist_ok=True)
    rows: list = []
    # the file is opened before the first call: if it can't be written, nothing is spent
    with RESULT_FILE.open("w") as saved, contextlib.redirect_stdout(Tee(sys.stdout, saved)):
        groq = SeeingGroq(settings.groq_api_key)
        door = D.Door(provider=lambda: None, providers=lambda: [("groq", groq)])
        try:
            await check_provider(door, "groq", rows, only="image")
        finally:
            await door.aclose()
            summary(rows, ("groq",))
    print(f"saved to {RESULT_FILE}")
    return 0 if len(rows) == 5 and all(r["ok"] for r in rows) else 1


def main() -> int:
    logging.disable(logging.CRITICAL)  # no library may print a request, a reply or an error body
    if sys.argv[1:] == ["--run", "--groq-images"]:
        return asyncio.run(run_groq_images())
    if sys.argv[1:] == ["--groq-images"]:
        planned = [t for t in tries("groq") if t[0] == "image"]
        print(f"groq: {len(planned)} picture call(s) at most, {settings.groq_vision_model}")
        print("No call was made. Add --run to make them.")
        return 0
    if sys.argv[1:] != ["--run"]:
        for provider in ("groq", "gemini"):
            planned = tries(provider)
            key = "set" if getattr(settings, f"{provider}_api_key").strip() else "MISSING"
            print(f"{provider}: key {key}, {len(planned)} call(s): " +
                  ", ".join(f"{group} {model}" for group, model, _ in dict.fromkeys(planned)))
        print("No call was made. Add --run to make them.")
        return 0
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
