"""Toolkit-independent interactive scenario playback (PLAN.md C8).

``Player`` runs scenarios against a ``HostPlugin``. ``OverlayController`` is the base for a playback
widget: bring your own widget in any toolkit and drive it from the controller's actions and view.
"""

from clew.playback.controller import CUE_COLORS, Cue, OverlayController, OverlayView, StepRow
from clew.playback.host import (
    ActionAnimator,
    AnimationHandle,
    Checkpoint,
    HostPlugin,
    SettlingHost,
)
from clew.playback.player import Player

__all__ = [
    "CUE_COLORS",
    "ActionAnimator",
    "AnimationHandle",
    "Checkpoint",
    "Cue",
    "HostPlugin",
    "OverlayController",
    "OverlayView",
    "Player",
    "SettlingHost",
    "StepRow",
]
