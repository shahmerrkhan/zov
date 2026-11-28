"""Chat memory: the latest exchanges word for word, older ones as a running summary.

Every vision question (typed or spoken) sends the conversation so far. To
keep that from growing forever, only the last KEEP_FULL question/answer
pairs are sent in full; when one falls out, the fast model folds it into a
running summary of about SUMMARY_WORDS words. That runs in the background
right after the answer, so nobody waits for it. If it fails, the old summary
stays and the fallen-out exchange is simply dropped.

Memory lives only as long as Clicky runs.

Every turn is kept in the gate's types (plan-privacy §4 step 5): the question as `UserWords` (or
`RestoredText` for a restarted background task), the answer as `ModelText` (or `RestoredText`), and
the running summary as the `ModelText` the summary request came back with. The summary request and
the summary in the system prompt are built only from those, so the door accepts them.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

from ..privacy import gate
from .gemini import ConversationTurn, GeminiRequest

logger = logging.getLogger(__name__)

KEEP_FULL = 5
SUMMARY_WORDS = 150
SUMMARY_TIMEOUT_S = 30.0

SUMMARY_SYSTEM_PROMPT = f"""\
you keep a running summary of an earlier part of a conversation between a user and clicky, a screen-aware assistant.
you get the current summary (maybe empty) and one or more older exchanges that no longer fit in the conversation window.
write an updated summary of at most {SUMMARY_WORDS} words that keeps what matters for later questions: what the user is working on, facts, names, numbers, decisions, and anything they asked clicky to remember.
plain prose, no lists, no preamble. reply with the summary only.
"""

SummaryWriter = Callable[[GeminiRequest, gate.SystemPrompt], Awaitable[str]]


def summary_for_system_prompt(summary: str) -> gate.GateText:
    """The summary's part of a system prompt (fixed text around the ModelText summary)."""
    if not summary:
        return gate.fixed("")
    if not gate.from_this_session(summary):  # only the door's answer may reach the system prompt
        logger.warning("memory summary left out of the system prompt: it isn't model text")
        return gate.fixed("")
    return gate.fill(
        "\n\nsummary of the earlier part of this conversation (older exchanges aren't shown in full):\n"
        "{summary}\n", summary=summary)


class ChatMemory:
    def __init__(self, write_summary: SummaryWriter | None = None, keep_full: int = KEEP_FULL) -> None:
        self._write_summary = write_summary
        self._keep_full = keep_full
        self.recent: list[ConversationTurn] = []
        self.summary = ""
        self._waiting: list[ConversationTurn] = []
        self._task: asyncio.Task | None = None
        self._cleared = 0  # counts `clear` calls: a summary started before one is never kept

    def set_summary_writer(self, write_summary: SummaryWriter) -> None:
        self._write_summary = write_summary

    def add(self, user_text: str, assistant_text: str) -> None:
        self.recent.append(ConversationTurn(user_text=user_text, assistant_text=assistant_text))
        while len(self.recent) > self._keep_full:
            self._waiting.append(self.recent.pop(0))
        if self._waiting and (self._task is None or self._task.done()):
            self._task = asyncio.ensure_future(self._summarize())

    def clear(self) -> None:
        """Forget everything: the latest exchanges, the running summary, and the exchanges still
        waiting to be summarised. A summary being written right now is cancelled and, if its
        answer still arrives, thrown away, so the old summary can never come back."""
        self._cleared += 1
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self.recent = []
        self._waiting = []
        self.summary = ""

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def wait_idle(self) -> None:
        """For tests: wait for the background summary to finish."""
        while self._task is not None and not self._task.done():
            await asyncio.gather(self._task, return_exceptions=True)

    async def _summarize(self) -> None:
        # Exchanges that fall out while a summary is being written are picked
        # up by the next loop instead of starting a second request in parallel.
        started = self._cleared
        while self._waiting:
            batch, self._waiting = self._waiting, []
            if self._write_summary is None:
                continue
            try:
                request = GeminiRequest(user_prompt=self._summary_prompt(batch))
            except gate.Refused as exc:  # a turn that isn't gate text is never sent
                logger.warning("memory summary not asked: %s", exc)
                continue
            try:
                text = await asyncio.wait_for(
                    self._write_summary(request, gate.plain_system_prompt(SUMMARY_SYSTEM_PROMPT)),
                    timeout=SUMMARY_TIMEOUT_S,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - a failed summary only loses old detail
                logger.warning("memory summary failed; keeping the old one: %s", exc)
                continue
            if started != self._cleared:
                return  # the memory was cleared while this summary was written: it is not kept
            if type(text) is not gate.ModelText:  # only the door's answer may become the summary
                logger.warning("memory summary: the answer isn't model text; keeping the old one")
                continue
            if text.strip():
                self.summary = _limit_words(gate.trim(text), SUMMARY_WORDS * 2)

    def _summary_prompt(self, batch: list[ConversationTurn]) -> gate.Prompt:
        parts: list[gate.GateText] = [gate.fixed("current summary:\n")]
        parts.append(self.summary if self.summary else gate.fixed("(none yet)"))
        parts.append(gate.fixed("\n\nolder exchanges:\n"))
        for n, turn in enumerate(batch):
            for value, allowed in ((turn.user_text, gate.HISTORY_USER_TYPES), (turn.assistant_text, gate.HISTORY_ANSWER_TYPES)):
                if type(value) not in allowed or (type(value) is gate.ModelText and not gate.from_this_session(value)):
                    raise gate.Refused("a remembered turn isn't gate text")
            parts += [gate.fixed("\n\n" if n else ""), gate.fixed("user: "), turn.user_text,
                      gate.fixed("\nclicky: "), turn.assistant_text]
        return gate.prompt(*parts)


_WORD = re.compile(r"\S+")


def _limit_words(text: str, max_words: int) -> str:
    """At most `max_words` words (cut after the last one kept), keeping the gate type."""
    found = list(_WORD.finditer(text))
    if len(found) <= max_words:
        return text
    end = found[max_words - 1].end()
    if isinstance(text, gate.GateText):
        return gate.cut(text, 0, end)
    return text[:end] + "…"
