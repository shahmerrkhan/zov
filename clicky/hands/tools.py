"""The hands' actions as plain JSON schemas, one per kind (plan-hands section 5).

A provider adapter turns TOOLS into its own tool format; from_tool_call turns a reply back into an
Action, which api.action_problem then checks. The schemas tell the model what to send; the checks in
api.py and the guard decide, so a loose provider never widens what runs.

Workspaces are 0-based here (the observation names each one 1-based next to its number, S14).
"""

from __future__ import annotations

from typing import Any

from . import api

_COMMON = {
    "label": {"type": "string", "description": "The name of what you act on, as shown."},
    "does": {"type": "string", "description": "What this action will do, in a few words."},
    "safe": {"type": "boolean", "description": "Your own view; it is logged and never decides."},
    "why": {"type": "string", "description": "Why this step, in a few words."},
}
_WORKSPACE = {"type": "integer", "minimum": 0, "description": "Workspace number, 0-based."}
_WINDOW = {"type": "integer", "description": "A window id from the last observation."}
_ELEMENT = {"type": "integer", "description": "A number drawn in the last observation."}
_POINT = {
    "type": "object",
    "description": "A spot on a screen, 0-1000 each way; only where nothing is numbered.",
    "properties": {
        "screen": {"type": "integer", "minimum": 0},
        "x": {"type": "integer", "minimum": 0, "maximum": api.POINT_MAX},
        "y": {"type": "integer", "minimum": 0, "maximum": api.POINT_MAX},
    },
    "required": ["screen", "x", "y"],
    "additionalProperties": False,
}


def _tool(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    properties = dict(props)
    if name not in api.END_KINDS:
        properties.update(_COMMON)
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


TOOLS: list[dict[str, Any]] = [
    _tool(api.LIST_WINDOWS, "List the open windows with their workspaces.", {}, []),
    _tool(api.OBSERVE, "Look again: the active window, its numbered elements and a marked screenshot.", {}, []),
    _tool(api.SWITCH_WORKSPACE, "Switch to a workspace.", {"n": _WORKSPACE}, ["n"]),
    _tool(api.MOVE_WINDOW, "Move a window to a workspace.", {"window": _WINDOW, "n": _WORKSPACE},
          ["window", "n"]),
    _tool(api.FOCUS_WINDOW, "Bring a window to the front.", {"window": _WINDOW}, ["window"]),
    _tool(api.LAUNCH, "Start an installed app by its name.", {"app": {"type": "string"}}, ["app"]),
    _tool(api.OPEN_LINK, "Open a link from the table, or an https URL written in the request.",
          {"link": {"type": "string"}}, ["link"]),
    _tool(api.CLOSE_WINDOW, "Close a window Clicky opened in this task.", {"window": _WINDOW}, ["window"]),
    _tool(api.CLICK, "Click a button, link, tab, menu item or list row: give exactly one of element "
          "or point.", {"element": _ELEMENT, "point": _POINT}, []),
    _tool(api.TYPE, "Type one line of text into an editable box. Never a line break.",
          {"element": _ELEMENT, "text": {"type": "string", "maxLength": api.MAX_TEXT}},
          ["element", "text"]),
    _tool(api.SCROLL, "Scroll at an element or a point: give exactly one of them.",
          {"element": _ELEMENT, "point": _POINT,
           "direction": {"type": "string", "enum": list(api.DIRECTIONS)},
           "amount": {"type": "integer", "minimum": 1, "maximum": api.MAX_SCROLL}},
          ["direction"]),
    _tool(api.READ_PAGE, "Read a long page or document in a window.",
          {"window": _WINDOW, "max_pages": {"type": "integer", "minimum": 1, "maximum": api.MAX_PAGES}},
          ["window"]),
    _tool(api.SHORTCUT, "Press a listed browser shortcut.",
          {"name": {"type": "string", "enum": list(api.SHORTCUT_NAMES)}}, ["name"]),
    _tool(api.RUN_TEMPLATE, "Make a folder or clone an https repo under the projects folder, after "
          "the user presses Run. git_clone needs url; mkdir takes none.",
          {"template": {"type": "string", "enum": list(api.TEMPLATES)},
           "path": {"type": "string"}, "url": {"type": "string"}},
          ["template", "path"]),
    _tool(api.FINISH, "End the task with an answer for the user.",
          {"answer": {"type": "string", "maxLength": api.MAX_ANSWER}, "focus_window": _WINDOW},
          ["answer"]),
    _tool(api.ASK_USER, "Ask the user a question with short replies to choose from.",
          {"question": {"type": "string", "maxLength": api.MAX_ANSWER},
           "replies": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                       "maxItems": api.MAX_REPLIES}},
          ["question", "replies"]),
]
TOOL_NAMES = tuple(t["name"] for t in TOOLS)


def from_tool_call(name: object, arguments: object, tag: str = "") -> api.Action:
    """One tool call from the model -> an Action. Nothing is checked here: api.action_problem does
    that, so whatever comes in is passed on as it is (a bad point stays bad, and is refused there)."""
    kind = name if isinstance(name, str) else repr(name)
    if not isinstance(arguments, dict):
        return api.Action(kind, arguments, tag=tag)  # type: ignore[arg-type]
    args = dict(arguments)
    common = {k: args.pop(k) for k in list(args) if k in _COMMON and kind not in api.END_KINDS}
    p = args.get("point")
    if isinstance(p, dict) and set(p) == {"screen", "x", "y"}:
        args["point"] = api.Point(p["screen"], p["x"], p["y"])
    return api.Action(
        kind, args,
        label=common.get("label", ""), does=common.get("does", ""),
        safe=common.get("safe"), why=common.get("why", ""), tag=tag,
    )
