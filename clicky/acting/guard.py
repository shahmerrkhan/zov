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
import os
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from ..hands import api as hands_api
from ..writing.browsers import KNOWN_CLASSES as BROWSER_CLASSES
from .links import LINKS
from .services import never_press_hits, services_for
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
        self._windows: dict[int, ExpectedWindow] = {}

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

    # the task's windows and the end focus (D14) -------------------------------------
    def note_window(self, window: object) -> None:
        """A window this task opened or switched to (called by the hands once it really did)."""
        with self._lock:
            ref = ExpectedWindow(window.id, window.pid, window.app_class)
            self._windows[ref.window_id] = ref

    def end_focus_refusal(self, window_id: object, obs: object, *, away: bool) -> Refusal | None:
        """Why the task may NOT end with focus on this window (None: it may). Only a window of this
        task, still the same window and app; never while away, never after Esc, Stop all or a limit."""
        with self._lock:
            if self._stop.is_set():
                return Refusal(hands_api.STOPPED, self.stop_reason or "stopped")
            if away:
                return Refusal(hands_api.REFUSED, "focus never moves while you're away")
            expected = self._windows.get(window_id) if isinstance(window_id, int) else None
            if expected is None:
                return Refusal(hands_api.REFUSED, "that window isn't one of this task's")
            now = obs.window(window_id) if isinstance(obs, hands_api.Observation) else None
            if now is None:
                return Refusal(hands_api.WINDOW_CHANGED, "that window is gone")
            if now.pid != expected.pid or _cls(now) != expected.app_class.lower():
                return Refusal(hands_api.WINDOW_CHANGED, "that window belongs to another program now")
            return None

    # actions ------------------------------------------------------------------------
    def authorize(self, action: object, obs: object, *, switch_on: bool, act_mode: bool, away: bool = False,
                  rung: str = "", request: str = "", projects_root: str | Path | None = None,
                  at_point: object | None = None) -> Refusal | None:
        """Why this action must not run now (None: it may run). Counts its step when allowed.

        Called right before the action starts, once per action. `obs`: the last observation;
        `away`: the user counts as away (60 s idle or the screen locked; an unreadable idle time
        is passed as False); `rung`: how it will run (only for read_page while away);
        `request`, `projects_root`, `at_point`: as for `action_refusal`, whose rules apply too.
        A `waiting_for_you` ends the batch: its actions are dropped, never run later (R17).
        """
        with self._lock:
            refusal = self._refusal_locked(action, obs, switch_on, act_mode)
            if refusal is None:
                refusal = away_refusal(action.kind, away, rung)
            if refusal is None:
                why = action_refusal(action, obs, request=request, projects_root=projects_root, at_point=at_point)
                if why is not None:
                    refusal = Refusal(hands_api.REFUSED, why)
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


# --- Act mode: per-kind rules (H3b) -----------------------------------------------------------

# Where Act clicks and types in Ring 1 (R2): browsers, text editors, terminals and the scratch
# apps, by exact WM_CLASS class (lower case). Every other app is look-only.
ACT_EDITOR_CLASSES = frozenset({
    "mousepad", "xed", "gedit", "gnome-text-editor", "org.gnome.texteditor", "kate", "kwrite", "pluma",
    "leafpad", "featherpad", "geany",
})
ACT_TERMINAL_CLASSES = frozenset({
    "xfce4-terminal", "gnome-terminal", "gnome-terminal-server", "konsole", "kitty", "alacritty", "xterm",
    "tilix", "terminator", "urxvt", "wezterm", "foot", "qterminal", "lxterminal", "mate-terminal", "ptyxis",
    "kgx", "org.gnome.console",
})
ACT_SCRATCH_CLASSES = frozenset({"zenity"})
ACT_APP_CLASSES = BROWSER_CLASSES | ACT_EDITOR_CLASSES | ACT_TERMINAL_CLASSES | ACT_SCRATCH_CLASSES
# Shortcuts go only to Firefox, Chrome and Opera windows (R11).
SHORTCUT_CLASSES = frozenset({
    "firefox", "firefox-esr", "firefox-beta", "firefox-nightly", "firefox-developer-edition",
    "firefoxdeveloperedition", "org.mozilla.firefox",
    "google-chrome", "google-chrome-beta", "google-chrome-unstable", "google-chrome-canary",
    "opera", "opera gx", "opera beta", "opera developer", "opera-beta", "opera-developer", "opera-gx",
})

# Accessibility roles (lower case, "_" and "-" read as spaces).
CLICK_ROLES = frozenset({  # D8: buttons, links, tabs, menu items, list rows
    "push button", "button", "link", "page tab", "tab", "menu item", "list item", "table row", "tree item",
})
EDIT_ROLES = frozenset({"entry", "text", "terminal", "document text", "editbar"})  # D7
PASSWORD_ROLES = frozenset({"password text"})
# Page_Up / Page_Down never go where they could change a value or reach a shell (R12).
_NO_PAGE_KEY_ROLES = EDIT_ROLES | PASSWORD_ROLES | frozenset({
    "slider", "spin button", "list", "list box", "combo box", "table", "tree", "tree table",
})
# No line break of any kind in Act text, in any box (R4).
LINE_BREAKS = frozenset("\n\r\v\f\x1c\x1d\x1e\x85  ")
_URL_EDGES_START = "<([{\"'"
_URL_EDGES_END = ">)]}\"'.,;:!?"


def default_projects_root() -> Path:
    """The one folder run_template works in (R18); the setting comes with H12."""
    return Path.home() / "Projects"


def _role(element: object) -> str:
    """The element's accessibility role, or "" when it can't be read (screen-numbered ones too)."""
    if getattr(element, "source", "") != "a11y":
        return ""
    return " ".join((getattr(element, "role", "") or "").lower().replace("_", " ").replace("-", " ").split())


def _cls(window: object) -> str:
    return (getattr(window, "app_class", "") or "").strip().lower()


def act_app_refusal(window: object) -> str | None:
    """Why Act may not click or type in this window (R2), or None."""
    if window is None:
        return "Clicky can't tell which app that is in"
    if _cls(window) not in ACT_APP_CLASSES:
        return f"Act only looks in {_cls(window) or 'that app'}; it clicks and types in browsers, editors and terminals"
    return None


def _target_refusal(element: object, obs: hands_api.Observation) -> str | None:
    """The app and role checks shared by click and type."""
    app = act_app_refusal(obs.window(getattr(element, "window_id", None)))
    if app:
        return app
    if not _role(element):
        return "Clicky can't read what that is, so it only looks there"  # R3
    return None


def _click_refusal(element: object, action: hands_api.Action, obs: hands_api.Observation) -> str | None:
    problem = _target_refusal(element, obs)
    if problem:
        return problem
    role = _role(element)
    if role not in CLICK_ROLES:
        return f"Act doesn't click a {role}"
    name = getattr(element, "name", "") or ""
    if not name.strip():
        return "it has no name, so Clicky can't tell what it does"
    texts = (name, action.label, action.does)
    found = forbidden_hits(*texts)
    if found:
        return f'its text matches the forbidden word "{found[0]}"'
    window = obs.window(element.window_id)
    extra = never_press_hits(services_for(window.app_class, window.title), *texts)
    if extra:
        return f'its text matches "{extra[0]}", which Clicky never presses in this app'
    return None  # the model's own "safe" is never counted in Act (R6)


def act_text_refusal(text: object) -> str | None:
    """Why this text may not be typed in Act mode: one line only, everywhere (R4)."""
    if not isinstance(text, str) or not text:
        return "there is no text"
    if any(ch in LINE_BREAKS for ch in text):
        return "Act types one line only, with no line break"
    if not text_safe_for_keys(text):
        return "the text holds control characters"
    return None


def _type_refusal(element: object, action: hands_api.Action, obs: hands_api.Observation) -> str | None:
    problem = _target_refusal(element, obs)
    if problem:
        return problem
    role = _role(element)
    if role in PASSWORD_ROLES:
        return "Clicky never types into a password box"
    if role not in EDIT_ROLES:
        return f"Act doesn't type into a {role}"
    return act_text_refusal(action.args.get("text"))


def _same_element(a: object, b: object) -> bool:
    return getattr(a, "window_id", None) == getattr(b, "window_id", None) and getattr(a, "box", None) == getattr(
        b, "box", None)


def _shortcut_refusal(action: hands_api.Action, obs: hands_api.Observation) -> str | None:
    if action.args.get("name") not in hands_api.SHORTCUT_NAMES:
        return "that shortcut isn't on the list"
    window = obs.window(obs.active)
    if window is None or _cls(window) not in SHORTCUT_CLASSES:
        return "shortcuts go only to Firefox, Chrome and Opera"
    role = _role(obs.focused)
    if not role:
        return "Clicky can't read where the focus is"
    if role in EDIT_ROLES or role in PASSWORD_ROLES:
        return "the focus is in a text box"
    return None


def page_keys_refusal(obs: hands_api.Observation) -> str | None:
    """Why scroll may not use Page_Up / Page_Down here (R12), or None. Never in a terminal, never
    where the focus can't be read or is in a box whose value a Page key could change."""
    window = obs.window(obs.active)
    if window is None:
        return "Clicky can't tell which window is active"
    if _cls(window) in ACT_TERMINAL_CLASSES:
        return "Page keys never go to a terminal"
    role = _role(obs.focused)
    if not role:
        return "Clicky can't read where the focus is"
    if role in _NO_PAGE_KEY_ROLES:
        return f"the focus is in a {role}"
    return None


def _https_url(url: object) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf") for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname)


def _in_request(url: str, request: str) -> bool:
    """The URL appears word for word in the user's own request (R1)."""
    for word in (request or "").split():
        if word.lstrip(_URL_EDGES_START).rstrip(_URL_EDGES_END) == url:
            return True
    return False


def open_link_refusal(link: object, request: str) -> str | None:
    """A link from the table (its key or URL), or an https URL written word for word in the user's
    request (R1); never one the model wrote."""
    if any(link in (lk.key, lk.url) for lk in LINKS):
        return None
    if not _https_url(link):
        return "Clicky opens only https links"
    if not _in_request(link, request):
        return "Clicky opens only links from its table or written in your request"
    return None


def template_refusal(template: object, path: object, url: object, root: str | Path | None = None) -> str | None:
    """mkdir -p / git clone: the path strictly inside the one projects folder (R18), no `..`, no
    option-looking part, symlinks followed; git clone needs an https URL, mkdir takes none (D10)."""
    if template not in hands_api.TEMPLATES:
        return "that command isn't one of the two templates"
    if not isinstance(path, str) or not path.strip():
        return "there is no folder"
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in path) or path.startswith("~"):
        return "that folder name isn't allowed"
    parts = Path(path).parts
    if ".." in parts or any(p.startswith("-") for p in parts):
        return "that folder name isn't allowed"
    base = Path(root).expanduser() if root is not None else default_projects_root()
    if not base.is_absolute():
        return "the projects folder isn't set"
    target = Path(os.path.normpath(base / path))
    real_base = Path(os.path.realpath(base))
    real_target = Path(os.path.realpath(target))
    for t, b in ((target, Path(os.path.normpath(base))), (real_target, real_base)):
        if t == b or b not in t.parents:
            return f"the folder must be inside {base}"
    if template == hands_api.GIT_CLONE:
        if not _https_url(url) or str(url).startswith("-"):
            return "git clone needs an https link"
    elif url is not None:
        return "mkdir takes no link"
    return None


def action_refusal(action: object, obs: object, *, request: str = "", projects_root: str | Path | None = None,
                   at_point: object | None = None) -> str | None:
    """Why this Act action is refused by its kind's rules (None: the rules allow it).

    `obs`: the last observation; `request`: the user's own words for this task (R1); `at_point`:
    for a click on a raw point, what accessibility reads at that spot (an ElementRef, None when
    nothing can be read). The model's own "safe" is never read here (R6).
    """
    if not isinstance(action, hands_api.Action) or not isinstance(obs, hands_api.Observation):
        return "not an action"
    kind, args = action.kind, action.args
    if kind in hands_api.REFUSED_KINDS:
        return f"{kind} is not allowed"
    if kind not in ACT_KINDS:
        return f"Clicky doesn't do that in Act mode ({kind})"
    if kind == hands_api.CLICK:
        if "element" in args:
            element = obs.element(args["element"])
            if element is None:
                return "that number wasn't drawn in the last look"
            return _click_refusal(element, action, obs)
        if at_point is None or not _role(at_point):
            return "Clicky can't read what is at that spot, so it only looks there"  # R3
        if any(_same_element(at_point, e) for e in obs.elements):
            return "that spot has a number: use the number"  # D5
        return _click_refusal(at_point, action, obs)
    if kind == hands_api.TYPE:
        element = obs.element(args.get("element"))
        if element is None:
            return "that number wasn't drawn in the last look"
        return _type_refusal(element, action, obs)
    if kind == hands_api.CLOSE_WINDOW:
        window = obs.window(args.get("window"))
        if window is None or not window.opened_by_clicky:
            return "Clicky closes only windows it opened in this task"  # D9
        return None
    if kind == hands_api.SHORTCUT:
        return _shortcut_refusal(action, obs)
    if kind == hands_api.OPEN_LINK:
        return open_link_refusal(args.get("link"), request)
    if kind == hands_api.RUN_TEMPLATE:
        return template_refusal(args.get("template"), args.get("path"), args.get("url"), projects_root)
    return None  # observe, list, workspace, move, focus, launch, scroll, read: limits and window checks


# --- Act mode: away gate (H3c) -------------------------------------------------------------------

RUNG_A11Y = "accessibility"
# While the user is away only actions that send no key or mouse input and move no focus run
# (R15, R16): look, list windows, read through accessibility, move a window.
AWAY_OK_KINDS = frozenset({hands_api.OBSERVE, hands_api.LIST_WINDOWS, hands_api.MOVE_WINDOW})
AWAY_A11Y_KINDS = frozenset({hands_api.READ_PAGE})  # only by accessibility (no scrolling)


def away_refusal(kind: str, away: bool, rung: str = "") -> Refusal | None:
    """`waiting_for_you` for an action that must wait until the user is back, else None."""
    if not away or kind in AWAY_OK_KINDS or (kind in AWAY_A11Y_KINDS and rung == RUNG_A11Y):
        return None
    return Refusal(hands_api.WAITING_FOR_YOU, "it waits until you're back")
