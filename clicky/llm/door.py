"""The shared provider door (plan-privacy §4 step 5, S59): the only way out to a model or search provider.

Every model request (Gemini today; Groq or OpenRouter later) and every web search (Tavily) goes
through one `Door`. The door:
1. checks that every part of the request is one of the gate's types (`privacy/gate.py`): the prompt,
   image labels, search context, history and the system prompt as gate text, every image as a
   `ClearedImage`; anything else is refused and nothing is sent;
2. runs the last-line D7 pass over every text part (card numbers, IBANs, API-key shapes → "[hidden]");
3. seals the checked copy, and hands only that to the provider client, which refuses anything the
   door didn't seal;
4. turns each reply into `ModelText` (so it may come back in history) and each search result into
   `SearchText`.

Only this module calls provider clients (`GeminiClient`, `WebSearch`) or the model router; the
no-bypass scan checks that. The providers and the router are reached through getters, so the
objects behind the door can be swapped (tests use fakes; a timing wrapper can sit around a provider)
without anything getting around it. Nothing here logs prompt, screen or answer text.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

from ..privacy import gate
from .web_search import SearchOutcome, SearchResult

logger = logging.getLogger(__name__)

# Until every caller is on the gate types (plan B3 sub-steps 3.2–3.7) a request holding plain text is
# still let through after the D7 pass, with a log line. Removed in 3.8, when the door refuses them.
_LENIENT = True


def _lenient_text(value: object) -> object:
    if isinstance(value, str) and not isinstance(value, gate.GateText):
        return gate.strong_hide(value)
    return value


def _lenient_copy(request: Any) -> Any:
    from .gemini import ConversationTurn, LabeledImage

    return dataclasses.replace(
        request,
        user_prompt=_lenient_text(request.user_prompt),
        images=[LabeledImage(i.data, _lenient_text(i.label)) for i in request.images],
        history=[ConversationTurn(_lenient_text(t.user_text), _lenient_text(t.assistant_text)) for t in request.history],
        search_context=_lenient_text(request.search_context),
    )


def _wrap_system(system: object) -> object:
    if _LENIENT and isinstance(system, str) and not isinstance(system, gate.GateText):
        return gate.strong_hide(system)
    return system


class Door:
    """`provider()` gives the Gemini client (or None), `search_provider()` the Tavily client (or
    None), `router()` the model router (or None)."""

    def __init__(self, provider: Callable[[], Any], search_provider: Callable[[], Any] = lambda: None,
                 router: Callable[[], Any] = lambda: None) -> None:
        self._provider = provider
        self._search_provider = search_provider
        self._router = router
        self.refused = 0  # requests refused this session (for tests and the log)

    # ---------- check and seal

    def _seal(self, request: Any, system: object) -> tuple[Any, object, int]:
        """(the sealed copy, its system prompt, its serial). Raises gate.Refused."""
        if gate.is_sealed(request, system):  # already sealed by this door (the router's hand-back)
            return request, system, gate.serial_of(request) or 0
        try:
            checked, system_checked = gate.check_request(request, system)
        except gate.Refused as exc:
            if not _LENIENT:
                self.refused += 1
                logger.warning("door: request refused: %s", exc)
                raise
            logger.debug("door: plain part let through until 3.8: %s", exc)
            checked, system_checked = _lenient_copy(request), _wrap_system(system)
        serial = gate.seal(checked, system_checked)
        return checked, system_checked, serial

    def _need_provider(self) -> Any:
        provider = self._provider()
        if provider is None:
            raise RuntimeError("no model provider")
        return provider

    # ---------- the model router (Vision, Write answers)

    async def answer(self, request: Any, system_prompt: object, **kwargs: Any) -> Any:
        """The router's answer to a checked, sealed request (the router streams it back through
        `stream_response` below). Raises gate.Refused when the request isn't all gate types."""
        router = self._router()
        if router is None:
            raise RuntimeError("no model router")
        sealed, system, serial = self._seal(request, system_prompt)
        answer = await router.answer(request=sealed, system_prompt=system, **kwargs)
        reply = getattr(answer, "reply", None)
        if reply is not None and isinstance(getattr(reply, "text", None), str):
            reply.text = gate.model_reply(reply.text, serial)  # the reply to this sealed request
        return answer

    async def stream_response(self, request: Any, system_prompt: object, model: str,
                              thinking_level: str) -> AsyncIterator[Any]:
        """For the router (its client): streams the provider's reply; the text is ModelText."""
        sealed, system, serial = self._seal(request, system_prompt)
        stream = self._need_provider().stream_response(request=sealed, system_prompt=system, model=model,
                                                       thinking_level=thinking_level)
        try:
            async for reply in stream:
                reply.text = gate.model_reply(reply.text, serial)
                yield reply
        finally:
            closer = getattr(stream, "aclose", None)
            if closer is not None:
                await closer()

    # ---------- one short answer (search queries, summaries, checks)

    async def generate_text(self, request: Any, system_prompt: object, model: str, thinking_level: str,
                            max_output_tokens: int = 1024) -> gate.ModelText:
        sealed, system, serial = self._seal(request, system_prompt)
        text = await self._need_provider().generate_text(sealed, system, model, thinking_level=thinking_level,
                                                         max_output_tokens=max_output_tokens)
        return gate.model_reply(text or "", serial)

    # ---------- web search

    async def search(self, query: object) -> SearchOutcome:
        """A Tavily search for a gate-typed query; the results come back as SearchText."""
        provider = self._search_provider()
        if provider is None:
            raise RuntimeError("no search provider")
        try:
            checked = gate.check_query(query)
        except gate.Refused as exc:
            if not _LENIENT or not isinstance(query, str):
                self.refused += 1
                logger.warning("door: search refused: %s", exc)
                raise
            checked = gate.user_words(query)
        gate.seal(checked)
        outcome = await provider.search(checked)
        outcome.results = [SearchResult(gate.search_text(r.title), gate.search_text(r.url),
                                        gate.search_text(r.content)) for r in outcome.results]
        return outcome

    # ---------- no content

    async def warm_up(self, model: str) -> bool:
        """Opens the connection (a model-description call: no prompt, no image, no text)."""
        provider = self._provider()
        return bool(provider is not None and await provider.warm_up(model))

    async def aclose(self) -> None:
        provider = self._provider()
        if provider is not None:
            await provider.aclose()
