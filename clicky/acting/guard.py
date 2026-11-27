"""The acting guard: fixed safety rules for everything Clicky does on its own.

Every action an acting task takes (open a link, start an app, switch to a window,
press a button) goes through `ActTask.authorize` first, and every key the typing
code sends goes through `key_allowed`. None of these rules can be loosened by a
setting or by anything Gemini answers.

Rules:
  - Esc is the only hard stop: the Esc grab's thread sets the task's stop flag
    directly, and every action checks that flag right before it starts.
  - At most MAX_STEPS actions and TASK_LIMIT_S seconds per task (time spent waiting
    for the user doesn't count), and at most MAX_OPENED new windows or tabs.
  - A Gemini answer counts only for the live task and its current step, once.
  - The target window must still be there and still be the expected app before
    every action; the user's own mouse and keyboard use never stops a task.
  - Keys: only the few the typing code needs. Enter, Ctrl+Enter, Delete, Alt+F4,
    Ctrl+W, Ctrl+Q (and anything else not listed) are never sent. Shift+Enter only
    as a line break between lines, in a box accessibility confirms is multi-line.
  - Buttons: never one without a name; never one the forbidden-word list matches
    (words.py); never one Gemini didn't explicitly call safe.
  - A click on a spot of the screenshot (a button accessibility doesn't list): the words the
    model read on it and what it says the button does go through the same list and verdict;
    then the spot is looked at again (accessibility, else a close-up read by Gemini a second
    time) and whatever is found there goes through them once more. Either look failing, being
    unsure or running out of time means no click.
"""

from __future__ import annotations

import logging
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass

from ..hands import api as hands_api
from .words import forbidden_hits

logger = logging.getLogger(__name__)

MAX_STEPS = 8
TASK_LIMIT_S = 60.0
MAX_OPENED = 2  # new windows or tabs per task
CLOSEUP_LIMIT_S = 2.0  # the backup click's close-up look: no click when it runs out

# Action kinds. CLICK_POINT is a screenshot-guided click on a button accessibility doesn't
# list: it passes the same checks as a press, plus a second look at the spot (actor.click_point).
OPEN_LINK = "open link"
START_APP = "start app"
SWITCH_WINDOW = "switch window"
PRESS_BUTTON = "press button"
CLICK_POINT = "click point"
# Not an action on the screen: the check asked once more with the window's buttons listed (after
# an answer that named a button that wasn't listed). It counts as a step for the limits.
ASK_WITH_BUTTONS = "ask again with the buttons"
ALLOWED_KINDS = frozenset({OPEN_LINK, START_APP, SWITCH_WINDOW, PRESS_BUTTON, CLICK_POINT, ASK_WITH_BUTTONS})
OPENS_SOMETHING = frozenset({OPEN_LINK, START_APP})

# --- keys --------------------------------------------------------------------------

LINE_BREAK_KEY = "shift+Return"
# Every key the typing code may send (typer.py). Anything else is refused.
ALLOWED_KEYS = frozenset({
    "ctrl+Home", "ctrl+End",  # to the start or end of a box
    "ctrl+a", "ctrl+v", "ctrl+shift+v",  # select all, paste (terminals: Ctrl+Shift+V)
    "BackSpace", "ctrl+z",  # a follow-up rewrite: remove Clicky's own selected text, undo a surprise
    LINE_BREAK_KEY,
})
# Never sent, whatever the allowlist says (a second line of defence if it's ever edited).
_BANNED_KEYSYMS = frozenset({"return", "kp_enter", "enter", "iso_enter", "linefeed", "delete", "kp_delete"})
_BANNED_COMBOS = frozenset({"alt+f4", "ctrl+w", "ctrl+q", "ctrl+shift+w", "ctrl+shift+q", "ctrl+f4"})


def key_allowed(key: str, line_break_ok: bool = False) -> bool:
    """May the typing code send this xdotool key? Shift+Enter only with `line_break_ok`."""
    if key not in ALLOWED_KEYS:
        return False
    parts = [p.strip().lower() for p in key.split("+")]
    if "+".join(parts) in _BANNED_COMBOS:
        return False
    if key == LINE_BREAK_KEY:
        return line_break_ok
    return not any(p in _BANNED_KEYSYMS for p in parts)


def text_safe_for_keys(text: str) -> bool:
    """Text xdotool may type key by key: no control characters except line breaks
    (handled separately), no Unicode line or paragraph separators. A "\\r" would be
    typed as Enter and a tab could move focus onto a Send button."""
    for ch in text:
        if ch == "\n":
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") and ch not in ("‍", "‌"):
            return False
    return True


# --- buttons -----------------------------------------------------------------------


def button_refusal(name: str, other_texts: list[str], gemini_safe: object) -> str | None:
    """Why a button must not be pressed (None: it may be).

    `name`: the button's accessible name; `other_texts`: its description, tooltip,
    attributes and Gemini's note of what it does; `gemini_safe`: the check's verdict,
    which must be exactly True. The list is checked first and always wins.
    """
    if not name.strip():
        return "it has no name, so Clicky can't tell what it does"
    found = forbidden_hits(name, *other_texts)
    if found:
        return f'its text matches the forbidden word "{found[0]}"'
    if gemini_safe is not True:
        return "Gemini didn't say it is safe to press"
    return None


# --- the task ------------------------------------------------------------------------


@dataclass(frozen=True)
class ExpectedWindow:
    """The window an acting task works in. `markers`: words its title must keep
    (one of them), for a page Clicky opened by link; empty for an app window."""

    window_id: int
    pid: int | None
    app_class: str
    markers: tuple[str, ...] = ()


def window_problem(expected: ExpectedWindow, now: object | None) -> str | None:
    """Why the window isn't the expected one any more (None: it still is).

    `now`: the same window read again (a WritingTarget or WindowInfo), None if it's gone.
    """
    if now is None:
        return "the window Clicky was working in is gone"
    if getattr(now, "window_id", None) != expected.window_id:
        return "the window Clicky was working in is gone"
    if expected.pid is not None and getattr(now, "pid", None) not in (None, expected.pid):
        return "that window now belongs to another program"
    if (getattr(now, "app_class", "") or "").lower() != expected.app_class.lower():
        return "that window is a different app now"
    if expected.markers:
        title = (getattr(now, "title", "") or "").lower()
        if not any(m.lower() in title for m in expected.markers):
            return "that window shows a different page now"
    return None


class ActTask:
    """One acting task: its id, limits, stop flag and the answers it has used."""

    def __init__(self, limit_s: float = TASK_LIMIT_S, max_steps: int = MAX_STEPS, max_opened: int = MAX_OPENED,
                 clock=time.monotonic) -> None:
        self.id = uuid.uuid4().hex[:12]
        self._clock = clock
        self._limit_s = limit_s
        self._max_steps = max_steps
        self._max_opened = max_opened
        self._started = clock()
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._stop = threading.Event()  # set straight from the Esc grab's thread
        self._lock = threading.Lock()
        self.stop_reason = ""
        self.step = 0  # the step whose answer is awaited (0: the first check)
        self.steps_used = 0  # actions taken
        self.opened = 0
        self._answered: set[int] = set()
        self.expected: ExpectedWindow | None = None

    # stop -------------------------------------------------------------------------
    def stop(self, reason: str = "stopped") -> None:
        """Stop for good (Esc, a limit, a problem). Safe from any thread; the first reason stays."""
        with self._lock:
            if not self._stop.is_set():
                self.stop_reason = reason
                self._stop.set()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    # time ---------------------------------------------------------------------------
    def elapsed(self) -> float:
        now = self._clock()
        paused = self._paused_total + (now - self._paused_at if self._paused_at is not None else 0.0)
        return now - self._started - paused

    def time_left(self) -> float:
        return self._limit_s - self.elapsed()

    def pause(self) -> None:
        """Waiting for the user: the clock stops."""
        if self._paused_at is None:
            self._paused_at = self._clock()

    def resume(self) -> None:
        if self._paused_at is not None:
            self._paused_total += self._clock() - self._paused_at
            self._paused_at = None

    # answers ------------------------------------------------------------------------
    def tag(self) -> tuple[str, int]:
        """What a Gemini request for the current step carries."""
        return self.id, self.step

    def accept_answer(self, tag: tuple[str, int] | None) -> bool:
        """True once for an answer to this live task's current step; False for anything else."""
        with self._lock:
            if self._stop.is_set() or tag is None:
                return False
            task_id, step = tag
            if task_id != self.id or step != self.step or step in self._answered:
                return False
            self._answered.add(step)
            return True

    # actions ------------------------------------------------------------------------
    def authorize(self, kind: str, switch_on: bool, window_now: object | None = None,
                  check_window: bool = True) -> str | None:
        """Why this action must not run now (None: it may run). Counts the step when allowed.

        Called right before the action starts. `window_now`: the expected window read
        again just now (ignored when `check_window` is False, e.g. the first action, which
        starts from the user's own window, checked by the caller).
        """
        with self._lock:
            if self._stop.is_set():
                return self.stop_reason or "stopped"
            if not switch_on:
                return "acting is switched off in the tray"
            if kind not in ALLOWED_KINDS:
                return f"Clicky doesn't do that ({kind})"
            if self.steps_used >= self._max_steps:
                return f"it took more than {self._max_steps} steps"
            if self.time_left() <= 0:
                return f"it took longer than {self._limit_s:.0f} s"
            if kind in OPENS_SOMETHING and self.opened >= self._max_opened:
                return f"it would open more than {self._max_opened} windows or tabs"
            if check_window and self.expected is not None:
                problem = window_problem(self.expected, window_now)
                if problem is not None:
                    return problem
            self.steps_used += 1
            if kind in OPENS_SOMETHING:
                self.opened += 1
            return None

    def next_step(self) -> None:
        """The action ran: the next Gemini answer belongs to the next step."""
        with self._lock:
            self.step += 1


# --- Act mode (plan-hands H3) ---------------------------------------------------------------
#
# Act mode has its OWN kind list and its own task class. Write's ALLOWED_KINDS and ActTask are
# untouched, so Write's actor can never authorize an Act kind, and an AgentTask never authorizes
# a Write kind.

# Every hands action kind (hands/api.py). finish and ask_user are not actions on the screen and
# drag is not in Ring 1 (D11): none of them is here.
ACT_KINDS = frozenset(hands_api.ACTION_KINDS)
ACT_OPENS_SOMETHING = frozenset({hands_api.LAUNCH, hands_api.OPEN_LINK})


@dataclass(frozen=True)
class Limits:
    steps: int
    seconds: float
    opened: int  # new windows or tabs


ACT_LIMITS = Limits(30, 300.0, 4)  # D6
# Act's share of each model's daily Gemini requests (R22): Act stops with `limit` at this share
# and never uses Write's part. Used by the loop (H9).
ACT_QUOTA_SHARE = 0.5


@dataclass(frozen=True)
class Refusal:
    """Why an Act action must not run now: a result code (hands/api.py) and a reason."""

    code: str
    why: str


class AgentTask:
    """One Act mode task: its id, limits, stop flag, and the model answers it has used.

    One model answer covers a batch of 1 to MAX_BATCH actions (R9): the loop asks for
    `answer_tag()`, `accept_answer(tag, n)` takes the answer once, and every action of the
    batch carries that tag; each action counts one step. A batch ends at its first refusal.
    """

    def __init__(self, limits: Limits = ACT_LIMITS, clock=time.monotonic) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.limits = limits
        self._clock = clock
        self._started = clock()
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._stop = threading.Event()  # set straight from the Esc grab's thread or Stop all
        self._lock = threading.Lock()
        self.stop_reason = ""
        self.answers = 0  # model answers accepted
        self.steps_used = 0  # actions authorized
        self.opened = 0  # new windows or tabs authorized
        self._used_tags: set[str] = set()
        self._batch_tag = ""
        self._batch_left = 0

    # stop -------------------------------------------------------------------------
    def stop(self, reason: str = "stopped") -> None:
        """Stop for good (Esc, Stop all, a limit). Safe from any thread; the first reason stays."""
        with self._lock:
            self._stop_locked(reason)

    def _stop_locked(self, reason: str) -> None:
        if not self._stop.is_set():
            self.stop_reason = reason
            self._stop.set()
        self._batch_left = 0

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    # time ---------------------------------------------------------------------------
    def elapsed(self) -> float:
        now = self._clock()
        paused = self._paused_total + (now - self._paused_at if self._paused_at is not None else 0.0)
        return now - self._started - paused

    def time_left(self) -> float:
        return self.limits.seconds - self.elapsed()

    def pause(self) -> None:
        """Waiting for the user: the clock stops."""
        if self._paused_at is None:
            self._paused_at = self._clock()

    def resume(self) -> None:
        if self._paused_at is not None:
            self._paused_total += self._clock() - self._paused_at
            self._paused_at = None

    # answers ------------------------------------------------------------------------
    def answer_tag(self) -> str:
        """What the next model request carries; its answer's actions carry it back."""
        return f"{self.id}:{self.answers}"

    def accept_answer(self, tag: object, count: int) -> bool:
        """True once for the answer to this live task's current request holding 1 to MAX_BATCH
        actions; False for anything else (a stale, reused or foreign tag, a bad count)."""
        with self._lock:
            if self._stop.is_set() or not isinstance(tag, str) or tag in self._used_tags:
                return False
            if tag != f"{self.id}:{self.answers}":
                return False
            if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= hands_api.MAX_BATCH:
                return False
            self._used_tags.add(tag)
            self.answers += 1
            self._batch_tag, self._batch_left = tag, count
            return True

    # actions ------------------------------------------------------------------------
    def authorize(self, action: object, obs: object, *, switch_on: bool, act_mode: bool) -> Refusal | None:
        """Why this action must not run now (None: it may run). Counts its step when allowed.

        Called right before the action starts, once per action. `obs`: the last observation.
        """
        with self._lock:
            refusal = self._refusal_locked(action, obs, switch_on, act_mode)
            if refusal is not None:
                self._batch_left = 0  # the batch stops at its first refusal
                return refusal
            self._batch_left -= 1
            self.steps_used += 1
            if action.kind in ACT_OPENS_SOMETHING:
                self.opened += 1
            return None

    def _refusal_locked(self, action: object, obs: object, switch_on: bool, act_mode: bool) -> Refusal | None:
        if self._stop.is_set():
            return Refusal(hands_api.STOPPED, self.stop_reason or "stopped")
        if not switch_on:
            return Refusal(hands_api.REFUSED, "acting is switched off in the tray")
        if not act_mode:
            return Refusal(hands_api.REFUSED, "Act mode is not on")
        if not isinstance(action, hands_api.Action):
            return Refusal(hands_api.REFUSED, "not an action")
        if action.kind not in ACT_KINDS:
            return Refusal(hands_api.REFUSED, f"Clicky doesn't do that in Act mode ({action.kind})")
        if not action.tag or action.tag != self._batch_tag or self._batch_left <= 0:
            return Refusal(hands_api.REFUSED, "that action doesn't belong to the current model answer")
        if self.steps_used >= self.limits.steps:
            self._stop_locked(f"it took more than {self.limits.steps} steps")
            return Refusal(hands_api.LIMIT, self.stop_reason)
        if self.time_left() <= 0:
            self._stop_locked(f"it took longer than {self.limits.seconds:.0f} s")
            return Refusal(hands_api.LIMIT, self.stop_reason)
        if action.kind in ACT_OPENS_SOMETHING and self.opened >= self.limits.opened:
            return Refusal(hands_api.LIMIT, f"it would open more than {self.limits.opened} windows or tabs")
        shape = hands_api.action_problem(action, obs)
        if shape is not None:
            return Refusal(hands_api.REFUSED, shape)
        return None
