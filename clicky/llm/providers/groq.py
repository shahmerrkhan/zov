"""The Groq client (plan-providers step 5): one provider behind the shared door (`llm/door.py`).

Groq's chat endpoint is OpenAI-shaped: `POST {BASE_URL}/chat/completions` with a bearer key, and with
`stream: true` the answer comes back as data-only server-sent events ended by `data: [DONE]`.

Like every client behind the door it takes only a request the door has sealed (CHECKS_SEAL), and only the
door calls it. Images are ON (`TAKES_IMAGES`) for streamed answers only: Vision answers and Write drafts. Each
sealed (already blacked-out) JPEG, the very copy Gemini would get, goes as a base64 data URL, followed by its
label, and the reply cap is `IMAGE_MAX_TOKENS`. The model for screenshots is the GROQ_VISION_MODEL setting. The
one-shot `generate_text` (small screenshot checks, Act mode checks) refuses an image here whatever the door
does: those stay on Gemini.

Pointing: a Groq picture answer never moves the pointer. `TRUSTED_SIZES` is empty (the by-hand 1600x900 check
was 5 of 6 on the button, 2026-12-06), so nothing is padded and no reply carries `point_y_scale`; the state
machine flies the pointer only for Gemini's answers or a reply with a scale. If a size is ever trusted, a
streamed request holding exactly one picture of that size, for `POINT_MODEL`, is padded with black below
(`gate.pad_square`) and its replies carry `point_y_scale`. The sealed request itself is never changed.

Streaming: each content delta yields a `GeminiReply` whose `text` is the full text so far, so the chain
router's first-word timer works as it does for Gemini. A chunk with no content (the role-only first chunk, a
usage chunk, a reasoning-only delta) is not a first word. Only `delta.content` is ever read: gpt-oss
reasoning text never reaches the bubble.

Vision answers with the answer shapes get `GROQ_FORMAT_PROMPT` appended to the system message, and their text is
passed through `tidy_math`. Other requests (Write drafts, checks) go and come back unchanged.

Errors: an HTTP error or an SSE error event is raised as `httpx.HTTPStatusError` carrying the real status, the
headers (for `retry-after`) and the body, so `providers/errors.classify` sorts it into the shared kinds. The
key is held only in the request header, never in a log line, message or repr. Nothing here logs request,
screen or answer text.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ...config import settings
from ...privacy import gate
from ..gemini import GeminiReply, UnsealedRequest, types
from ..prompts import ANSWER_SHAPE_PROMPT, GROQ_FORMAT_PROMPT
from . import base, errors

logger = logging.getLogger(__name__)

BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MAX_TOKENS = 4096  # Groq counts the cap against its tokens-per-minute limit (8K on the free tier)
KEEPALIVE_S = 120.0
# connect fast; no overall read limit while the answer streams (the router cancels a try that has no first
# word in time), but a stream that goes silent for a minute is broken
_TIMEOUT = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)
IMAGE_MAX_TOKENS = 2048  # a screenshot and its reply must fit the same tokens-per-minute limit
_REASONING_MODELS = ("openai/gpt-oss",)  # the models that take a `reasoning_effort` level
_NO_REASONING_MODELS = ("qwen/qwen3.8",)  # sent "none": no thinking in the reply, a faster first word
POINT_MODEL = "qwen/qwen3.8-27b"  # the only model whose pointing was tried on padded pictures
TRUSTED_SIZES: frozenset[tuple[int, int]] = frozenset()  # (width, height); empty: nothing is padded
_UNKNOWN_STATUS = 520  # an SSE error event with no usable code: sorted as "other"


def _plain(text: object) -> str:
    """The gate's str subclasses as plain strings for the JSON body (the request is checked sealed first)."""
    return str.__str__(text) if isinstance(text, str) else str(text)


def reasoning_effort(model: str, thinking_level: str) -> str | None:
    """`reasoning_effort` for the model: gpt-oss takes a level ("low" / "medium" / "high" pass through, the
    old "minimal" becomes "low", anything else "medium"); qwen3.8 is always "none". None: leave it out."""
    if model.startswith(_NO_REASONING_MODELS):
        return "none"
    if not model.startswith(_REASONING_MODELS):
        return None
    level = (thinking_level or "").strip().lower()
    if level in ("low", "medium", "high"):
        return level
    return "low" if level == "minimal" else "medium"


def _require_sealed(request: Any, system_prompt: object) -> None:
    if not gate.is_sealed(request, system_prompt):
        raise UnsealedRequest("groq: the request wasn't sealed by the provider door")


def _shaped(system: str) -> bool:
    """A Vision answer with the answer shapes: the only requests that get Groq's format rules."""
    return ANSWER_SHAPE_PROMPT in system


# Qwen drifts from the "$...$ only" rule; these forms would show as typed text, so they are rewritten.
_CODE = re.compile(r"(```.*?(?:```|\Z)|`[^`\n]*`)", re.DOTALL)
_BRACKETS = re.compile(r"\\\[(.+?)\\\]|\\\((.+?)\\\)|\$\$(.+?)\$\$", re.DOTALL)
_OPEN = re.compile(r"(?:\\\[|^[ \t]*\$\$)[ \t]*(?:\n|\Z)", re.MULTILINE)  # a display block still being written
_LOOKS_MATH = re.compile(r"[\\^_=+*/<>0-9-]|^\s*[A-Za-z]\s*$")
_DOLLARS = re.compile(r"(\$[^$\n]+\$)")


def _one_line(body: str) -> str:
    return " ".join(line.strip() for line in body.split("\n") if line.strip())


def _delimited(match: re.Match[str]) -> str:
    square, round_, dollars = match.groups()
    if dollars is not None:
        return f"${_one_line(dollars)}$" if "\n" in dollars else match.group(0)  # one line already draws
    body = _one_line(square if square is not None else round_)
    return f"${body}$" if body and "$" not in body and _LOOKS_MATH.search(body) else match.group(0)


def _unboxed(text: str, wrap: bool) -> str:
    """`\\boxed{X}` as X (as $X$ when `wrap`: it stood outside dollars). An unclosed one is left."""
    at = text.find("\\boxed{")
    while at >= 0:
        start, depth = at + len("\\boxed{"), 1
        for end in range(start, len(text)):
            depth += (text[end] == "{") - (text[end] == "}")
            if not depth:
                body = text[start:end]
                text = text[:at] + (f"${body}$" if wrap else body) + text[end + 1 :]
                break
        else:
            return text
        at = text.find("\\boxed{")
    return text


def _tidy_prose(text: str, final: bool) -> str:
    text = _BRACKETS.sub(_delimited, text)
    if not final:
        opened = _OPEN.search(text)
        if opened:  # shown as readable math until it closes, never as a bare \[ or $$
            body = _one_line(text[opened.end() :])
            text = text[: opened.start()] + ("$" + body if body else "")
    parts = _DOLLARS.split(text)
    for i, part in enumerate(parts):
        if i % 2:
            parts[i] = re.sub(r"\\implies(?![A-Za-z])", r"\\Rightarrow", _unboxed(part, wrap=False))
        else:
            parts[i] = _unboxed(part, wrap=True)
    return "".join(parts)


def tidy_math(text: str, final: bool = True) -> str:
    """The reply with its math in the one form the bubble draws. `text` is the whole reply so far. Code (backticks
    and the fix's now: / change to: lines) is never touched."""
    keep = tuple(w.strip().lower() for w in str(settings.math_keep_prefixes).split(",") if w.strip())
    out: list[str] = []
    prose: list[str] = []

    def flush() -> None:
        if prose:
            pieces = _CODE.split("".join(prose))
            out.extend(p if i % 2 else _tidy_prose(p, final) for i, p in enumerate(pieces))
            prose.clear()

    for line in text.splitlines(keepends=True):
        if line.strip().lower().startswith(keep):
            flush()
            out.append(line)
        else:
            prose.append(line)
    flush()
    return "".join(out)


def _image_part(data: bytes) -> dict[str, Any]:
    url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")  # a ClearedImage is a JPEG
    return {"type": "image_url", "image_url": {"url": url}}


def _padded(request: Any, model: str) -> tuple[bytes, float] | None:
    """The one picture padded to a square and its y scale, or None: send the pictures as they are."""
    if model != POINT_MODEL or not TRUSTED_SIZES or len(request.images) != 1:
        return None
    return gate.pad_square(request.images[0].data, TRUSTED_SIZES)


def build_messages(request: Any, system_prompt: object, allow_images: bool = False,
                   picture: bytes | None = None) -> list[dict[str, Any]]:
    """The sealed request as chat messages: system, history turns, then one user turn (each image and its
    label, search results, then the prompt: the order Gemini gets). A request that holds an image is refused
    unless `allow_images`. `picture` (the padded copy) goes in place of the single image's bytes."""
    _require_sealed(request, system_prompt)
    images = getattr(request, "images", None)
    if images and not allow_images:
        logger.warning("groq: request refused: it holds an image and images are switched off")
        raise errors.ImagesNotAllowed("images are switched off for the Groq client")
    messages: list[dict[str, Any]] = []
    system = _plain(system_prompt) if system_prompt is not None else ""
    if system:
        if _shaped(system):
            system += GROQ_FORMAT_PROMPT
        messages.append({"role": "system", "content": system})
    for turn in request.history:
        messages.append({"role": "user", "content": _plain(turn.user_text)})
        messages.append({"role": "assistant", "content": _plain(turn.assistant_text)})
    parts = []
    if request.search_context:
        parts.append(_plain(request.search_context))
    parts.append(_plain(request.user_prompt))
    if not images:
        messages.append({"role": "user", "content": "\n\n".join(parts)})
        return messages
    content: list[dict[str, Any]] = []
    for image in images:
        content.append(_image_part(image.data if picture is None else picture))
        content.append({"type": "text", "text": _plain(image.label)})
    content += [{"type": "text", "text": part} for part in parts]
    messages.append({"role": "user", "content": content})
    return messages


def build_body(request: Any, system_prompt: object, model: str, thinking_level: str, max_tokens: int,
               stream: bool, allow_images: bool = False, picture: bytes | None = None) -> dict[str, Any]:
    messages = build_messages(request, system_prompt, allow_images, picture)
    if request.images:
        max_tokens = min(max_tokens, IMAGE_MAX_TOKENS)
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "max_completion_tokens": max_tokens,
    }
    effort = reasoning_effort(model, thinking_level)
    if effort is not None:
        body["reasoning_effort"] = effort
    return body


def _status_error(status: int, headers: Any, body: bytes | str = b"") -> httpx.HTTPStatusError:
    """An `httpx.HTTPStatusError` for this status, headers and body: what `errors.classify` reads. The
    message holds only the status."""
    content = body if isinstance(body, bytes) else body.encode("utf-8", "replace")
    response = httpx.Response(status, headers=dict(headers or {}), content=content,
                              request=httpx.Request("POST", f"{BASE_URL}/chat/completions"))
    return httpx.HTTPStatusError(f"groq: HTTP {status}", request=response.request, response=response)


def _event_error(error: Any) -> httpx.HTTPStatusError:
    """An SSE `error` event as a status error. The code is read as a status when it is one; the body (searched
    for "per day" or "too large" by the classifier, never kept) is the event's own text."""
    code = error.get("code") if isinstance(error, dict) else None
    try:
        status = int(code)
    except (TypeError, ValueError):
        status = _UNKNOWN_STATUS
    if not 100 <= status <= 599:
        status = _UNKNOWN_STATUS
    return _status_error(status, {}, json.dumps(error, default=str)[:2000])


_FINISH = {"stop": types.FinishReason.STOP, "length": types.FinishReason.MAX_TOKENS}


class GroqClient:
    CHECKS_SEAL = True  # it refuses any request the door didn't seal (_require_sealed); the door checks this
    TAKES_IMAGES = True  # sealed screenshots may go to Groq's picture model (streamed answers only)

    def __init__(self, api_key: str, max_tokens: int = DEFAULT_MAX_TOKENS,
                 http_client: httpx.AsyncClient | None = None) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("groq: no API key")
        self._headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}
        self._max_tokens = max_tokens
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=BASE_URL, timeout=_TIMEOUT, limits=httpx.Limits(keepalive_expiry=KEEPALIVE_S))

    def __repr__(self) -> str:  # never shows the key
        return "GroqClient()"

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def _url(self, path: str) -> str:
        return f"{BASE_URL}{path}"

    async def warm_up(self, model: str) -> bool:
        """Open the connection before a question needs it: asks for the model's description (no prompt, no
        image, no text of the user's). Never raises; returns whether it worked."""
        try:
            response = await self._http.get(self._url(f"/models/{model}"), headers=self._headers)
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - warming is best effort
            logger.debug("groq warm-up failed: %s", type(exc).__name__)
            return False
        return True

    async def stream_response(self, request: Any, system_prompt: Any, model: str,
                              thinking_level: str) -> AsyncIterator[GeminiReply]:
        """Yields a GeminiReply snapshot each time new answer text arrives (`text` is the full text so far);
        the last one carries the finish reason, and one is always yielded even for an empty answer. Errors
        propagate as `httpx` errors that `errors.classify` understands."""
        _require_sealed(request, system_prompt)  # before the picture is touched
        allow_images = base.declares_images(self)
        padded = _padded(request, model) if allow_images else None
        picture, scale = padded if padded is not None else (None, None)
        body = build_body(request, system_prompt, model, thinking_level, self._max_tokens, stream=True,
                          allow_images=allow_images, picture=picture)
        reply = GeminiReply(point_y_scale=scale, max_output_tokens=body["max_completion_tokens"])
        tidy = _shaped(_plain(system_prompt) if system_prompt is not None else "")
        raw = ""
        async with self._http.stream("POST", self._url("/chat/completions"), json=body,
                                     headers=self._headers) as response:
            if response.status_code >= 400:
                raise _status_error(response.status_code, response.headers, await response.aread())
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue  # blank separators and ":" comments
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    raise _event_error(event["error"])
                choices = event.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                piece = delta.get("content")
                finish = _FINISH.get(choice.get("finish_reason") or "")
                changed = False
                if isinstance(piece, str) and piece:
                    raw += piece
                    reply.text = tidy_math(raw, final=False) if tidy else raw
                    changed = True
                if finish is not None:
                    reply.finish_reason = finish
                    changed = True
                if changed:
                    yield reply
        if tidy:
            reply.text = tidy_math(raw)
        yield reply

    async def generate_text(self, request: Any, system_prompt: Any, model: str, thinking_level: str,
                            max_output_tokens: int = 1024) -> str:
        """One short non-streaming answer. "" for an empty reply. Errors propagate."""
        # no picture here: small screenshot checks and Act mode stay on Gemini (a picture is refused)
        body = build_body(request, system_prompt, model, thinking_level, max_output_tokens, stream=False,
                          allow_images=False)
        response = await self._http.post(self._url("/chat/completions"), json=body, headers=self._headers)
        if response.status_code >= 400:
            raise _status_error(response.status_code, response.headers, response.content)
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            return ""
        return content.strip() if isinstance(content, str) else ""
