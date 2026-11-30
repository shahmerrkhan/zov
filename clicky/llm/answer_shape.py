"""Answer shapes for Vision: the pieces that make Zov answer like a general agent.

All word lists, thresholds and lines live in `config.py` (ANSWER SHAPES section); nothing here is a
list of words. This module holds no state and takes no screen text: log lines carry only scores,
shapes and yes / no, never the user's words.

  - tags: the model starts a reply with [SHAPE:...] and may end its text with [OFFER:query]. Both are
    hidden from the bubble, memory and speech (`split_tags`, `hide_tags`).
  - override: the user's own words ("short", "step by step") beat the model's pick (`user_override`).
  - route: hard-looking questions go straight to the strong model. A word score decides clear cases;
    only an unsure score asks the fast model once (`pick_route`).
  - offer: Zov may offer one next step. Only a short, clear "yes" right after it counts (`is_yes`).
  - speech: long shapes are never read out; one short line is spoken instead (`spoken_line`).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
from dataclasses import dataclass

from ..config import settings
from ..privacy import gate
from .gemini import GeminiRequest
from .prompts import (
    ANSWER_SHAPE_PROMPT,
    HARD_CHECK_SYSTEM_PROMPT,
    OVERRIDE_FULL_LINE,
    OVERRIDE_SHORT_LINE,
)
from .search_query import tidy_query

logger = logging.getLogger(__name__)

SHAPES = ("fact", "solution", "fix", "draft", "other")

# --- word lists from config ---------------------------------------------------------------------


def _csv(value: str) -> tuple[str, ...]:
    return tuple(w.strip().lower() for w in value.split(",") if w.strip())


@functools.lru_cache(maxsize=256)
def _phrase_re(phrase: str) -> re.Pattern[str]:
    body = r"\s+".join(re.escape(part) for part in phrase.split())
    return re.compile(r"(?<![\w'])" + body + r"(?![\w'])")


def _count_phrases(text: str, phrases: tuple[str, ...]) -> int:
    return sum(1 for p in phrases if _phrase_re(p).findall(text))


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


# --- 1. tags ------------------------------------------------------------------------------------

_SHAPE_TAG = re.compile(r"[ \t]*\[SHAPE:\s*([A-Za-z_ ]*?)\s*\]\s*", re.IGNORECASE)
_OFFER_TAG = re.compile(r"[ \t]*\[OFFER:\s*([^\]]*?)\s*\]", re.IGNORECASE)
_TRAILING_PARTIAL = re.compile(r"\[[A-Za-z]{0,5}$")
_LEADING_PARTIAL = re.compile(r"^\s*\[[A-Za-z_:]{0,20}$")


@dataclass(frozen=True)
class AnswerTags:
    shape: str | None = None  # one of SHAPES, or None (no or unknown tag)
    offer_query: str | None = None  # the model's search query for its offer (same type as the reply)


def _joined(text: str, spans: list[tuple[int, int]]) -> str:
    """`text` without the given spans; a gate text keeps its type."""
    pieces, at = [], 0
    for start, end in sorted(spans):
        pieces.append((at, start))
        at = end
    pieces.append((at, len(text)))
    if isinstance(text, gate.GateText):
        return gate.join("", [gate.cut(text, a, b) for a, b in pieces])
    return "".join(text[a:b] for a, b in pieces)


def split_tags(text: str) -> tuple[str, AnswerTags]:
    """The reply without its [SHAPE] and [OFFER] tags, and what they said."""
    plain = str(text)
    spans: list[tuple[int, int]] = []
    shape = None
    for match in _SHAPE_TAG.finditer(plain):
        spans.append(match.span())
        word = match.group(1).strip().lower()
        if shape is None and word in SHAPES:
            shape = word
    offer = None
    for match in _OFFER_TAG.finditer(plain):
        spans.append(match.span())
        start, end = match.span(1)
        piece = gate.cut(text, start, end) if isinstance(text, gate.GateText) else text[start:end]
        offer = tidy_query(piece) or None  # type kept; None when the query is empty
    if not spans:
        return text, AnswerTags()
    return _joined(text, spans), AnswerTags(shape=shape, offer_query=offer)


def leading_shape(text: str) -> str | None:
    """The shape if the reply so far starts with a complete [SHAPE:...] tag (for deciding early)."""
    match = _SHAPE_TAG.match(str(text).lstrip())
    if match is None:
        return None
    word = match.group(1).strip().lower()
    return word if word in SHAPES else None


def hide_tags(text: str) -> str:
    """What the bubble shows while the reply streams: no [SHAPE] tag, no [OFFER] or [POINT] tag,
    and no half-written tag at either end."""
    plain = str(text)
    if _LEADING_PARTIAL.match(plain):
        return ""
    if _SHAPE_TAG.match(plain.lstrip()):
        plain = _SHAPE_TAG.sub("", plain.lstrip(), count=1)
    cuts = [i for i in (plain.find("[OFFER"), plain.find("[POINT")) if i >= 0]
    if cuts:
        plain = plain[: min(cuts)]
    plain = _TRAILING_PARTIAL.sub("", plain)
    return plain.strip() if plain != str(text) else plain


# --- 2. the user's own words win ----------------------------------------------------------------


def user_override(question: str) -> str | None:
    """"short" or "full" when the user's own words ask for it; None when neither (or both) do."""
    text = str(question).lower()
    short = _count_phrases(text, _csv(settings.override_short_words)) > 0
    full = _count_phrases(text, _csv(settings.override_full_words)) > 0
    if short == full:
        return None
    return "short" if short else "full"


def system_parts(question: str) -> list[gate.GateText]:
    """The shape guidance (and the override line) for the system prompt; none when the picker is off."""
    if not settings.answer_shapes_on:
        return []
    parts = [gate.fixed(ANSWER_SHAPE_PROMPT)]
    kind = user_override(question)
    if kind == "short":
        parts.append(gate.fixed(OVERRIDE_SHORT_LINE))
    elif kind == "full":
        parts.append(gate.fixed(OVERRIDE_FULL_LINE))
    return parts


# --- 3. which model: hard questions go to the strong one ----------------------------------------


@dataclass(frozen=True)
class Route:
    strong: bool
    note: str = ""  # shown in the footer when Zov chose the strong model by itself
    score: int = 0
    asked_model: bool = False


def hard_score(question: str) -> int:
    """Strong words count 2 each, mild words 1 each, a number with a unit 1."""
    text = str(question).lower()
    score = 2 * _count_phrases(text, _csv(settings.hard_strong_words))
    score += _count_phrases(text, _csv(settings.hard_weak_words))
    units = _csv(settings.hard_unit_words)
    if units:
        alternatives = "|".join(re.escape(u) for u in units)
        if re.search(rf"\d[\d.,]*\s*(?:{alternatives})(?![\w'])", text):
            score += 1
    return score


def _asked(question: str) -> str:
    if type(question) not in (gate.UserWords, gate.RestoredText):
        raise gate.Refused("the question is plain text, not the user's own words")
    return question


async def classify_hard(client, model: str, question: str) -> bool | None:
    """The fast model's one-word call: True hard, False easy, None when it failed or was unclear.
    Only the user's words go out (through the gate): never a screenshot."""
    request = GeminiRequest(user_prompt=gate.prompt(gate.fixed("question:\n"), _asked(question)))
    try:
        raw = await asyncio.wait_for(
            client.generate_text(request, gate.plain_system_prompt(HARD_CHECK_SYSTEM_PROMPT), model,
                                 thinking_level="low"),
            timeout=settings.hard_check_timeout_s,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - any failure means the fast model answers
        logger.warning("hard-question check failed: %s", type(exc).__name__)
        return None
    words = _words(str(raw))
    if not words:
        return None
    if words[0] == "hard":
        return True
    if words[0] == "easy":
        return False
    return None


async def pick_route(client, fast_model: str, question: str, strong_button: bool = False) -> Route:
    """Strong button: strong. Off: fast. Otherwise the word score decides a clear case, and only an
    unsure score asks the fast model (one call)."""
    if strong_button:
        return Route(strong=True)
    if not settings.answer_shapes_on or not settings.auto_escalate_on:
        return Route(strong=False)
    score = hard_score(question)
    if score >= settings.hard_score_hard:
        logger.info("route: hard by word score (%d) → strong model", score)
        return Route(strong=True, note="hard question: strong model first", score=score)
    if score <= settings.hard_score_easy or len(str(question).split()) < settings.hard_check_min_words:
        logger.info("route: simple by word score (%d) → fast model", score)
        return Route(strong=False, score=score)
    verdict = await classify_hard(client, fast_model, question)
    logger.info("route: unsure (score %d), fast model said %s", score,
                {True: "hard", False: "easy", None: "nothing usable"}[verdict])
    if verdict:
        return Route(strong=True, note="hard question: strong model first", score=score, asked_model=True)
    return Route(strong=False, score=score, asked_model=True)


# --- 4. offer, then act -------------------------------------------------------------------------


def is_yes(reply: str) -> bool:
    """A short reply that only says yes (core yes words plus filler), with no "no" word in it."""
    words = _words(str(reply))
    if not words:
        return False
    core = _csv(settings.offer_yes_words)
    filler = _csv(settings.offer_yes_filler)
    if any(w in _csv(settings.offer_no_words) for w in words):
        return False
    vocabulary = {w for phrase in core + filler for w in phrase.split()}
    if any(w not in vocabulary for w in words):
        return False
    text = " ".join(words)
    return any(_phrase_re(p).findall(text) for p in core)


# --- 5. speech ----------------------------------------------------------------------------------

_EQUATION_LINE = re.compile(r"^[^=\n]*\w[^=\n]*=[^=\n]*\w[^=\n]*$", re.MULTILINE)


def spoken_line(shape: str | None, text: str) -> str | None:
    """The one short line Zov says instead of reading a worked solution, a fix or a draft; None means
    the answer is spoken the usual way. An untagged answer full of equations counts as a solution."""
    lines = {
        "solution": settings.spoken_line_solution,
        "fix": settings.spoken_line_fix,
        "draft": settings.spoken_line_draft,
    }
    if shape in lines:
        return lines[shape]
    if shape is None and len(_EQUATION_LINE.findall(str(text))) >= settings.speech_equation_lines:
        return settings.spoken_line_solution
    return None
