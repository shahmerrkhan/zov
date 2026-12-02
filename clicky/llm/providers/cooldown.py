"""Per-provider cooldowns (plan-providers step 3): a provider that just failed is skipped for a while
instead of being tried again. The chain router (step 4) asks `is_cooling(name)` before each try and tells
this module what happened after it. No retry loops live here: it only remembers.

Lengths, by failure kind:
- busy, rate: what the provider asked for (retry-after), else 60 s; never more than 10 minutes.
- timeout, other: 60 s.
- daily: until the next quota reset.
- bad_key, bad_request: until Clicky restarts (a key or a request shape doesn't fix itself; the user may
  edit .env). Kept in memory only, so a restart clears them.
- too_large: none. That one request was too big, the next may be small; the router just doesn't retry it.
A success clears the provider's cooldown. Gemini gets the same rules as the others.

The timed ones are saved through the usage store (`usage.json`) so a daily limit survives a restart.
Only the provider name, the kind and a time are kept or logged: never a key, a prompt or an answer.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from ... import usage_store
from .errors import Failure, FailureKind

logger = logging.getLogger(__name__)

DEFAULT_COOLDOWN_S = 60.0
MAX_COOLDOWN_S = 600.0  # a server's retry-after is never believed past 10 minutes
_UNTIL_RESTART = float("inf")


# A daily limit ends at the provider's own reset: midnight Pacific unless listed here (OpenRouter: midnight UTC).
_DAILY_RESET = {"openrouter": usage_store.next_utc_reset}


def _seconds_for(failure: Failure, now: float, name: str = "") -> float | None:
    """How long to skip the provider: seconds, inf (until restart), or None for no cooldown."""
    kind = failure.kind
    if kind in (FailureKind.BAD_KEY, FailureKind.BAD_REQUEST):
        return _UNTIL_RESTART
    if kind is FailureKind.TOO_LARGE:
        return None
    if kind is FailureKind.DAILY:
        reset = _DAILY_RESET.get(name, usage_store.next_reset)
        return max(0.0, reset().timestamp() - now)
    if kind in (FailureKind.BUSY, FailureKind.RATE) and failure.retry_after is not None:
        return min(max(failure.retry_after, 0.0), MAX_COOLDOWN_S)
    return DEFAULT_COOLDOWN_S


class Cooldowns:
    """`store` is the usage tracker (or anything with `provider_cooldowns()` and
    `set_provider_cooldowns(dict)`); None keeps everything in memory. `clock` gives epoch seconds."""

    def __init__(self, store: Any = None, clock: Callable[[], float] = time.time) -> None:
        self._store = store
        self._clock = clock
        self._entries: dict[str, tuple[FailureKind, float]] = {}  # name -> (kind, until epoch; inf = restart)
        if store is not None:
            for name, entry in store.provider_cooldowns().items():
                try:
                    self._entries[str(name)] = (FailureKind(entry["kind"]), float(entry["until"]))
                except (KeyError, ValueError, TypeError):
                    continue
        self._prune()

    def _prune(self) -> None:
        now = self._clock()
        gone = [n for n, (_, until) in self._entries.items() if until <= now]
        for name in gone:
            del self._entries[name]
        if gone:
            self._save()

    def _save(self) -> None:
        if self._store is not None:
            self._store.set_provider_cooldowns({
                n: {"kind": kind.value, "until": until}
                for n, (kind, until) in self._entries.items() if until != _UNTIL_RESTART
            })

    def record_failure(self, name: str, failure: Failure) -> float | None:
        """Remember that `name` failed. Returns the seconds it will be skipped (inf = until restart), or None
        when this kind sets no cooldown. A longer cooldown already running is kept, never shortened."""
        now = self._clock()
        seconds = _seconds_for(failure, now, name)
        if seconds is None:
            logger.info("provider %s failed (%s): no cooldown", name, failure.kind.value)
            return None
        until = now + seconds if seconds != _UNTIL_RESTART else _UNTIL_RESTART
        current = self._entries.get(name)
        if current is not None and current[1] > now and current[1] >= until:
            return max(current[1] - now, 0.0) if current[1] != _UNTIL_RESTART else _UNTIL_RESTART
        self._entries[name] = (failure.kind, until)
        self._save()
        logger.info("provider %s failed (%s): skipped for %s", name, failure.kind.value,
                    "the rest of this run" if until == _UNTIL_RESTART else f"{seconds:.0f}s")
        return seconds

    def record_success(self, name: str) -> None:
        if self._entries.pop(name, None) is not None:
            self._save()

    def is_cooling(self, name: str) -> bool:
        entry = self._entries.get(name)
        if entry is None:
            return False
        if entry[1] <= self._clock():
            self._prune()
            return False
        return True

    def remaining(self, name: str) -> float:
        """Seconds left (inf = until restart); 0 when not cooling."""
        return max(self._entries[name][1] - self._clock(), 0.0) if self.is_cooling(name) else 0.0

    def kind(self, name: str) -> FailureKind | None:
        return self._entries[name][0] if self.is_cooling(name) else None
