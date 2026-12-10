"""What the door refuses before any byte leaves (plan-providers step 2). Each is a `gate.Refused`, so every
place that already handles a refused request handles these too. No request text goes into a message."""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from enum import Enum

from ...privacy import gate


class ProviderRefused(gate.Refused):
    """The door would not hand this request to this provider: nothing was sent."""


class UndeclaredProvider(ProviderRefused):
    """The client's class doesn't declare that it checks the door's seal (CHECKS_SEAL)."""


class UnknownProvider(ProviderRefused):
    """No provider with that name is behind the door (or the name is taken twice or reserved)."""


class ImagesNotAllowed(ProviderRefused):
    """The request holds an image and the provider isn't declared image-capable (TAKES_IMAGES)."""


# ---------- what went wrong when a provider was tried (plan-providers step 3)
#
# Every provider failure is sorted into one kind, whichever provider it came from. The chain router (step 4)
# and the cooldown store (`cooldown.py`) work from the kind only. Nothing here reads or keeps request or
# answer text, and a body passed in is only searched for a few words, never stored or logged.


class FailureKind(str, Enum):
    BUSY = "busy"  # overloaded / unavailable / connection trouble (5xx, transport errors)
    RATE = "rate"  # per-minute limit (429)
    DAILY = "daily"  # per-day limit: back at the next reset
    TOO_LARGE = "too_large"  # this one request is over a size limit (413, "request too large")
    BAD_KEY = "bad_key"  # 401 / 403 / 402: retrying can't fix it
    BAD_REQUEST = "bad_request"  # 400 / 404 / 422: this provider won't take it
    TIMEOUT = "timeout"  # no answer (or no first word) in time
    OTHER = "other"


@dataclass(frozen=True)
class Failure:
    kind: FailureKind
    retry_after: float | None = None  # seconds the provider asked us to wait, if it said


_DAILY = re.compile(r"per[\s_-]?day|daily|\brpd\b|\btpd\b", re.IGNORECASE)
_TOO_LARGE = re.compile(r"request too large|too large|payload too large", re.IGNORECASE)


def retry_after_seconds(headers: Mapping[str, str] | None, now: float | None = None) -> float | None:
    """Seconds to wait from `Retry-After` (a number of seconds or an HTTP date), else from OpenRouter's
    `X-RateLimit-Reset` (epoch milliseconds). None when neither is there or usable. Never negative."""
    if not headers:
        return None
    lowered = {str(k).lower(): v for k, v in headers.items()}
    now = time.time() if now is None else now
    value = lowered.get("retry-after")
    if value is not None:
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            try:
                return max(0.0, parsedate_to_datetime(str(value)).timestamp() - now)
            except (TypeError, ValueError):
                pass
    reset = lowered.get("x-ratelimit-reset")
    if reset is not None:
        try:
            return max(0.0, float(reset) / 1000.0 - now)
        except (TypeError, ValueError):
            pass
    return None


def classify_status(status: int | None, headers: Mapping[str, str] | None = None, body: str = "") -> Failure:
    """The failure for an HTTP status (or an SSE error event's code). `body` is searched, not kept."""
    code = status or 0
    wait = retry_after_seconds(headers)
    if code == 413 or (code in (400, 429) and _TOO_LARGE.search(body or "")):
        return Failure(FailureKind.TOO_LARGE)
    if code == 429:
        return Failure(FailureKind.DAILY if _DAILY.search(body or "") else FailureKind.RATE, wait)
    if code in (401, 402, 403):
        return Failure(FailureKind.BAD_KEY)
    if code in (400, 404, 422):
        return Failure(FailureKind.BAD_REQUEST)
    if code == 408:
        return Failure(FailureKind.TIMEOUT)
    if code in (500, 502, 503, 504, 529):
        return Failure(FailureKind.BUSY, wait)
    return Failure(FailureKind.OTHER)


def _class_names(exc: BaseException) -> set[str]:
    return {cls.__name__ for cls in type(exc).__mro__}


def classify(exc: BaseException) -> Failure:
    """The failure for an exception from an HTTP client: a timeout, a connection error, or an HTTP status
    error. Anything else is OTHER. Works from the exception's class names and its `response`, so this
    module imports no HTTP library (httpx's `TimeoutException`, `TransportError`, `HTTPStatusError`; Gemini's
    own error type is sorted in `gemini.shared_failure`)."""
    names = _class_names(exc)
    if isinstance(exc, TimeoutError) or "TimeoutException" in names:
        return Failure(FailureKind.TIMEOUT)
    if "TransportError" in names:
        return Failure(FailureKind.BUSY)
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if "HTTPStatusError" in names and isinstance(status, int):
        try:
            body = response.text
        except Exception:  # noqa: BLE001 - an unreadable (streamed) body is just "no body"
            body = ""
        return classify_status(status, getattr(response, "headers", None), body)
    return Failure(FailureKind.OTHER)
