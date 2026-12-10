"""The shared provider door (plan-privacy §4 step 5, S59): the only way out to a model or search provider.

Every model request (Gemini; Groq and OpenRouter behind it in the provider chain) and every web
search (Tavily) goes through one `Door`. The door:
1. checks that every part of the request is one of the gate's types (`privacy/gate.py`): the prompt,
   image labels, search context, history and the system prompt as gate text, every image as a
   `ClearedImage`; anything else is refused and nothing is sent;
2. runs the last-line D7 pass over every text part (card numbers, IBANs, API-key shapes → "[hidden]");
3. seals the checked copy, and hands only that to the provider client, which refuses anything the
   door didn't seal. Every provider in the chain gets that same sealed copy (the same blacked-out
   screenshot, the same D7 pass); a client whose class doesn't declare CHECKS_SEAL is refused first, and
   an image goes only to a client that declares TAKES_IMAGES;
4. turns each reply into `ModelText` (so it may come back in history) and each search result into
   `SearchText`.

Only this module calls provider clients (`GeminiClient`, `WebSearch`) or the model router; the
no-bypass scan checks that. The providers and the router are reached through getters, so the
objects behind the door can be swapped (tests use fakes; a timing wrapper can sit around a provider)
without anything getting around it. Nothing here logs prompt, screen or answer text.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from ..privacy import gate
from .providers import base, errors
from .web_search import SearchOutcome, SearchResult

logger = logging.getLogger(__name__)

class Door:
    """`provider()` gives the Gemini client (or None), `search_provider()` the Tavily client (or
    None), `router()` the model router (or None). `providers()` gives the other model providers as an
    ordered list of (name, client) pairs (Groq, then OpenRouter); the chain is those in that order, then
    Gemini last under the name `base.GEMINI`. A call with no `provider` name goes to Gemini, as before."""

    def __init__(self, provider: Callable[[], Any], search_provider: Callable[[], Any] = lambda: None,
                 router: Callable[[], Any] = lambda: None,
                 providers: Callable[[], Sequence[tuple[str, Any]]] = lambda: ()) -> None:
        self._provider = provider
        self._search_provider = search_provider
        self._router = router
        self._providers = providers
        self.refused = 0  # requests refused this session (for tests and the log)

    # ---------- check and seal

    def _seal(self, request: Any, system: object) -> tuple[Any, object, int]:
        """(the sealed copy, its system prompt, its serial). Raises gate.Refused."""
        if gate.is_sealed(request, system):  # already sealed by this door (the router's hand-back)
            return request, system, gate.serial_of(request) or 0
        try:
            checked, system_checked = gate.check_request(request, system)
        except gate.Refused as exc:
            self.refused += 1
            logger.warning("door: request refused: %s", exc)
            raise
        serial = gate.seal(checked, system_checked)
        return checked, system_checked, serial

    def _declared(self, provider: Any, what: str) -> Any:
        """The provider, if its class declares that it checks the door's seal (plan §15 R2, F6): any
        other is refused before it is called (fail closed). Groq / OpenRouter clients must declare it."""
        if not base.declares_seal(provider):
            self.refused += 1
            logger.warning("door: %s refused: its class doesn't declare CHECKS_SEAL", what)
            raise errors.UndeclaredProvider(f"the {what} doesn't declare that it checks the door's seal")
        return provider

    def _extras(self) -> dict[str, Any]:
        """The named providers ahead of Gemini, in order. A repeated or reserved name is refused."""
        named: dict[str, Any] = {}
        for name, client in self._providers():
            if name == base.GEMINI or name in named:
                self.refused += 1
                logger.warning("door: provider name %r is reserved or repeated", name)
                raise errors.UnknownProvider(f"provider name {name!r} is reserved or repeated")
            if client is not None:
                named[name] = client
        return named

    def names(self) -> list[str]:
        """The providers behind the door in the order they are tried: the named ones, then Gemini."""
        names = list(self._extras())
        if self._provider() is not None:
            names.append(base.GEMINI)
        return names

    def takes_images(self, name: str) -> bool:
        """Whether a screenshot may go to this provider: the Gemini slot always (as before), another one
        only when its class declares TAKES_IMAGES. The router asks this to skip a provider for a request
        that holds an image; the door refuses the request itself if asked anyway."""
        if name == base.GEMINI:
            return self._provider() is not None
        client = self._extras().get(name)
        return client is not None and base.declares_images(client)

    def _need_provider(self, name: str | None = None) -> Any:
        extras = self._extras()  # a repeated or reserved name is refused on every call, not only on a lookup
        if name is None or name == base.GEMINI:
            provider = self._provider()
            if provider is None:
                raise RuntimeError("no model provider")
            return self._declared(provider, "model provider")
        client = extras.get(name)
        if client is None:
            self.refused += 1
            logger.warning("door: provider %r refused: not behind the door", name)
            raise errors.UnknownProvider(f"no provider named {name!r} is behind the door")
        return self._declared(client, f"model provider {name!r}")

    def _for_request(self, name: str | None, sealed: Any) -> Any:
        """The declared provider for this sealed request; an image only goes where it is declared to."""
        provider = self._need_provider(name)
        if getattr(sealed, "images", None) and name not in (None, base.GEMINI) and not base.declares_images(provider):
            self.refused += 1
            logger.warning("door: provider %r refused: the request holds an image and it isn't image-capable", name)
            raise errors.ImagesNotAllowed(f"provider {name!r} isn't declared image-capable")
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
                              thinking_level: str, provider: str | None = None) -> AsyncIterator[Any]:
        """For the router (its client): streams the named provider's reply (Gemini when no name is
        given); the text is ModelText."""
        sealed, system, serial = self._seal(request, system_prompt)
        stream = self._for_request(provider, sealed).stream_response(request=sealed, system_prompt=system,
                                                                      model=model, thinking_level=thinking_level)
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
                            max_output_tokens: int = 1024, provider: str | None = None) -> gate.ModelText:
        sealed, system, serial = self._seal(request, system_prompt)
        text = await self._for_request(provider, sealed).generate_text(sealed, system, model,
                                                                        thinking_level=thinking_level,
                                                                        max_output_tokens=max_output_tokens)
        return gate.model_reply(text or "", serial)

    # ---------- web search

    async def search(self, query: object) -> SearchOutcome:
        """A Tavily search for a gate-typed query; the results come back as SearchText."""
        provider = self._search_provider()
        if provider is None:
            raise RuntimeError("no search provider")
        self._declared(provider, "search provider")
        try:
            checked = gate.check_query(query)
        except gate.Refused as exc:
            self.refused += 1
            logger.warning("door: search refused: %s", exc)
            raise
        gate.seal(checked)
        outcome = await provider.search(checked)
        outcome.results = [SearchResult(gate.search_text(r.title), gate.search_text(r.url),
                                        gate.search_text(r.content)) for r in outcome.results]
        return outcome

    # ---------- no content

    async def warm_up(self, model: str) -> bool:
        """Opens the connection (a model-description call: no prompt, no image, no text)."""
        provider = self._provider()
        return bool(provider is not None and await self._declared(provider, "model provider").warm_up(model))

    async def aclose(self) -> None:
        clients = [client for _, client in self._providers() if client is not None]
        provider = self._provider()
        if provider is not None:
            clients.append(provider)
        for client in clients:
            try:
                await client.aclose()
            except Exception as exc:  # noqa: BLE001 - one provider failing to close mustn't leave the rest open
                logger.warning("door: closing a provider failed: %s", type(exc).__name__)
