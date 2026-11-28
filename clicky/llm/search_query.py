"""Voice web search: turn a (possibly long, rambling) spoken question into a short query.

Search engines want a few keywords, not minutes of transcript. Before a
voice "web search", the fast model gets the transcript plus the screenshot
(so "this error" can become the actual error text) and writes one query.
Typed questions (search button) skip this and search with the text as typed.

If the step fails, the start of the transcript is used instead, so a
search still happens.
"""

from __future__ import annotations

import asyncio
import re
import logging

from ..privacy import gate
from .gemini import GeminiClient, GeminiRequest, LabeledImage

logger = logging.getLogger(__name__)

QUERY_TIMEOUT_S = 10.0
MAX_QUERY_CHARS = 400
_FALLBACK_WORDS = 30

SEARCH_QUERY_SYSTEM_PROMPT = """\
you turn a user's spoken question into one web search query.
the question is a speech-to-text transcript, so it may ramble or contain misheard words.
the screenshot(s) show what the user is looking at; use them only to work out what words like "this", "it" or "that error" refer to.
reply with the query only: at most 12 words, no quotes, no explanation, no punctuation at the end.
"""


_WORD = re.compile(r"\S+")
_QUOTES = "\"'`“”"


def fallback_query(transcript: str) -> str:
    """The first words of the transcript. Gate text keeps its type (cut, not rebuilt)."""
    if isinstance(transcript, gate.GateText):
        found = list(_WORD.finditer(transcript))[:_FALLBACK_WORDS]
        if not found:
            return gate.cut(transcript, 0, 0)
        start = found[0].start()
        return gate.trim(gate.cut(transcript, start, min(found[-1].end(), start + MAX_QUERY_CHARS)))
    return " ".join(transcript.split()[:_FALLBACK_WORDS])[:MAX_QUERY_CHARS]


def _tidy_span(raw: str) -> tuple[int, int]:
    """Where the query is in the model's reply: its first non-empty line, without quotes around it
    or a full stop / question mark at the end, at most MAX_QUERY_CHARS."""
    at = 0
    for line in raw.splitlines(keepends=True):
        if line.strip():
            break
        at += len(line)
    else:
        return 0, 0
    line = line.rstrip("\r\n")
    start, end = at, at + len(line)

    def strip(chars: str | None) -> None:
        nonlocal start, end
        while start < end and (raw[start].isspace() if chars is None else raw[start] in chars):
            start += 1
        while end > start and (raw[end - 1].isspace() if chars is None else raw[end - 1] in chars):
            end -= 1

    strip(None)
    strip(_QUOTES)
    strip(None)
    while end > start and raw[end - 1] in ".?!":
        end -= 1
    end = min(end, start + MAX_QUERY_CHARS)
    while end > start and raw[end - 1].isspace():
        end -= 1
    return start, end


def tidy_query(raw: str) -> str:
    start, end = _tidy_span(raw)
    return gate.cut(raw, start, end) if isinstance(raw, gate.GateText) else raw[start:end]


async def write_search_query(
    client: GeminiClient,
    model: str,
    transcript: str,
    images: list[LabeledImage],
    timeout_s: float = QUERY_TIMEOUT_S,
) -> tuple[str, bool]:
    """Returns (query, written_by_model). Never raises for model trouble."""
    if type(transcript) is not gate.UserWords:  # plan §15 R3: refused, never turned into the user's words
        raise gate.Refused("the spoken question is plain text, not the user's own words")
    request = GeminiRequest(user_prompt=gate.prompt(gate.fixed("spoken question:\n"), transcript), images=images)
    try:
        raw = await asyncio.wait_for(
            client.generate_text(request, gate.plain_system_prompt(SEARCH_QUERY_SYSTEM_PROMPT), model,
                                 thinking_level="low"),
            timeout=timeout_s,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - any failure falls back to the transcript
        logger.warning("search query step failed: %s", exc)
        return fallback_query(transcript), False
    query = tidy_query(raw)
    if not query:
        return fallback_query(transcript), False
    return query, True
