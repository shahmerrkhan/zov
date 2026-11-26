"""The hands' data types and the shape checks on what the brain asks for (plan-hands section 5).

Shape only: a known kind, the right arguments with the right types and ranges, element numbers and
window ids that the last observation really showed, a batch of 1 to 3. Whether an action is SAFE is
the acting guard's job (acting/guard.py); a shape that passes here can still be refused there.

Workspaces are 0-based here and in tools.py (the user sees them 1-based, plan S14). Element numbers
are only ever ones Clicky drew in the last observation (D5); any other number is refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# --- kinds ---------------------------------------------------------------------------

LIST_WINDOWS = "list_windows"
OBSERVE = "observe"
SWITCH_WORKSPACE = "switch_workspace"
MOVE_WINDOW = "move_window"
FOCUS_WINDOW = "focus_window"
LAUNCH = "launch"
OPEN_LINK = "open_link"
CLOSE_WINDOW = "close_window"
CLICK = "click"
TYPE = "type"
SCROLL = "scroll"
READ_PAGE = "read_page"
SHORTCUT = "shortcut"
RUN_TEMPLATE = "run_template"
# Not actions on the screen: they end the loop with their payload.
FINISH = "finish"
ASK_USER = "ask_user"

ACTION_KINDS = (
    LIST_WINDOWS, OBSERVE, SWITCH_WORKSPACE, MOVE_WINDOW, FOCUS_WINDOW, LAUNCH, OPEN_LINK,
    CLOSE_WINDOW, CLICK, TYPE, SCROLL, READ_PAGE, SHORTCUT, RUN_TEMPLATE,
)
END_KINDS = (FINISH, ASK_USER)
KINDS = ACTION_KINDS + END_KINDS
# Drag is not in Ring 1 (D11): named so the refusal can say so.
REFUSED_KINDS = frozenset({"drag"})

# A batch never mixes acting with typing (S18).
ACTING_KINDS = frozenset({CLICK, SHORTCUT, FOCUS_WINDOW})
TYPING_KINDS = frozenset({TYPE})

MAX_BATCH = 3  # actions per model answer before Clicky looks again (D3)
MAX_PAGES = 10  # read_page cap (S5)
MAX_SCROLL = 3  # wheel notches per scroll (S4)
MAX_REPLIES = 4  # ask_user quick replies, as Write's quick replies
MAX_TEXT = 2000  # characters in a type action
MAX_ANSWER = 4000  # characters in a finish answer or a question
POINT_MAX = 1000  # points are 0-1000 per screen

DIRECTIONS = ("up", "down", "left", "right")
# The shortcut names the brain may use (R11). What each one sends and checks is shortcuts.py (H8).
SHORTCUT_NAMES = ("next_tab", "previous_tab", "address_bar")
MKDIR = "mkdir"
GIT_CLONE = "git_clone"
TEMPLATES = (MKDIR, GIT_CLONE)

ELEMENT_SOURCES = ("a11y", "screen")

# --- result codes (S3) -----------------------------------------------------------------

OK = "ok"
NO_EFFECT = "no_effect"
END_REACHED = "end_reached"
REFUSED = "refused"
WINDOW_CHANGED = "window_changed"
DIALOG_APPEARED = "dialog_appeared"
OPEN_TIMEOUT = "open_timeout"
ACTIVATE_FAILED = "activate_failed"
WORKSPACE_FAILED = "workspace_failed"
MOVE_FAILED = "move_failed"
CLOSE_REFUSED_BY_APP = "close_refused_by_app"
CANNOT_SEE = "cannot_see"
STOPPED = "stopped"
LIMIT = "limit"
WAITING_FOR_YOU = "waiting_for_you"
CODES = frozenset({
    OK, NO_EFFECT, END_REACHED, REFUSED, WINDOW_CHANGED, DIALOG_APPEARED, OPEN_TIMEOUT,
    ACTIVATE_FAILED, WORKSPACE_FAILED, MOVE_FAILED, CLOSE_REFUSED_BY_APP, CANNOT_SEE, STOPPED, LIMIT,
    WAITING_FOR_YOU,
})

# --- data types --------------------------------------------------------------------------


@dataclass(frozen=True)
class WindowRef:
    id: int
    pid: int | None
    app_class: str
    title: str  # screen text: untrusted
    workspace: int | None  # 0-based; -1 = on every workspace (sticky); None = unreadable
    minimized: bool = False
    opened_by_clicky: bool = False


@dataclass(frozen=True)
class ElementRef:
    number: int  # the number Clicky drew in this observation
    window_id: int
    source: str  # "a11y" or "screen"
    role: str  # "" when it can't be read
    name: str  # screen text: untrusted
    box: tuple[int, int, int, int]  # x, y, width, height in screen pixels


@dataclass(frozen=True)
class Point:
    screen: int
    x: int  # 0-1000
    y: int  # 0-1000


@dataclass(frozen=True)
class Observation:
    workspace: int | None  # the current one, 0-based
    workspaces: int  # how many
    windows: tuple[WindowRef, ...] = ()
    active: int | None = None  # window id
    focused: ElementRef | None = None
    elements: tuple[ElementRef, ...] = ()
    marked_screenshot: bytes | None = None
    page_text: str = ""  # screen text: untrusted
    note: str = ""

    def window(self, wid: object) -> WindowRef | None:
        return next((w for w in self.windows if w.id == wid), None)

    def element(self, number: object) -> ElementRef | None:
        return next((e for e in self.elements if e.number == number), None)


@dataclass(frozen=True)
class Action:
    kind: str
    args: dict[str, Any] = field(default_factory=dict)
    label: str = ""  # what the model says it is acting on
    does: str = ""  # what the model says it will do
    safe: bool | None = None  # the model's own verdict: logged, never counted in Act (R6)
    why: str = ""
    tag: str = ""  # the model answer this action came from (set by the loop)


@dataclass(frozen=True)
class Result:
    ok: bool
    code: str
    why: str = ""
    changed: bool = False
    observation: Observation | None = None
    seconds: float = 0.0
    rung: str = ""

    def __post_init__(self) -> None:
        if self.code not in CODES:
            raise ValueError(f"unknown result code {self.code!r}")
        if self.ok != (self.code == OK):
            raise ValueError("ok must be true exactly when the code is ok")


# --- shape checks ----------------------------------------------------------------------------


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v: object, cap: int) -> str | None:
    if not isinstance(v, str) or not v.strip():
        return "must be non-empty text"
    if len(v) > cap:
        return f"is longer than {cap} characters"
    return None


def _workspace(v: object, obs: Observation | None) -> str | None:
    if not _int(v):
        return "must be a whole number"
    if obs is None:
        return "has no observation to check against"
    if not 0 <= v < obs.workspaces:
        return f"must be 0 to {obs.workspaces - 1}"
    return None


def _window(v: object, obs: Observation | None) -> str | None:
    if not _int(v):
        return "must be a window id"
    if obs is None or obs.window(v) is None:
        return "is not a window in the last observation"
    return None


def _element(v: object, obs: Observation | None) -> str | None:
    if not _int(v):
        return "must be an element number"
    if obs is None or obs.element(v) is None:
        return "was not drawn in the last observation"
    return None


def _point(v: object, obs: Observation | None) -> str | None:
    if not isinstance(v, Point):
        return "must be a point"
    if not (_int(v.screen) and _int(v.x) and _int(v.y)):
        return "must have whole numbers"
    if v.screen < 0 or not (0 <= v.x <= POINT_MAX and 0 <= v.y <= POINT_MAX):
        return f"must be on a screen, 0 to {POINT_MAX}"
    return None


def _ranged(lo: int, hi: int):
    def check(v: object, obs: Observation | None) -> str | None:
        if not _int(v) or not lo <= v <= hi:
            return f"must be a whole number from {lo} to {hi}"
        return None
    return check


def _one_of(choices: tuple[str, ...]):
    def check(v: object, obs: Observation | None) -> str | None:
        if v not in choices:
            return "must be one of " + ", ".join(choices)
        return None
    return check


def _replies(v: object, obs: Observation | None) -> str | None:
    if not isinstance(v, (list, tuple)) or not 1 <= len(v) <= MAX_REPLIES:
        return f"must be a list of 1 to {MAX_REPLIES} replies"
    if any(_text(r, 60) for r in v):
        return "must be short non-empty texts"
    return None


_CHECKS = {
    "n": _workspace,
    "window": _window,
    "focus_window": _window,
    "app": lambda v, obs: _text(v, 200),
    "link": lambda v, obs: _text(v, 2000),
    "element": _element,
    "point": _point,
    "text": lambda v, obs: _text(v, MAX_TEXT),
    "direction": _one_of(DIRECTIONS),
    "amount": _ranged(1, MAX_SCROLL),
    "max_pages": _ranged(1, MAX_PAGES),
    "name": _one_of(SHORTCUT_NAMES),
    "template": _one_of(TEMPLATES),
    "path": lambda v, obs: _text(v, 500),
    "url": lambda v, obs: _text(v, 2000),
    "answer": lambda v, obs: _text(v, MAX_ANSWER),
    "question": lambda v, obs: _text(v, MAX_ANSWER),
    "replies": _replies,
}

# kind -> (required arguments, optional arguments, exactly one of these)
SPECS: dict[str, tuple[frozenset[str], frozenset[str], frozenset[str]]] = {
    LIST_WINDOWS: (frozenset(), frozenset(), frozenset()),
    OBSERVE: (frozenset(), frozenset(), frozenset()),
    SWITCH_WORKSPACE: (frozenset({"n"}), frozenset(), frozenset()),
    MOVE_WINDOW: (frozenset({"window", "n"}), frozenset(), frozenset()),
    FOCUS_WINDOW: (frozenset({"window"}), frozenset(), frozenset()),
    LAUNCH: (frozenset({"app"}), frozenset(), frozenset()),
    OPEN_LINK: (frozenset({"link"}), frozenset(), frozenset()),
    CLOSE_WINDOW: (frozenset({"window"}), frozenset(), frozenset()),
    CLICK: (frozenset(), frozenset(), frozenset({"element", "point"})),
    TYPE: (frozenset({"element", "text"}), frozenset(), frozenset()),
    SCROLL: (frozenset({"direction"}), frozenset({"amount"}), frozenset({"element", "point"})),
    READ_PAGE: (frozenset({"window"}), frozenset({"max_pages"}), frozenset()),
    SHORTCUT: (frozenset({"name"}), frozenset(), frozenset()),
    RUN_TEMPLATE: (frozenset({"template", "path"}), frozenset({"url"}), frozenset()),
    FINISH: (frozenset({"answer"}), frozenset({"focus_window"}), frozenset()),
    ASK_USER: (frozenset({"question", "replies"}), frozenset(), frozenset()),
}


def action_problem(action: object, obs: Observation | None) -> str | None:
    """Why this action's shape is refused, or None. `obs` is the last observation Clicky made."""
    if not isinstance(action, Action):
        return "not an action"
    kind = action.kind
    if kind in REFUSED_KINDS:
        return f"{kind} is not allowed"
    if kind not in SPECS:
        return f"unknown kind {kind!r}"
    if not isinstance(action.args, dict):
        return "arguments must be a mapping"
    if not all(isinstance(s, str) for s in (action.label, action.does, action.why, action.tag)):
        return "label, does, why and tag must be text"
    if action.safe is not None and not isinstance(action.safe, bool):
        return "safe must be true, false or missing"
    required, optional, one_of = SPECS[kind]
    given = set(action.args)
    extra = given - required - optional - one_of
    if extra:
        return f"{kind}: unknown argument {min(extra)!r}"
    missing = required - given
    if missing:
        return f"{kind}: missing argument {min(missing)!r}"
    if one_of and len(given & one_of) != 1:
        return f"{kind}: needs exactly one of " + ", ".join(sorted(one_of))
    for name in sorted(given):
        why = _CHECKS[name](action.args[name], obs)
        if why:
            return f"{kind}: {name} {why}"
    if kind == RUN_TEMPLATE and (action.args["template"] == GIT_CLONE) != ("url" in given):
        return f"{kind}: git_clone needs a url and mkdir takes none"
    return None


def batch_problem(actions: object, obs: Observation | None) -> str | None:
    """Why this batch (one model answer) is refused, or None: 1 to 3 well-shaped actions, a finish
    or ask_user alone, never acting and typing together."""
    if not isinstance(actions, (list, tuple)) or not actions:
        return "a batch needs at least one action"
    if len(actions) > MAX_BATCH:
        return f"a batch holds at most {MAX_BATCH} actions"
    for i, action in enumerate(actions, 1):
        why = action_problem(action, obs)
        if why:
            return f"action {i}: {why}"
    kinds = {a.kind for a in actions}
    if kinds & set(END_KINDS) and len(actions) > 1:
        return "finish and ask_user come alone"
    if kinds & ACTING_KINDS and kinds & TYPING_KINDS:
        return "a batch never mixes acting with typing"
    return None


class Hands:
    """What the brain calls. The real one (runner.py, H4 on) touches the desktop; this base only
    fixes the surface, so the loop and its fakes are written against it."""

    async def observe(self) -> Observation:
        raise NotImplementedError

    async def run(self, actions: list[Action]) -> list[Result]:
        raise NotImplementedError
