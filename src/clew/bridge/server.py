"""Small localhost bridge between a playback ``Player`` and browser overlays.

Protocol (stdlib only, JSON bodies):

- ``POST /command``: body is a player command dict. Response is
  ``{"result": <player result>, "state": <player state after the command>}``.
- ``GET /state``: current player state.
- ``GET /events``: Server-Sent Events. Each ``data:`` line is a full state JSON. The current
  state is sent on connect, then again on every change.
- ``GET /``, other paths: static files from ``static_dir`` when configured.

Every ``/command``, ``/state`` and ``/events`` request needs the token, either as
``Authorization: Bearer <token>`` or ``?token=<token>`` (EventSource cannot set headers).
The server binds to 127.0.0.1 only. CORS is limited to ``allowed_origins``.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import queue
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, urlparse

from clew.telemetry import span

__all__ = ["BridgeServer", "PlayerLike", "TickablePlayer", "serve"]

_FALLBACK_SUBSCRIBE_NAMES = ("on_state_changed", "set_state_callback", "add_listener")
_POLL_SECONDS = 0.25
_KEEPALIVE_SECONDS = 15.0


class PlayerLike(Protocol):
    """The slice of ``Player`` the bridge needs.

    Optional extras, found by name: ``subscribe(callback)`` (``Player.subscribe``; a few other
    listener-registering names are also tried, otherwise the bridge polls ``state()``) and
    ``tick(dt)`` (required only when ``tick_interval`` is set; see ``TickablePlayer``).
    """

    def command(self, cmd: dict[str, object]) -> Mapping[str, object]:
        """Run one playback command and return the reply."""

    def state(self) -> Mapping[str, object]:
        """Return the player's current state."""


class TickablePlayer(PlayerLike, Protocol):
    """A ``PlayerLike`` with a host-driven clock, like ``Player.tick(dt)``."""

    def tick(self, dt: float) -> None:
        """Advance the player's clock by ``dt`` seconds."""


class _Hub:
    """Fan-out of state snapshots to SSE subscribers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: list[queue.Queue[str]] = []
        self._last = ""

    def add(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue()

        with self._lock:
            self._subs.append(q)

        return q

    def remove(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, state: Mapping[str, object]) -> None:
        payload = json.dumps(state, sort_keys=True)

        with self._lock:
            if payload == self._last:
                return

            self._last = payload

            for q in self._subs:
                q.put(payload)


class BridgeServer:
    """Serve ``player`` to browsers on 127.0.0.1.

    ``port=0`` picks a random free port. Use as a context manager or call ``start``/``stop``.

    ``tick_interval`` (seconds) starts a background thread that calls ``player.tick(dt)`` with
    the real elapsed time, so autoplay and animations advance in a browser. All player access
    (commands, state reads, ticks) is serialized by one lock, as a ``Player`` is not thread-safe.
    """

    def __init__(
        self,
        player: PlayerLike,
        *,
        port: int = 0,
        token: str | None = None,
        static_dir: Path | None = None,
        allowed_origins: tuple[str, ...] = (),
        tick_interval: float | None = None,
    ) -> None:
        """Set up the server without serving. The class docstring covers arguments."""
        if tick_interval is not None:  # colint: ignore[API-006] - zero differs from None
            if tick_interval <= 0:
                raise ValueError("tick_interval must be > 0")

            if not callable(getattr(player, "tick", None)):
                raise ValueError("tick_interval needs a player with a tick(dt) method")

        self._player = player
        self._tick_interval = tick_interval
        self.token = token if token is not None else secrets.token_urlsafe(16)
        self._static = static_dir
        self._origins = allowed_origins
        self._hub = _Hub()
        self._stop = threading.Event()
        self._player_lock = threading.RLock()  # reentrant: subscribe callbacks run under it
        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self._httpd.daemon_threads = True  # noqa: DC05 - stdlib http.server hook, called by the server
        self._thread: threading.Thread | None = None
        self._poller: threading.Thread | None = None
        self._ticker: threading.Thread | None = None

    @property
    def port(self) -> int:
        """The port the server is bound to."""
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:  # noqa: DC08 - used by web/demo/serve.py
        """The local address of the server."""
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        """Publish the current state and start the background threads."""
        self.publish()

        if not self._subscribe():
            self._poller = threading.Thread(target=self._poll, daemon=True)
            self._poller.start()

        if self._tick_interval is not None:
            self._ticker = threading.Thread(target=self._tick_loop, daemon=True)
            self._ticker.start()

        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Shut the server down and wait for its threads."""
        self._stop.set()
        self._httpd.shutdown()
        self._httpd.server_close()

        if self._thread:
            self._thread.join(timeout=5)

        if self._poller:
            self._poller.join(timeout=5)

        if self._ticker:
            self._ticker.join(timeout=5)

    def __enter__(self) -> BridgeServer:
        """Start the server and return it."""
        self.start()

        return self

    def __exit__(self, *exc: object) -> None:
        """Stop the server."""
        self.stop()

    def publish(self) -> None:
        """Push the player's current state to all event streams."""
        self._hub.publish(self._state())

    def _state(self) -> Mapping[str, object]:
        with self._player_lock:
            return self._player.state()

    def _command(self, cmd: dict[str, object]) -> tuple[Mapping[str, object], Mapping[str, object]]:
        with self._player_lock:
            result = self._player.command(cmd)

            return result, self._player.state()

    def _subscribe(self) -> bool:
        def callback(*_args: object, **_kwargs: object) -> None:
            self.publish()

        # ``Player.subscribe`` first; then duck-typed alternatives for other players.
        for name in ("subscribe", *_FALLBACK_SUBSCRIBE_NAMES):
            sub: Callable[[Callable[[], None]], object] | None = getattr(self._player, name, None)

            if callable(sub):
                sub(callback)

                return True

        return False

    def _tick_loop(self) -> None:
        if self._tick_interval is None:
            raise RuntimeError("The tick loop needs a tick interval.")

        tick: Callable[[float], None] = getattr(self._player, "tick")  # noqa: B009
        last = time.monotonic()

        while not self._stop.wait(self._tick_interval):
            now = time.monotonic()
            dt, last = now - last, now

            try:
                with self._player_lock:
                    tick(dt)

                self.publish()
            except Exception:  # a failing tick must not kill autoplay for good
                continue

    def _poll(self) -> None:
        while not self._stop.wait(_POLL_SECONDS):
            self.publish()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # noqa: DC06 - stdlib http.server hook, called by the server

            def log_message(self, format: str, *args: object) -> None:  # noqa: DC04 - stdlib http.server hook, called by the server
                return

            def _cors(self) -> None:
                origin = self.headers.get("Origin")

                if origin and origin in bridge._origins:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                    self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

            def _json(self, code: int, body: Mapping[str, object]) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self._cors()
                self.end_headers()
                self.wfile.write(data)

            def _supplied_token(self) -> str:
                """Read the token from the bearer header, else from the query string."""
                auth = self.headers.get("Authorization", "")

                if auth.startswith("Bearer "):
                    return auth[7:]

                query = parse_qs(urlparse(self.path).query)

                return query.get("token", [""])[0]

            def _authorized(self) -> bool:
                supplied = self._supplied_token()

                return hmac.compare_digest(supplied.encode(), bridge.token.encode())

            def do_OPTIONS(self) -> None:  # noqa: DC04 - stdlib http.server hook, called by the server
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self._cors()
                self.end_headers()

            def do_POST(self) -> None:  # noqa: DC04 - stdlib http.server hook, called by the server
                if urlparse(self.path).path != "/command":
                    self._json(404, {"error": "not found"})

                    return

                if not self._authorized():
                    self._json(401, {"error": "unauthorized"})

                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))  # noqa: DC01 - read on the next line
                    cmd = json.loads(self.rfile.read(length) or b"null")
                except (ValueError, json.JSONDecodeError):
                    self._json(400, {"error": "invalid json"})

                    return

                if not isinstance(cmd, dict) or not isinstance(cmd.get("op"), str):
                    self._json(400, {"error": "command must be an object with an 'op'"})

                    return

                try:
                    with span("clew.bridge.command", clew_bridge_op=cmd["op"]):
                        result, state = bridge._command(cmd)
                except Exception as exc:
                    self._json(500, {"error": str(exc)})

                    return

                bridge._hub.publish(state)
                self._json(200, {"result": result, "state": state})

            def do_GET(self) -> None:  # noqa: DC04 - stdlib http.server hook, called by the server
                path = urlparse(self.path).path

                if path == "/state":
                    if not self._authorized():
                        self._json(401, {"error": "unauthorized"})

                        return

                    self._json(200, bridge._state())
                elif path == "/events":
                    if not self._authorized():
                        self._json(401, {"error": "unauthorized"})

                        return

                    self._events()
                else:
                    self._static(path)

            def _events(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self._cors()
                self.end_headers()
                self.close_connection = True  # noqa: DC05 - stdlib http.server hook, called by the server
                q = bridge._hub.add()

                try:
                    first = json.dumps(bridge._state(), sort_keys=True)
                    self.wfile.write(f"data: {first}\n\n".encode())
                    self.wfile.flush()

                    while not bridge._stop.is_set():
                        try:
                            msg = q.get(timeout=_KEEPALIVE_SECONDS)
                            self.wfile.write(f"data: {msg}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")

                        self.wfile.flush()
                except OSError:
                    # NOTE: The client closed the stream, so there is nothing left to send.
                    pass
                finally:
                    bridge._hub.remove(q)

            def _static(self, path: str) -> None:
                root = bridge._static

                if root is None:
                    self._json(404, {"error": "not found"})

                    return

                rel = path.lstrip("/") or "index.html"
                target = (root / rel).resolve()

                if not target.is_relative_to(root.resolve()) or not target.is_file():
                    self._json(404, {"error": "not found"})

                    return

                with span("clew.bridge.static", clew_path=target.as_posix()):
                    data = target.read_bytes()

                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def serve(
    player: PlayerLike,
    *,
    port: int = 0,
    token: str | None = None,
    static_dir: Path | None = None,
    tick_interval: float | None = None,
) -> BridgeServer:
    """Create and start a ``BridgeServer``."""
    server = BridgeServer(
        player, port=port, token=token, static_dir=static_dir, tick_interval=tick_interval
    )
    server.start()

    return server
