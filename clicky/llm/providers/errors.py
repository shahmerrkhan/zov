"""What the door refuses before any byte leaves (plan-providers step 2). Each is a `gate.Refused`, so every
place that already handles a refused request handles these too. No request text goes into a message."""

from __future__ import annotations

from ...privacy import gate


class ProviderRefused(gate.Refused):
    """The door would not hand this request to this provider: nothing was sent."""


class UndeclaredProvider(ProviderRefused):
    """The client's class doesn't declare that it checks the door's seal (CHECKS_SEAL)."""


class UnknownProvider(ProviderRefused):
    """No provider with that name is behind the door (or the name is taken twice or reserved)."""


class ImagesNotAllowed(ProviderRefused):
    """The request holds an image and the provider isn't declared image-capable (TAKES_IMAGES)."""
