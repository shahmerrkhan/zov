"""How long the user has left the keyboard and mouse alone (X11's screen-saver extension).

Read only: nothing is grabbed and no input is watched. Used before a background task types
its result, so Clicky never moves focus while the user is typing or clicking.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

AWAY_S = 60.0  # this long without a key or the pointer: the user isn't there

_display = None  # opened once, on first use


def idle_seconds() -> float | None:
    """Seconds since the last key press or pointer move; None when X can't say."""
    global _display
    try:
        from Xlib import display
        from Xlib.ext import screensaver  # noqa: F401 - registers the extension's requests

        if _display is None:
            _display = display.Display()
        info = _display.screen().root.screensaver_query_info()
        return max(0.0, info.idle / 1000.0)
    except Exception as exc:  # noqa: BLE001 - no idle time: the caller treats the user as busy
        logger.debug("idle time can't be read: %s", exc.__class__.__name__)
        _display = None
        return None


def screen_locked() -> bool | None:
    """Is the screen locked, or another session in front (some lockers switch to one)? None when it can't
    be told. Asked of X, and of the system's login service, which knows about lockers that X doesn't."""
    try:
        from Xlib import display
        from Xlib.ext import screensaver

        connection = display.Display()
        try:
            if connection.screen().root.screensaver_query_info().state == screensaver.StateOn:
                return True
        finally:
            connection.close()
        session = _login_session()
        return None if session is None else bool(session["LockedHint"]) or not session["Active"]
    except Exception as exc:  # noqa: BLE001 - can't tell: the caller treats the user as away
        logger.debug("the lock state can't be read: %s", exc.__class__.__name__)
        return None


def _login_session() -> dict | None:
    """What logind says about this login session, read only; None when it doesn't answer."""
    from PyQt6.QtDBus import QDBusConnection, QDBusMessage

    question = QDBusMessage.createMethodCall("org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                                             "org.freedesktop.DBus.Properties", "GetAll")
    question.setArguments(["org.freedesktop.login1.Session"])
    reply = QDBusConnection.systemBus().call(question, timeout=500)
    if reply.type() != QDBusMessage.MessageType.ReplyMessage or not reply.arguments():
        return None
    return reply.arguments()[0]


def is_away() -> bool:
    """Has the user left: idle for AWAY_S, or the screen locked? Anything that can't be read counts as away."""
    idle = idle_seconds()
    return idle is None or idle >= AWAY_S or screen_locked() is not False
