"""Fast-model-first answering, with the strong model as backup or on request.

Default order (no strong button): fast, strong, fast, strong, ... for `rounds` rounds,
with a short pause between rounds, then an error.
With the strong button (or "power mode"): strong (long timer), then fast, then an error. No alternating.
Write drafts without the strong button (`fast_tries`): the fast model that many times, then the
strong model once (its takeover timer), then an error. No pauses between them. For these the
fast model thinks at DRAFT_THINKING_LEVEL: turning notes into a message needs no long thinking,
and the thinking was most of the wait before a draft's first word.

Each try is one model under one first-word timer that also covers a single
retry after a "busy" error. A try fails when the model is too slow (no first
word in time), busy, at a per-minute or daily limit, or sends back an empty
answer; the next try in the order then takes over. A daily limit also skips
that model for the rest of the question and is remembered (until midnight
Pacific) so later questions go straight to the other model. A blocked answer
is shown as-is. Bad key, unknown model, and bad request stop right away.

`strong_cap_s` bounds every strong try's first-word timer (the shorter of its setting and the cap);
retries, backup, rounds and the fast model's timer don't change. Clicky passes 15 s.

`answer(backup=...)` adds one try of another provider's model (`Backup`), only when strong is asked first:
strong, backup, fast. It is tried even when strong is at its daily limit, and after a bad key, unknown model
or bad request on strong; if nothing after strong answers, that message is the one shown. The backup gets no
busy retry and is left out of the all-failed message and its try count. It reports success or the failure
kind once. A try the door refused (`ProviderRefused`) sent nothing: strong's goes straight to fast, with no
report. Any other `gate.Refused` is raised as it is, and so is every refusal when there is no backup.

Once the first word arrives the answer streams to the end with no time limit.
Everything runs inside the caller's asyncio task, so cancelling that task
(bubble closed, app quitting) cancels any timer, pause, retry, or request.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import Enum, auto
from typing import Callable, Protocol

from ..privacy import gate
from .gemini import (
    GeminiClient,
    GeminiErrorKind,
    GeminiReply,
    GeminiRequest,
    classify_error,
    shared_failure,
    short_error_message,
)
from .providers import errors

logger = logging.getLogger(__name__)

DRAFT_THINKING_LEVEL = "low"  # the fast model's thinking for Write drafts (`fast_tries`)


class FailureKind(Enum):
    TOO_SLOW = auto()
    BUSY = auto()
    RATE_LIMITED = auto()
    DAILY_QUOTA = auto()
    EMPTY = auto()
    REFUSED = auto()  # the door wouldn't hand the request over: nothing was sent (only with a backup)
    # These stop right away; switching models can't fix them.
    BAD_KEY = auto()
    MODEL_NOT_FOUND = auto()
    OTHER = auto()


_FATAL_KINDS = (FailureKind.BAD_KEY, FailureKind.MODEL_NOT_FOUND, FailureKind.OTHER)

_FROM_GEMINI = {
    GeminiErrorKind.BUSY: FailureKind.BUSY,
    GeminiErrorKind.RATE_LIMITED: FailureKind.RATE_LIMITED,
    GeminiErrorKind.DAILY_QUOTA: FailureKind.DAILY_QUOTA,
    GeminiErrorKind.BAD_KEY: FailureKind.BAD_KEY,
    GeminiErrorKind.MODEL_NOT_FOUND: FailureKind.MODEL_NOT_FOUND,
    GeminiErrorKind.OTHER: FailureKind.OTHER,
}


@dataclass(frozen=True)
class ModelChoice:
    role: str  # "fast" or "strong", used in user-facing messages
    model: str
    thinking_level: str
    first_word_timeout_s: float


class DailyLimitMemory(Protocol):
    def is_daily_limited(self, model: str) -> bool: ...
    def mark_daily_limited(self, model: str) -> None: ...


@dataclass(frozen=True)
class Backup:
    """One try of another provider's model, between strong and fast."""

    provider: str
    choice: ModelChoice
    # Called like the client's stream_response (request, system_prompt, model, thinking_level, by name).
    open_stream: Callable[..., AsyncIterator[GeminiReply]]
    report: Callable[[errors.Failure | None], None]  # None: it answered


@dataclass
class RoutedAnswer:
    reply: GeminiReply
    choice: ModelChoice
    tries: int = 1
    first_word_s: float | None = None  # from the request to the first word (None: no text came)
    total_s: float | None = None  # from the request to the end of the answer
    # Why the first choice didn't answer (None when it did).
    first_failure_reason: str | None = None
    # Set when the connection broke after the answer had started streaming.
    interrupted_error: str | None = None
    # The provider that answered, set by the chain or for a backup ("": Gemini, worded by role).
    provider: str = ""


class RouterError(Exception):
    """No model produced an answer. `str(exc)` is the user-facing message."""

    def __init__(self, message: str, kind: FailureKind | None = None) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class _AttemptFailure:
    kind: FailureKind
    detail: str
    shared: errors.Failure | None = None  # a backup's failure, as it is reported


class _AttemptFailed(Exception):
    def __init__(self, failure: _AttemptFailure) -> None:
        super().__init__(failure.detail)
        self.failure = failure


class ModelRouter:
    def __init__(
        self,
        client: GeminiClient,
        fast: ModelChoice,
        strong: ModelChoice,
        strong_on_request_timeout_s: float,
        limits: DailyLimitMemory,
        rounds: int = 3,
        round_pause_s: float = 3.0,
        retry_wait_s: float = 2.0,
        strong_cap_s: float | None = None,
    ) -> None:
        self._client = client
        self._fast = fast
        self._strong = strong
        self._strong_on_request = dataclasses.replace(
            strong, first_word_timeout_s=strong_on_request_timeout_s
        )
        self._limits = limits
        self._rounds = max(1, rounds)
        self._round_pause_s = round_pause_s
        self._retry_wait_s = retry_wait_s
        self._strong_cap_s = strong_cap_s

    def _capped(self, choice: ModelChoice) -> ModelChoice:
        if self._strong_cap_s is None or choice.role != self._strong.role:
            return choice
        return dataclasses.replace(
            choice, first_word_timeout_s=min(choice.first_word_timeout_s, self._strong_cap_s)
        )

    def _plan(
        self, prefer_strong: bool, strong_timeout_s: float | None = None, fast_tries: int | None = None
    ) -> list[tuple[int, ModelChoice]]:
        """(round number, model) pairs in the order they're tried, strong timers capped."""
        order = self._order(prefer_strong, strong_timeout_s, fast_tries)
        return [(round_number, self._capped(choice)) for round_number, choice in order]

    def _order(
        self, prefer_strong: bool, strong_timeout_s: float | None, fast_tries: int | None
    ) -> list[tuple[int, ModelChoice]]:
        if prefer_strong:
            strong = self._strong_on_request
            if strong_timeout_s is not None:
                strong = dataclasses.replace(self._strong, first_word_timeout_s=strong_timeout_s)
            return [(0, strong), (0, self._fast)]
        if fast_tries is not None:
            fast = dataclasses.replace(self._fast, thinking_level=DRAFT_THINKING_LEVEL)
            return [(0, fast)] * max(1, fast_tries) + [(0, self._strong)]
        plan: list[tuple[int, ModelChoice]] = []
        for round_number in range(self._rounds):
            plan += [(round_number, self._fast), (round_number, self._strong)]
        return plan

    async def answer(
        self,
        request: GeminiRequest,
        system_prompt: str,
        on_text: Callable[[str], None],
        on_status: Callable[[str], None],
        prefer_strong: bool = False,
        strong_timeout_s: float | None = None,
        fast_tries: int | None = None,
        backup: Backup | None = None,
    ) -> RoutedAnswer:
        """Stream an answer into `on_text` (cumulative text) and return it.

        `on_status` gets short progress notes ("trying <model>…") while no
        answer has started yet. `strong_timeout_s` replaces the strong
        model's first-word timer when it goes first (writing 30 s, the strong button 90 s, both under
        `strong_cap_s`).
        `fast_tries` (only without `prefer_strong`): the fast model that many times, then the
        strong model once, instead of the alternating rounds (Write drafts use 2).
        `backup`: one more try after strong, only with `prefer_strong`.
        """
        if not prefer_strong:
            backup = None
        if backup is None and self._limits.is_daily_limited(self._fast.model) and self._limits.is_daily_limited(
            self._strong.model
        ):
            raise RouterError(_SAME_FAILURE_MESSAGES[FailureKind.DAILY_QUOTA], FailureKind.DAILY_QUOTA)

        failures: list[tuple[ModelChoice, _AttemptFailure]] = []
        tries = 0
        last_round: int | None = None
        fatal: RouterError | None = None  # strong's, held while the backup and fast are tried
        backup_tried = False

        def done(answer: RoutedAnswer, count: int) -> RoutedAnswer:
            answer.tries = count
            logger.info(
                "%s (%s, thinking %s) answered: first word after %s, done after %s, %d characters, %d image(s), "
                "%d earlier turn(s), try %d", answer.choice.model, answer.provider or answer.choice.role,
                answer.choice.thinking_level, _seconds(answer.first_word_s), _seconds(answer.total_s),
                len(answer.reply.text), len(request.images), len(request.history), count,
            )
            if failures:
                first_choice, first_failure = failures[0]
                answer.first_failure_reason = _failure_reason(first_choice, first_failure)
            return answer

        for round_number, choice in self._plan(prefer_strong, strong_timeout_s, fast_tries):
            # With a backup, strong is first in the plan: it goes next, once strong is behind us.
            if backup is not None and choice.role != self._strong.role and not backup_tried:
                backup_tried = True
                strong_refused = bool(failures) and failures[0][1].kind == FailureKind.REFUSED
                if not strong_refused:
                    answer = await self._run_backup(backup, request, system_prompt, on_text, on_status)
                    if answer is not None:
                        return done(answer, tries + 1)
            if self._limits.is_daily_limited(choice.model):
                if not any(failed.role == choice.role for failed, _ in failures):
                    failures.append(
                        (choice, _AttemptFailure(FailureKind.DAILY_QUOTA, "daily limit (remembered)"))
                    )
                continue

            if tries == 0 and prefer_strong and choice.role == self._strong.role:
                slow = "" if self._strong_cap_s is not None else " — this can take a minute"
                on_status(f"asking {choice.model}{slow}…")
            elif tries > 0 or backup_tried or choice.role != self._fast.role:
                on_status(f"trying {choice.model}…")
            if last_round is not None and round_number != last_round:
                await asyncio.sleep(self._round_pause_s)
            last_round = round_number
            tries += 1

            try:
                answer = await self._run_model(choice, request, system_prompt, on_text)
            except errors.ProviderRefused as exc:  # before gate.Refused: it is a subclass
                if backup is None:
                    raise
                logger.info("%s (%s) refused by the door (%s)", choice.model, choice.role, type(exc).__name__)
                failures.append((choice, _AttemptFailure(FailureKind.REFUSED, "refused by the door")))
                continue
            except _AttemptFailed as exc:
                failure = exc.failure
                if failure.kind in _FATAL_KINDS:
                    error = RouterError(_fatal_message(failure, choice.model), failure.kind)
                    if backup is not None and choice.role == self._strong.role:
                        fatal = error
                    elif fatal is None:
                        raise error from None
                if failure.kind == FailureKind.DAILY_QUOTA:
                    self._limits.mark_daily_limited(choice.model)
                logger.info("%s (%s) failed: %s", choice.model, choice.role, failure.detail)
                failures.append((choice, failure))
                continue

            return done(answer, tries)

        if fatal is not None:
            raise fatal
        # Both at their daily limit and only the backup was tried: the same kind as without one.
        kind = FailureKind.DAILY_QUOTA if tries == 0 else None
        raise RouterError(_all_failed_message(failures, tries), kind)

    async def _run_backup(
        self,
        backup: Backup,
        request: GeminiRequest,
        system_prompt: str,
        on_text: Callable[[str], None],
        on_status: Callable[[str], None],
    ) -> RoutedAnswer | None:
        """The backup's one try: its answer, or None to go on. No retry, no daily-limit mark."""
        on_status(f"trying {backup.provider}…")
        deadline = asyncio.get_running_loop().time() + backup.choice.first_word_timeout_s
        try:
            answer = await self._attempt(backup.choice, request, system_prompt, on_text, deadline, backup)
        except errors.ProviderRefused as exc:
            logger.info("backup %s refused by the door (%s)", backup.provider, type(exc).__name__)
            return None
        except _AttemptFailed as exc:
            logger.info("backup %s failed: %s", backup.provider, exc.failure.detail)
            backup.report(exc.failure.shared)
            return None
        backup.report(None)
        answer.provider = backup.provider
        return answer

    async def _run_model(
        self,
        choice: ModelChoice,
        request: GeminiRequest,
        system_prompt: str,
        on_text: Callable[[str], None],
    ) -> RoutedAnswer:
        """One model's attempt plus at most one busy retry, all under one first-word timer."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + choice.first_word_timeout_s
        retried = False
        while True:
            try:
                return await self._attempt(choice, request, system_prompt, on_text, deadline)
            except _AttemptFailed as exc:
                failure = exc.failure
                room_left = deadline - loop.time()
                can_retry = (
                    failure.kind == FailureKind.BUSY and not retried and room_left > self._retry_wait_s
                )
                if not can_retry:
                    raise
                logger.info(
                    "%s busy, retrying in %.0fs: %s", choice.model, self._retry_wait_s, failure.detail
                )
                retried = True
                await asyncio.sleep(self._retry_wait_s)

    async def _attempt(
        self,
        choice: ModelChoice,
        request: GeminiRequest,
        system_prompt: str,
        on_text: Callable[[str], None],
        deadline: float,
        backup: Backup | None = None,
    ) -> RoutedAnswer:
        call = {"request": request, "system_prompt": system_prompt, "model": choice.model,
                "thinking_level": choice.thinking_level}
        if backup is None:
            stream = self._client.stream_response(**call)
        else:
            stream = backup.open_stream(**call)
        reply = GeminiReply()
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            # Phase 1: wait for the first word, bounded by the timer.
            try:
                async with asyncio.timeout_at(deadline):
                    async for reply in stream:
                        if reply.text:
                            break
                    else:
                        # Stream ended with no text at all. A blocked answer is
                        # final (its message is shown); an empty one is a failure.
                        if reply.was_blocked:
                            return RoutedAnswer(reply=reply, choice=choice)
                        shared = errors.Failure(errors.FailureKind.OTHER) if backup else None
                        raise _AttemptFailed(_AttemptFailure(FailureKind.EMPTY, "empty answer", shared))
            except TimeoutError:
                shared = errors.Failure(errors.FailureKind.TIMEOUT) if backup else None
                raise _AttemptFailed(
                    _AttemptFailure(
                        FailureKind.TOO_SLOW, f"no first word within {choice.first_word_timeout_s:g}s", shared
                    )
                ) from None
            except _AttemptFailed:
                raise
            except gate.Refused:
                raise  # the door's refusal is not a model failure
            except Exception as exc:  # noqa: BLE001 - classified below
                if backup is not None:
                    # Not Gemini's error: sorted as the chain sorts it, and its text stays out of the log.
                    shared = errors.classify(exc)
                    if shared.kind is errors.FailureKind.OTHER:
                        shared = shared_failure(exc)
                    detail = f"{type(exc).__name__} ({shared.kind.value})"
                    raise _AttemptFailed(_AttemptFailure(FailureKind.OTHER, detail, shared)) from exc
                kind = _FROM_GEMINI[classify_error(exc)]
                raise _AttemptFailed(_AttemptFailure(kind, short_error_message(exc))) from exc

            # Phase 2: the answer has started — stream it to the end, never cut off.
            first_word_s = loop.time() - started
            on_text(reply.text)
            try:
                async for reply in stream:
                    on_text(reply.text)
            except Exception as exc:  # noqa: BLE001 - keep what we have
                broke = type(exc).__name__ if backup else short_error_message(exc)
                logger.warning("%s stream broke mid-answer: %s", choice.model, broke)
                return RoutedAnswer(reply=reply, choice=choice, interrupted_error=broke,
                                    first_word_s=first_word_s, total_s=loop.time() - started)
            return RoutedAnswer(reply=reply, choice=choice, first_word_s=first_word_s, total_s=loop.time() - started)
        finally:
            await stream.aclose()


def _seconds(value: float | None) -> str:
    return "?" if value is None else f"{value:.1f} s"


def _failure_reason(choice: ModelChoice, failure: _AttemptFailure) -> str:
    """Footer wording, e.g. "the fast model was busy"."""
    model = f"the {choice.role} model"
    if failure.kind == FailureKind.TOO_SLOW:
        return f"{model} didn't start answering within {choice.first_word_timeout_s:g} s"
    if failure.kind == FailureKind.DAILY_QUOTA:
        return f"{model}'s daily limit is used up"
    if failure.kind == FailureKind.RATE_LIMITED:
        return f"{model}'s per-minute limit is used up"
    if failure.kind == FailureKind.EMPTY:
        return f"{model} sent back an empty answer"
    if failure.kind == FailureKind.REFUSED:
        return f"zov's door refused {model}'s request"
    if failure.kind in _FATAL_KINDS:
        return f"{model} couldn't take this request"
    return f"{model} was busy"


def _fatal_message(failure: _AttemptFailure, model: str) -> str:
    if failure.kind == FailureKind.BAD_KEY:
        return "gemini rejected the api key. check GEMINI_API_KEY in your .env file."
    if failure.kind == FailureKind.MODEL_NOT_FOUND:
        return (
            f"gemini model '{model}' isn't available to your key. "
            "check GEMINI_MODEL and GEMINI_FAST_MODEL in your .env file."
        )
    return f"gemini couldn't handle this request ({failure.detail})."


# When both models failed the same way, one sentence instead of two.
_SAME_FAILURE_MESSAGES = {
    FailureKind.TOO_SLOW: "neither gemini model started answering in time. try again in a bit.",
    FailureKind.BUSY: "both gemini models were busy. try again in a bit.",
    FailureKind.RATE_LIMITED: (
        "both gemini models have hit their per-minute limits. they clear within a minute."
    ),
    FailureKind.DAILY_QUOTA: (
        "both gemini models have used up their daily limits. they reset at midnight pacific."
    ),
    FailureKind.EMPTY: "both gemini models sent back empty answers. try again in a bit.",
    FailureKind.REFUSED: "zov's door refused the request for both gemini models.",
}


def _describe_failure(kind: FailureKind) -> str:
    if kind == FailureKind.TOO_SLOW:
        return "didn't start answering in time"
    if kind == FailureKind.DAILY_QUOTA:
        return "has used up its daily limit (resets at midnight pacific)"
    if kind == FailureKind.RATE_LIMITED:
        return "has hit its per-minute limit"
    if kind == FailureKind.EMPTY:
        return "sent back an empty answer"
    if kind == FailureKind.REFUSED:
        return "was refused by zov's door"
    return "was busy"


def _all_failed_message(failures: list[tuple[ModelChoice, _AttemptFailure]], tries: int) -> str:
    # Describe each model by how its most recent try failed.
    last_by_role: dict[str, FailureKind] = {}
    for choice, failure in failures:
        last_by_role[choice.role] = failure.kind
    kinds = set(last_by_role.values())
    if len(last_by_role) == 2 and len(kinds) == 1:
        return _SAME_FAILURE_MESSAGES[kinds.pop()]

    parts = [f"the {role} model {_describe_failure(kind)}" for role, kind in last_by_role.items()]
    tries_text = f"after {tries} {'try' if tries == 1 else 'tries'}"
    message = f"gemini couldn't answer {tries_text}: {', and '.join(parts)}."
    if FailureKind.RATE_LIMITED in kinds:
        message += " the per-minute limit clears within a minute."
    elif not kinds <= {FailureKind.DAILY_QUOTA, FailureKind.REFUSED}:
        message += " try again in a bit."
    return message
