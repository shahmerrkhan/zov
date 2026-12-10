"""The declaration shape of a provider client (plan-providers step 2).

A client behind the door is a class that sets two class attributes, read from the class (never from an
instance) and only when they are exactly `True`, so a missing or odd value means "no" (fail closed):

- `CHECKS_SEAL = True`: it refuses any request the door didn't seal.
- `TAKES_IMAGES = True`: screenshots may be sent to it. Groq and OpenRouter clients leave this False until
  the live image test (plan step 8) passes; Gemini sets it True.

Its methods are the ones the door calls: `stream_response`, `generate_text`, `warm_up`, `aclose`.
"""

from __future__ import annotations

from typing import Any, ClassVar, Protocol

GEMINI = "gemini"  # the name of the Gemini slot (the door's own `provider` getter); always the last in the chain


class ProviderClient(Protocol):
    CHECKS_SEAL: ClassVar[bool]
    TAKES_IMAGES: ClassVar[bool]

    def stream_response(self, request: Any, system_prompt: Any, model: str, thinking_level: str) -> Any: ...

    async def generate_text(self, request: Any, system_prompt: Any, model: str, thinking_level: str,
                            max_output_tokens: int = 1024) -> str: ...

    async def warm_up(self, model: str) -> bool: ...

    async def aclose(self) -> None: ...


def declares_seal(provider: Any) -> bool:
    return getattr(type(provider), "CHECKS_SEAL", False) is True


def declares_images(provider: Any) -> bool:
    return getattr(type(provider), "TAKES_IMAGES", False) is True
