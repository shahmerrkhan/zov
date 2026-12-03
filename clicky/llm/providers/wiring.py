"""Builds the provider chain and picks the path for each request (plan-providers step 7).

- A request with a screenshot goes to today's Gemini router and nowhere else: Groq and OpenRouter are text
  only. With no Gemini key it gets an error and nothing is sent. The picture is never dropped.
- A text request goes through the chain (Groq, then OpenRouter, then Gemini with one try) when Groq or
  OpenRouter is set up, else to today's router.
- A provider with an empty key or an empty model id is left out. No per-app or per-site rules.

The router built here sits behind the door (`llm/door.py`): it gets requests the door has sealed, and the
chain calls providers only through the door's own functions. Keys are read from the settings, handed to the
client and never logged.
"""

from __future__ import annotations

import logging
from typing import Any

from ..model_router import RoutedAnswer, RouterError
from .base import GEMINI
from .chain import ChainRouter, Slot, slot
from .cooldown import Cooldowns
from .groq import GroqClient
from .openrouter import OpenRouterClient

logger = logging.getLogger(__name__)

NO_GEMINI_FOR_SCREENSHOT = ("only gemini can look at screenshots, and it isn't set up. "
                            "add GEMINI_API_KEY (and keep its model settings) in your .env file and restart zov.")
NOTHING_SET_UP = "no model is set up: add a key to your .env file and restart zov."


def _set(*values: str) -> bool:
    return all(value.strip() for value in values)


def _groq_ready(settings: Any) -> bool:
    return _set(settings.groq_api_key, settings.groq_fast_model, settings.groq_model)


def _openrouter_ready(settings: Any) -> bool:
    return _set(settings.openrouter_api_key, settings.openrouter_model)


def has_text_provider(settings: Any) -> bool:
    return _groq_ready(settings) or _openrouter_ready(settings)


def text_providers(settings: Any, usage: Any) -> list[tuple[str, Any]]:
    """The set-up providers ahead of Gemini, in chain order, as the door wants them. `usage` keeps
    OpenRouter's daily count."""
    providers: list[tuple[str, Any]] = []
    if _groq_ready(settings):
        providers.append(("groq", GroqClient(settings.groq_api_key)))
    if _openrouter_ready(settings):
        providers.append(("openrouter", OpenRouterClient(settings.openrouter_api_key, budget=usage)))
    logger.info("providers ahead of gemini: %s", ", ".join(name for name, _ in providers) or "none")
    return providers


def chain_slots(settings: Any) -> list[Slot]:
    """The models per provider, in chain order. The door's list decides which of them are tried."""
    openrouter_model = settings.openrouter_model.strip()
    return [
        slot("groq", settings.groq_fast_model.strip(), settings.groq_model.strip(),
             settings.groq_fast_thinking_level, settings.groq_thinking_level),
        slot("openrouter", openrouter_model, openrouter_model),
        slot(GEMINI, settings.gemini_fast_model, settings.gemini_model,
             settings.gemini_fast_thinking_level, settings.gemini_thinking_level),
    ]


class SwitchRouter:
    """Today's router or the chain, per request. `today` is the Gemini `ModelRouter`, or None without a
    Gemini key; `chain` is the `ChainRouter`, or None when no other provider is set up."""

    def __init__(self, today: Any, chain: Any) -> None:
        self.today = today
        self.chain = chain

    async def answer(self, request: Any, system_prompt: Any, **kwargs: Any) -> RoutedAnswer:
        if getattr(request, "images", None):
            if self.today is None:
                raise RouterError(NO_GEMINI_FOR_SCREENSHOT)
            return await self.today.answer(request=request, system_prompt=system_prompt, **kwargs)
        router = self.chain if self.chain is not None else self.today
        if router is None:
            raise RouterError(NOTHING_SET_UP)
        return await router.answer(request=request, system_prompt=system_prompt, **kwargs)


def build_router(settings: Any, door: Any, usage: Any, today: Any,
                 providers: list[tuple[str, Any]]) -> Any:
    """The router the door asks. `providers` is what `text_providers` gave (the same list the door has).
    With no other provider it is today's router itself, nothing around it."""
    if not providers:
        return today if today is not None else SwitchRouter(None, None)
    chain = ChainRouter(chain_slots(settings), door.stream_response, door.names, door.takes_images,
                        Cooldowns(usage))
    return SwitchRouter(today, chain)
