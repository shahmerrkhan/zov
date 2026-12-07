"""The provider chain router (plan-providers step 4): Groq, then OpenRouter, then Gemini last.

One question, one try per provider, in the door's order. A provider is skipped when it has no key (the door
doesn't list it), when it is cooling down after a recent failure (`cooldown.py`), or when the request holds an
image and the provider isn't declared image-capable. A try fails when no first word comes within that
provider's cap, when the answer is empty, or on any error; the failure is sorted into a kind
(`errors.py`), remembered for the cooldown, and the next provider takes over. There is no retry and no busy
retry: a provider that failed is not asked again for this question.

Caps (first word): Groq 3 s, OpenRouter 5 s, Gemini fast 5 s; with the strong button each provider's strong
model gets up to 15 s. The overall limit is 20 s (30 s with the strong button): it bounds the wait for a first
word across all tries, and no new try starts after it. Once a first word arrives the answer streams to the end
with no limit, as `ModelRouter` does. A try cut short by the overall limit (not its own cap) is not held
against the provider.

Everything goes through the door: the router gets the door's own functions (`open_stream`, `names`,
`takes_images`) and never touches a provider client. The request it gets is already sealed. Nothing here logs
request, screen or answer text, or a key: only a provider name, a failure kind and seconds.

`ModelRouter` is untouched and still serves the Gemini-only path; `ChainRouter.answer` has the same shape
(and returns the same `RoutedAnswer`), so the wiring can swap it in (step 7). `fast_tries` is accepted and
ignored for now (Write drafts through the chain come with step 7).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ...privacy import gate
from ..gemini import GeminiReply, shared_failure
from ..model_router import Backup, ModelChoice, RoutedAnswer, RouterError
from . import errors
from .errors import Failure, FailureKind

logger = logging.getLogger(__name__)

OVERALL_S = 20.0
OVERALL_STRONG_S = 30.0
STRONG_CAP_S = 15.0

PICTURES = "groq-pictures"  # Groq's cooldown key for screenshots; text keeps "groq"
MAX_PICTURES = 3
PICTURE_CAP_S = 3.0  # first word, one normal screenshot try
PICTURE_STRONG_CAP_S = 10.0  # first word, Groq as the backup after strong (or alone, strong)

DEFAULT_CAPS = {"groq": 3.0, "openrouter": 5.0, "gemini": 5.0}


@dataclass(frozen=True)
class Slot:
    """One provider in the chain: its name (as the door knows it) and the model for each kind of try."""

    name: str
    fast: ModelChoice
    strong: ModelChoice


def slot(name: str, fast_model: str, strong_model: str, fast_thinking: str = "low",
         strong_thinking: str = "high", fast_cap_s: float | None = None,
         strong_cap_s: float = STRONG_CAP_S) -> Slot:
    cap = DEFAULT_CAPS.get(name, 5.0) if fast_cap_s is None else fast_cap_s
    return Slot(name, ModelChoice("fast", fast_model, fast_thinking, cap),
                ModelChoice("strong", strong_model, strong_thinking, strong_cap_s))


class _Failed(Exception):
    def __init__(self, failure: Failure, detail: str, by_overall: bool = False) -> None:
        super().__init__(detail)
        self.failure = failure
        self.detail = detail
        self.by_overall = by_overall


class ChainRouter:
    """`slots` in chain order (only those the door lists are tried). `open_stream(request, system_prompt, model,
    thinking_level, provider)` is the door's streaming call; `names()` the door's provider list;
    `takes_images(name)` the door's image check. `cooldowns` is a `providers.cooldown.Cooldowns`."""

    def __init__(self, slots: Sequence[Slot], open_stream: Callable[..., AsyncIterator[GeminiReply]],
                 names: Callable[[], list[str]], takes_images: Callable[[str], bool], cooldowns: Any,
                 overall_s: float = OVERALL_S, overall_strong_s: float = OVERALL_STRONG_S,
                 picture_model: str = "", picture_thinking: str = "low") -> None:
        self._slots = list(slots)
        self._open_stream = open_stream
        self._names = names
        self._takes_images = takes_images
        self._cooldowns = cooldowns
        self._overall_s = overall_s
        self._overall_strong_s = overall_strong_s
        self._picture_model = picture_model.strip()
        self._picture_thinking = picture_thinking

    # ---------- screenshots (plan-providers commit 3): Groq's one try, or Groq as the router's backup

    def picture_state(self, request: Any) -> str:
        """"ok": Groq may get this screenshot request. "cooling": it would, but its picture entry is resting.
        "skip": no try, no backup (pictures off, no vision model, no key, or too many pictures)."""
        images = getattr(request, "images", None)
        if (not self._picture_model or not images or len(images) > MAX_PICTURES
                or "groq" not in self._names() or not self._takes_images("groq")):
            return "skip"
        if self._cooldowns.is_cooling(PICTURES):
            logger.info("chain: groq pictures skipped: cooling down (%s)",
                        getattr(self._cooldowns.kind(PICTURES), "value", "?"))
            return "cooling"
        return "ok"

    def picture_backup(self) -> Backup:
        """Groq's picture model as `ModelRouter`'s one backup step. It reports to the picture entry only."""
        def report(failure: Failure | None) -> None:
            if failure is None:
                self._cooldowns.record_success(PICTURES)
            else:
                self._cooldowns.record_failure(PICTURES, failure)

        def open_stream(**call: Any) -> AsyncIterator[GeminiReply]:
            return self._open_stream(provider="groq", **call)

        return Backup("groq", ModelChoice("fast", self._picture_model, self._picture_thinking,
                                          PICTURE_STRONG_CAP_S), open_stream, report)

    async def picture_try(self, request: Any, system_prompt: Any, on_text: Callable[[str], None],
                          cap_s: float = PICTURE_CAP_S) -> tuple[RoutedAnswer | None, str | None]:
        """One Groq try (no retry): (its answer, None), or (None, why it failed) with the failure remembered
        under the picture entry. A refusal of the request itself (`gate.Refused`) is raised."""
        loop = asyncio.get_running_loop()
        choice = ModelChoice("fast", self._picture_model, self._picture_thinking, cap_s)
        s = Slot("groq", choice, choice)
        try:
            answer = await self._try(s, choice, request, system_prompt, on_text, loop.time() + cap_s)
        except _Failed as exc:
            logger.info("chain: groq pictures failed: %s", exc.detail)
            if not exc.by_overall:
                self._cooldowns.record_failure(PICTURES, exc.failure)
            return None, f"groq {_KIND_WORDS[exc.failure.kind]}"
        self._cooldowns.record_success(PICTURES)
        answer.provider = "groq"
        return answer, None

    def _plan(self, has_image: bool, prefer_strong: bool) -> list[tuple[Slot, ModelChoice]]:
        """The tries in order, after the skips that need no call (no key, cooling, image not allowed)."""
        listed = set(self._names())
        plan: list[tuple[Slot, ModelChoice]] = []
        for s in self._slots:
            if s.name not in listed:
                logger.info("chain: %s skipped: no key", s.name)
            elif self._cooldowns.is_cooling(s.name):
                logger.info("chain: %s skipped: cooling down (%s)", s.name,
                            getattr(self._cooldowns.kind(s.name), "value", "?"))
            elif has_image and not self._takes_images(s.name):
                logger.info("chain: %s skipped: no screenshots", s.name)
            else:
                plan.append((s, s.strong if prefer_strong else s.fast))
        return plan

    async def answer(self, request: Any, system_prompt: Any, on_text: Callable[[str], None],
                     on_status: Callable[[str], None], prefer_strong: bool = False,
                     strong_timeout_s: float | None = None, fast_tries: int | None = None) -> RoutedAnswer:
        loop = asyncio.get_running_loop()
        started = loop.time()
        overall_at = started + (self._overall_strong_s if prefer_strong else self._overall_s)
        plan = self._plan(bool(getattr(request, "images", None)), prefer_strong)
        if not plan:
            raise RouterError(_NONE_AVAILABLE)
        failures: list[tuple[Slot, FailureKind]] = []
        tries = 0
        for s, choice in plan:
            if loop.time() >= overall_at:
                break
            if tries > 0:
                on_status(f"trying {s.name}…")
            tries += 1
            try:
                answer = await self._try(s, choice, request, system_prompt, on_text, overall_at)
            except _Failed as exc:
                logger.info("chain: %s (%s) failed: %s", s.name, choice.role, exc.detail)
                if not exc.by_overall:
                    self._cooldowns.record_failure(s.name, exc.failure)
                failures.append((s, exc.failure.kind))
                continue
            self._cooldowns.record_success(s.name)
            answer.provider = s.name
            answer.tries = tries
            if failures:
                first, kind = failures[0]
                answer.first_failure_reason = f"{first.name}: {kind.value}"
            logger.info("chain: %s answered: first word after %.1fs, try %d", s.name,
                        answer.first_word_s or 0.0, tries)
            return answer
        raise RouterError(_all_failed(failures, tries))

    async def _try(self, s: Slot, choice: ModelChoice, request: Any, system_prompt: Any,
                   on_text: Callable[[str], None], overall_at: float) -> RoutedAnswer:
        """One provider, one model, one first-word timer. Never retried."""
        loop = asyncio.get_running_loop()
        began = loop.time()
        own_at = began + choice.first_word_timeout_s
        deadline = min(own_at, overall_at)
        stream = self._open_stream(request=request, system_prompt=system_prompt, model=choice.model,
                                   thinking_level=choice.thinking_level, provider=s.name)
        reply = GeminiReply()
        try:
            try:
                async with asyncio.timeout_at(deadline):
                    async for reply in stream:
                        if reply.text:
                            break
                    else:
                        if reply.was_blocked:  # a blocked answer is final: its message is shown
                            return RoutedAnswer(reply=reply, choice=choice)
                        raise _Failed(Failure(FailureKind.OTHER), "empty answer")
            except TimeoutError:
                raise _Failed(Failure(FailureKind.TIMEOUT), f"no first word within {deadline - began:.1f}s",
                              by_overall=overall_at < own_at) from None
            except _Failed:
                raise
            except errors.ProviderRefused as exc:
                # The door wouldn't hand this request to this provider: nothing was sent. Move on, no cooldown.
                raise _Failed(Failure(FailureKind.OTHER), f"refused by the door ({type(exc).__name__})",
                              by_overall=True) from None
            except gate.Refused:
                raise  # the request itself was refused: nothing may go anywhere
            except Exception as exc:  # noqa: BLE001 - sorted into a kind below
                failure = errors.classify(exc)
                if failure.kind is FailureKind.OTHER:
                    failure = shared_failure(exc)
                raise _Failed(failure, f"{type(exc).__name__} ({failure.kind.value})") from exc

            first_word_s = loop.time() - began
            on_text(reply.text)
            try:
                async for reply in stream:
                    on_text(reply.text)
            except Exception as exc:  # noqa: BLE001 - keep what we have
                logger.warning("chain: %s stream broke mid-answer: %s", s.name, type(exc).__name__)
                return RoutedAnswer(reply=reply, choice=choice, interrupted_error=type(exc).__name__,
                                    first_word_s=first_word_s, total_s=loop.time() - began)
            return RoutedAnswer(reply=reply, choice=choice, first_word_s=first_word_s,
                                total_s=loop.time() - began)
        finally:
            closer = getattr(stream, "aclose", None)
            if closer is not None:
                await closer()


_NONE_AVAILABLE = ("No model is available right now: no key is set, each one is resting after an error, "
                   "or none of them can take a screenshot.")

_KIND_WORDS = {
    FailureKind.BUSY: "busy", FailureKind.RATE: "at its limit", FailureKind.DAILY: "out of quota today",
    FailureKind.TOO_LARGE: "request too large", FailureKind.BAD_KEY: "key not accepted",
    FailureKind.BAD_REQUEST: "didn't accept the request", FailureKind.TIMEOUT: "too slow",
    FailureKind.OTHER: "failed",
}


def _all_failed(failures: list[tuple[Slot, FailureKind]], tries: int) -> str:
    if not failures:
        return "No model answered in time."
    parts = ", ".join(f"{s.name} {_KIND_WORDS[kind]}" for s, kind in failures)
    return f"No model answered ({parts})."
