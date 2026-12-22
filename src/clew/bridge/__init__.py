"""Browser bridge: exposes a playback ``Player`` over local HTTP + Server-Sent Events."""

from clew.bridge.server import BridgeServer, PlayerLike, TickablePlayer, serve

__all__ = ["BridgeServer", "PlayerLike", "TickablePlayer", "serve"]
