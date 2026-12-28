"""C8 browser bridge tests (fake player, no browser)."""

from __future__ import annotations

import http.client
import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from clew.bridge import BridgeServer
from clew.playback import Player
from fakes_playback import FakeHost

# --------------------------------------------------------------------- real Player

AUTH = {"Authorization": "Bearer t0k"}


class FakePlayer:
    def __init__(self) -> None:
        self.index = 0
        self.callbacks: list[Callable[[], None]] = []

    def state(self) -> dict[str, object]:
        return {"scenarios": ["a"], "index": self.index, "status": "idle"}

    # API-002: the helper hides this lookup from callers.
    def command(self, cmd: dict[str, object]) -> dict[str, object]:  # colint: ignore[API-002]
        if cmd["op"] == "boom":
            raise RuntimeError("bad")

        if cmd["op"] == "next":
            self.index += 1

            for cb in self.callbacks:
                cb()

        return {"ok": True, "state": self.state()}

    def subscribe(self, cb: Callable[[], None]) -> None:
        self.callbacks.append(cb)


@pytest.fixture
def bridge(tmp_path: Path) -> Iterator[BridgeServer]:
    (tmp_path / "index.html").write_text("<p>hi</p>")

    with BridgeServer(FakePlayer(), token="t0k", static_dir=tmp_path) as server:
        yield server


def _req(
    b: BridgeServer,
    method: str,
    path: str,
    body: object = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=5)
    data = json.dumps(body) if body is not None else None
    conn.request(method, path, body=data, headers=headers or {})
    resp = conn.getresponse()
    out = resp.read()
    conn.close()

    return resp.status, out


def test_random_port_and_localhost(bridge: BridgeServer) -> None:
    """Bind the bridge to a local address and let the OS choose an available port."""
    assert bridge.port > 0
    assert bridge.url.startswith("http://127.0.0.1:")


def test_auth_required(bridge: BridgeServer) -> None:
    """Require authorization before exposing player controls."""
    assert 401 == _req(bridge, "GET", "/state")[0]
    assert 401 == _req(bridge, "POST", "/command", {"op": "next"})[0]
    assert 401 == _req(bridge, "GET", "/state?token=wrong")[0]


def test_state_and_command(bridge: BridgeServer) -> None:
    """Reflect an issued command in the state returned by the bridge."""
    status, body = _req(bridge, "GET", "/state?token=t0k")
    assert status == 200 and json.loads(body)["index"] == 0
    auth = {"Authorization": "Bearer t0k"}
    status, body = _req(bridge, "POST", "/command", {"op": "next"}, auth)
    assert (
        status == 200
        and json.loads(body)["state"]["index"] == 1
        and json.loads(body)["result"]["ok"]
    )


def test_bad_commands(bridge: BridgeServer) -> None:
    """Reject invalid bridge commands without disrupting playback."""
    auth = {"Authorization": "Bearer t0k"}
    assert 400 == _req(bridge, "POST", "/command", [1], auth)[0]
    assert 400 == _req(bridge, "POST", "/command", {"x": 1}, auth)[0]
    status, body = _req(bridge, "POST", "/command", {"op": "boom"}, auth)
    assert status == 500 and json.loads(body)["error"] == "bad"


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_events_stream(bridge: BridgeServer) -> None:
    """Stream player events to connected observers."""
    conn = http.client.HTTPConnection("127.0.0.1", bridge.port, timeout=5)
    conn.request("GET", "/events?token=t0k")
    resp = conn.getresponse()
    assert 200 == resp.status
    assert "text/event-stream" == resp.getheader("Content-Type")
    assert 0 == json.loads(resp.fp.readline().decode()[6:])["index"]
    resp.fp.readline()
    _req(bridge, "POST", "/command", {"op": "next"}, {"Authorization": "Bearer t0k"})
    assert 1 == json.loads(resp.fp.readline().decode()[6:])["index"]
    conn.close()


def test_static_and_traversal(bridge: BridgeServer) -> None:
    """Serve bundled assets while blocking paths outside the static directory."""
    assert b"<p>hi</p>" == _req(bridge, "GET", "/")[1]
    assert 404 == _req(bridge, "GET", "/../pyproject.toml")[0]


def test_cors_only_for_allowed_origin(tmp_path: Path) -> None:
    """Limit cross-origin access to the explicitly allowed origin."""
    with BridgeServer(FakePlayer(), token="x", allowed_origins=("http://app",)) as b:
        conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=5)
        conn.request("OPTIONS", "/command", headers={"Origin": "http://app"})
        assert "http://app" == conn.getresponse().getheader("Access-Control-Allow-Origin")
        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=5)
        conn.request("OPTIONS", "/command", headers={"Origin": "http://evil"})
        assert conn.getresponse().getheader("Access-Control-Allow-Origin") is None
        conn.close()


def _cmd(b: BridgeServer, cmd: dict[str, object]) -> dict[str, object]:
    status, body = _req(b, "POST", "/command", cmd, AUTH)
    assert 200 == status
    state: dict[str, object] = json.loads(body)["state"]

    return state


def _wait(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout

    while time.monotonic() < end:
        if predicate():
            return True

        time.sleep(0.02)

    return False


def test_real_player_command_round_trip() -> None:
    """Verify that a bridge command changes the real player."""
    with BridgeServer(Player(FakeHost()), token="t0k") as b:
        assert "ready" == _cmd(b, {"op": "load", "name": "demo"})["status"]
        state = _cmd(b, {"op": "start"})
        assert "playing" == state["status"]
        state = _cmd(b, {"op": "next"})
        assert 2 == state["index"]  # start ran step 1, next ran step 2
        assert json.loads(_req(b, "GET", "/state?token=t0k")[1]) == state


def test_real_player_subscribe_push() -> None:
    """Push real player updates to subscribed clients."""
    player = Player(FakeHost())

    with BridgeServer(player, token="t0k") as b:
        conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=5)
        conn.request("GET", "/events?token=t0k")
        resp = conn.getresponse()
        fp = resp.fp
        assert json.loads(fp.readline().decode()[6:])["scenario"] is None
        fp.readline()
        player.command({"op": "load", "name": "demo"})  # direct, not via HTTP
        assert "demo" == json.loads(fp.readline().decode()[6:])["scenario"]
        conn.close()


def test_tick_loop_drives_autoplay() -> None:
    """Advance automatic playback through scheduled ticks."""
    player = Player(FakeHost())

    with BridgeServer(player, token="t0k", tick_interval=0.01) as b:
        _cmd(b, {"op": "load", "name": "demo"})
        _cmd(b, {"op": "start"})
        _cmd(b, {"op": "autoplay", "on": True, "speed": 1000.0})
        assert _wait(lambda: json.loads(_req(b, "GET", "/state?token=t0k")[1])["status"] == "done")


def test_no_ticking_without_interval() -> None:
    """Leave playback under manual control when no timer is configured."""
    player = Player(FakeHost())

    with BridgeServer(player, token="t0k") as b:
        _cmd(b, {"op": "load", "name": "demo"})
        _cmd(b, {"op": "start"})
        _cmd(b, {"op": "autoplay", "on": True, "speed": 1000.0})
        time.sleep(0.3)
        assert "playing" == json.loads(_req(b, "GET", "/state?token=t0k")[1])["status"]


def test_tick_interval_validation() -> None:
    """Reject invalid tick intervals before scheduling playback."""
    with pytest.raises(ValueError):
        BridgeServer(FakePlayer(), tick_interval=0.1)  # no tick()

    with pytest.raises(ValueError):
        BridgeServer(Player(FakeHost()), tick_interval=0)
