"""Qt overlay for the C8 player. Needs the optional extra: ``pip install clewkit[qtpy]``.

Usage (any Qt host, including QML apps backed by Qt)::

    from clew.overlay.qt import PlayerOverlay
    from clew.playback import Player

    overlay = PlayerOverlay(Player(my_host_plugin))
    overlay.show()
"""

from clew.overlay.qt.overlay import PlayerOverlay

__all__ = ["PlayerOverlay"]
