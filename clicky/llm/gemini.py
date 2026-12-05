"""LLM client: talks to the Gemini API directly via the google-genai SDK.

Vision requests (screenshots + question, plus optional web search results)
stream back from Gemini. No proxy in between — the API key comes from
GEMINI_API_KEY in .env. Which model to use, and the fallback between the
strong and fast model, is decided by `model_router.py`.

This client is a provider behind the shared provider door (`llm/door.py`, plan-privacy S59): it
takes only a request the door has sealed (every part one of the gate's types, D7-passed), and only
the door calls it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import AsyncIterator

import logging

import httpx
from google import genai
from google.genai import errors, types

from .providers.errors import Failure, FailureKind


logger = logging.getLogger(__name__)



class UnsealedRequest(Exception):
    """The request didn't come through the shared provider door: nothing was sent."""

# How long an idle connection to Gemini is kept open. httpx's default is 5 s, so the connection
# warmed when the input bar opens was gone again by the time the question was typed, and every
# request paid for a new one (about 0.15 s measured). Google closes idle connections itself later.
KEEPALIVE_S = 120.0

# Finish reasons that mean "Gemini stopped on purpose and withheld the answer".
# MAX_TOKENS is handled separately (the answer was cut off, not blocked).
_BLOCKED_FINISH_REASONS = {
    types.FinishReason.SAFETY,
    types.FinishReason.RECITATION,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.SPII,
    types.FinishReason.IMAGE_SAFETY,
    types.FinishReason.IMAGE_PROHIBITED_CONTENT,
    types.FinishReason.IMAGE_RECITATION,
    types.FinishReason.LANGUAGE,
    types.FinishReason.OTHER,
}


@dataclass
class LabeledImage:
    data: bytes
    label: str


@dataclass
class ConversationTurn:
    user_text: str
    assistant_text: str


@dataclass
class GeminiRequest:
    user_prompt: str
    images: list[LabeledImage] = field(default_factory=list)
    history: list[ConversationTurn] = field(default_factory=list)
    # Web search results as plain text, already wrapped as untrusted reference text.
    search_context: str | None = None
    # How closely Gemini looks at the images: "low", "medium" or "high" (None: Gemini's default).
    image_detail: str | None = None


@dataclass
class GeminiReply:
    """Snapshot of a streaming reply. `text` is cumulative (full text so far)."""

    text: str = ""
    finish_reason: types.FinishReason | None = None
    block_reason: str | None = None  # set when Gemini refused the prompt itself
    # Set by a client other than Gemini. `point_y_scale`: what a [POINT] y of this reply is multiplied by,
    # set only when that client padded the picture for this request (None: don't move the pointer).
    # `max_output_tokens`: the cap this request was sent with (None: the app's own setting).
    point_y_scale: float | None = None
    max_output_tokens: int | None = None

    @property
    def was_cut_off(self) -> bool:
        return self.finish_reason == types.FinishReason.MAX_TOKENS

    @property
    def was_blocked(self) -> bool:
        return self.block_reason is not None or self.finish_reason in _BLOCKED_FINISH_REASONS

    def blocked_reason_label(self) -> str:
        reason = self.block_reason or (self.finish_reason.name if self.finish_reason else "unknown")
        return reason.lower().replace("_", " ")


class GeminiErrorKind(Enum):
    BUSY = auto()  # overloaded / temporarily unavailable / network trouble: worth one retry
    RATE_LIMITED = auto()  # per-minute limit: the other model has its own
    DAILY_QUOTA = auto()  # per-day limit: the other model has its own
    BAD_KEY = auto()  # a switch can't fix it
    MODEL_NOT_FOUND = auto()  # a switch can't fix it
    OTHER = auto()  # bad request etc.: a switch can't fix it


def classify_error(exc: BaseException) -> GeminiErrorKind:
    if isinstance(exc, httpx.TransportError):
        return GeminiErrorKind.BUSY
    if not isinstance(exc, errors.APIError):
        return GeminiErrorKind.OTHER

    code = exc.code or 0
    if code == 429:
        # Google names the violated quota in the error details, e.g.
        # "GenerateRequestsPerDayPerProjectPerModel-FreeTier".
        details = json.dumps(exc.details, default=str) if exc.details is not None else ""
        return GeminiErrorKind.DAILY_QUOTA if "PerDay" in details else GeminiErrorKind.RATE_LIMITED
    if code in (500, 502, 503, 504):
        return GeminiErrorKind.BUSY
    if code in (401, 403):
        return GeminiErrorKind.BAD_KEY
    if code == 400 and "API_KEY_INVALID" in json.dumps(exc.details, default=str):
        return GeminiErrorKind.BAD_KEY
    if code == 404:
        return GeminiErrorKind.MODEL_NOT_FOUND
    return GeminiErrorKind.OTHER


_SHARED_KIND = {
    GeminiErrorKind.BUSY: FailureKind.BUSY,
    GeminiErrorKind.RATE_LIMITED: FailureKind.RATE,
    GeminiErrorKind.DAILY_QUOTA: FailureKind.DAILY,
    GeminiErrorKind.BAD_KEY: FailureKind.BAD_KEY,
    GeminiErrorKind.MODEL_NOT_FOUND: FailureKind.BAD_REQUEST,
    GeminiErrorKind.OTHER: FailureKind.OTHER,
}


def shared_failure(exc: BaseException) -> Failure:
    """The provider chain's failure kind for a Gemini error (plan-providers step 3). A timeout is its own
    kind (`classify_error` calls every transport problem busy); everything else follows `classify_error`."""
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return Failure(FailureKind.TIMEOUT)
    return Failure(_SHARED_KIND[classify_error(exc)])


def short_error_message(exc: BaseException) -> str:
    if isinstance(exc, errors.APIError):
        return f"{exc.code} {exc.status}: {exc.message}" if exc.message else f"{exc.code} {exc.status}"
    return f"{type(exc).__name__}: {exc}"


def _detect_image_media_type(image_data: bytes) -> str:
    if len(image_data) >= 4 and image_data[:4] == b"\x89PNG":
        return "image/png"
    return "image/jpeg"


def _media_resolution(request: GeminiRequest) -> types.MediaResolution | None:
    if request.image_detail is None or not request.images:
        return None
    return types.MediaResolution(f"MEDIA_RESOLUTION_{request.image_detail.upper()}")


def _require_sealed(request: GeminiRequest, system_prompt: object = None) -> None:
    from ..privacy import gate

    if not gate.is_sealed(request, system_prompt):
        raise UnsealedRequest("gemini: the request wasn't sealed by the provider door")


def _wire_text(system_prompt: object) -> str:
    """The sealed system prompt as a plain string for the SDK (checked first by `_require_sealed`).
    google-genai turns a str subclass (the gate's SystemPrompt) into an empty Content, so the prompt
    would never reach Gemini (plan-privacy §15 R7, found by the transport recorder)."""
    return str.__str__(system_prompt) if isinstance(system_prompt, str) else system_prompt


def _build_contents(request: GeminiRequest) -> list[types.Content]:
    """The sealed request in Gemini's format; an unsealed one is refused."""
    _require_sealed(request)
    contents: list[types.Content] = []

    for turn in request.history:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=turn.user_text)]))
        contents.append(types.Content(role="model", parts=[types.Part.from_text(text=turn.assistant_text)]))

    parts: list[types.Part] = []
    for image in request.images:
        parts.append(
            types.Part.from_bytes(data=image.data, mime_type=_detect_image_media_type(image.data))
        )
        parts.append(types.Part.from_text(text=image.label))
    if request.search_context:
        parts.append(types.Part.from_text(text=request.search_context))
    parts.append(types.Part.from_text(text=request.user_prompt))

    contents.append(types.Content(role="user", parts=parts))
    return contents


class GeminiClient:
    CHECKS_SEAL = True  # it refuses any request the door didn't seal (_require_sealed); the door checks this
    TAKES_IMAGES = True  # screenshots may go to Gemini (llm/providers/base.py)

    def __init__(self, api_key: str, max_tokens: int = 8192) -> None:
        self._max_tokens = max_tokens
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                async_client_args={"limits": httpx.Limits(keepalive_expiry=KEEPALIVE_S)},
            ),
        )

    async def aclose(self) -> None:
        await self._client.aio.aclose()

    async def warm_up(self, model: str) -> bool:
        """Open the connection to Gemini before a question needs it.

        Asks for the model's description (a free metadata call: no prompt, no image, no text
        of the user's, no tokens). Never raises; returns whether it worked.
        """
        try:
            await self._client.aio.models.get(model=model)
        except Exception as exc:  # noqa: BLE001 - warming is best effort
            logger.debug("gemini warm-up failed: %s", type(exc).__name__)
            return False
        return True

    async def stream_response(
        self,
        request: GeminiRequest,
        system_prompt: str,
        model: str,
        thinking_level: str,
    ) -> AsyncIterator[GeminiReply]:
        """Yields a GeminiReply snapshot every time a chunk arrives.

        `reply.text` is always the full accumulated text so far (not just the
        new delta), matching the original Swift `onTextChunk` semantics. The
        last yielded snapshot carries the finish reason, and one is always
        yielded even if Gemini sends back nothing at all. API errors propagate;
        `classify_error` tells the caller what kind they are.
        """
        _require_sealed(request, system_prompt)
        config = types.GenerateContentConfig(
            system_instruction=_wire_text(system_prompt),
            max_output_tokens=self._max_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel(thinking_level.upper())),
            media_resolution=_media_resolution(request),
        )

        reply = GeminiReply()
        stream = await self._client.aio.models.generate_content_stream(
            model=model,
            contents=_build_contents(request),
            config=config,
        )
        try:
            async for chunk in stream:
                feedback = chunk.prompt_feedback
                if feedback is not None and feedback.block_reason is not None:
                    reply.block_reason = feedback.block_reason.name

                if not chunk.candidates:
                    continue
                candidate = chunk.candidates[0]

                if candidate.finish_reason is not None:
                    reply.finish_reason = candidate.finish_reason

                parts = candidate.content.parts if candidate.content and candidate.content.parts else []
                for part in parts:
                    # Thought summaries are off by default, but never show them if they appear.
                    if part.text and not part.thought:
                        reply.text += part.text

                yield reply
        finally:
            # Closes the underlying HTTP stream when the task is cancelled
            # (bubble dismissed, app quitting, first-word timer) instead of waiting for GC.
            await stream.aclose()

        yield reply

    async def generate_text(
        self,
        request: GeminiRequest,
        system_prompt: str,
        model: str,
        thinking_level: str,
        max_output_tokens: int = 1024,
    ) -> str:
        """One short non-streaming answer (search queries, memory summaries).

        Returns "" for an empty or blocked reply. API errors propagate.
        """
        _require_sealed(request, system_prompt)
        config = types.GenerateContentConfig(
            system_instruction=_wire_text(system_prompt),
            max_output_tokens=max_output_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel(thinking_level.upper())),
            media_resolution=_media_resolution(request),
        )
        response = await self._client.aio.models.generate_content(
            model=model,
            contents=_build_contents(request),
            config=config,
        )
        if not response.candidates:
            return ""
        candidate = response.candidates[0]
        if candidate.finish_reason in _BLOCKED_FINISH_REASONS:
            return ""
        parts = candidate.content.parts if candidate.content and candidate.content.parts else []
        return "".join(part.text for part in parts if part.text and not part.thought).strip()
