"""The Groq client (plan-providers step 5): one provider behind the shared door (`llm/door.py`).

Groq's chat endpoint is OpenAI-shaped: `POST {BASE_URL}/chat/completions` with a bearer key, and with
`stream: true` the answer comes back as data-only server-sent events ended by `data: [DONE]`.

Like every client behind the door it takes only a request the door has sealed (CHECKS_SEAL), and only the
door calls it. It is TEXT ONLY for now: `TAKES_IMAGES` stays False until the live image test (plan step 8)
passes, and the client refuses an image on its own as well, whatever the door does.

Streaming: each content delta yields a `GeminiReply` whose `text` is the full text so far, so the chain
router's first-word timer works as it does for Gemini. A chunk with no content (the role-only first chunk, a
usage chunk, a reasoning-only delta) is not a first word. Only `delta.content` is ever read: gpt-oss
reasoning text never reaches the bubble.

Errors: an HTTP error or an SSE error event is raised as `httpx.HTTPStatusError` carrying the real status, the
headers (for `retry-after`) and the body, so `providers/errors.classify` sorts it into the shared kinds. The
key is held only in the request header, never in a log line, message or repr. Nothing here logs request,
screen or answer text.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ...privacy import gate
from ..gemini import GeminiReply, UnsealedRequest, types
from . import errors

logger = logging.getLogger(__name__)

BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MAX_TOKENS = 4096  # Groq counts the cap against its tokens-per-minute limit (8K on the free tier)
KEEPALIVE_S = 120.0
# connect fast; no overall read limit while the answer streams (the router cancels a try that has no first
# word in time), but a stream that goes silent for a minute is broken
_TIMEOUT = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)
_REASONING_MODELS = ("openai/gpt-oss",)  # the models that take `reasoning_effort`
_UNKNOWN_STATUS = 520  # an SSE error event with no usable code: sorted as "other"


def _plain(text: object) -> str:
    """The gate's str subclasses as plain strings for the JSON body (the request is checked sealed first)."""
    return str.__str__(text) if isinstance(text, str) else str(text)


def reasoning_effort(model: str, thinking_level: str) -> str | None:
    """`reasoning_effort` for the model: only gpt-oss takes it; "low" / "medium" / "high" pass through, the
    old "minimal" becomes "low", anything else "medium". None means leave it out."""
    if not model.startswith(_REASONING_MODELS):
        return None
    level = (thinking_level or "").strip().lower()
    if level in ("low", "medium", "high"):
        return level
    return "low" if level == "minimal" else "medium"


def _require_sealed(request: Any, system_prompt: object) -> None:
    if not gate.is_sealed(request, system_prompt):
        raise UnsealedRequest("groq: the request wasn't sealed by the provider door")


def build_messages(request: Any, system_prompt: object) -> list[dict[str, str]]:
    """The sealed request as chat messages: system, history turns, then one user turn (search results, then
    the prompt). A request that holds an image is refused: this client is text only."""
    _require_sealed(request, system_prompt)
    if getattr(request, "images", None):
        logger.warning("groq: request refused: it holds an image and this client is text only")
        raise errors.ImagesNotAllowed("the Groq client is text only")
    messages: list[dict[str, str]] = []
    system = _plain(system_prompt) if system_prompt is not None else ""
    if system:
        messages.append({"role": "system", "content": system})
    for turn in request.history:
        messages.append({"role": "user", "content": _plain(turn.user_text)})
        messages.append({"role": "assistant", "content": _plain(turn.assistant_text)})
    parts = []
    if request.search_context:
        parts.append(_plain(request.search_context))
    parts.append(_plain(request.user_prompt))
    messages.append({"role": "user", "content": "\n\n".join(parts)})
    return messages


def build_body(request: Any, system_prompt: object, model: str, thinking_level: str, max_tokens: int,
               stream: bool) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": build_messages(request, system_prompt),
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
    TAKES_IMAGES = False  # text only until the live image test passes (plan step 8)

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
        body = build_body(request, system_prompt, model, thinking_level, self._max_tokens, stream=True)
        reply = GeminiReply()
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
                    reply.text += piece
                    changed = True
                if finish is not None:
                    reply.finish_reason = finish
                    changed = True
                if changed:
                    yield reply
        yield reply

    async def generate_text(self, request: Any, system_prompt: Any, model: str, thinking_level: str,
                            max_output_tokens: int = 1024) -> str:
        """One short non-streaming answer. "" for an empty reply. Errors propagate."""
        body = build_body(request, system_prompt, model, thinking_level, max_output_tokens, stream=False)
        response = await self._http.post(self._url("/chat/completions"), json=body, headers=self._headers)
        if response.status_code >= 400:
            raise _status_error(response.status_code, response.headers, response.content)
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            return ""
        return content.strip() if isinstance(content, str) else ""
