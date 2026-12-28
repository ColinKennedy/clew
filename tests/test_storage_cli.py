from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from checks import present, record

if TYPE_CHECKING:
    from argparse import ArgumentParser, Namespace
    from pathlib import Path

import json
from types import SimpleNamespace

import pytest

from clew.cli import main
from clew.persistence import Conversation, SQLitePlanStore, StaleConversation
from clew.storage_cli import storage_main
from fakes import FakeDriver
from test_durable_plans import CHAT, durable_book, fresh


def test_plugin() -> None:
    """Forward provider flags and nested storage commands to their handler."""
    calls: list[tuple[str, str, bool]] = []

    def studio(parser: ArgumentParser) -> None:
        parser.add_argument("--profile")
        jobs = parser.add_subparsers().add_parser("jobs")
        inspect = jobs.add_subparsers().add_parser("inspect")
        inspect.add_argument("--job")
        inspect.add_argument("--json", action="store_true")

        def handle(args: Namespace) -> int:
            calls.append((args.profile, args.job, args.json))

            return 9

        inspect.set_defaults(handler=handle)

    providers: dict[str, Callable[[ArgumentParser], None]] = {"studio": studio}

    with pytest.raises(SystemExit):
        storage_main(["studio", "--help"], providers)

    assert not calls
    args = ["studio", "--profile", "local", "jobs", "inspect", "--job", "R-1234", "--json"]
    assert 9 == storage_main(args, providers)
    assert [("local", "R-1234", True)] == calls


# API-002: pytest passes the fixture.
def test_storage(  # colint: ignore[API-002]
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject invalid storage edits and protect private record contents."""
    path = str(tmp_path / "test.db")
    store = SQLitePlanStore(path)
    key = Conversation("user", "chat", "P")
    raw = json.dumps({"current": {"plan_id": "P"}, "password": "secret"})
    token = store.save(key, raw, None)

    with pytest.raises(ValueError):
        store.commit(key, token, {("steps?", "a"): b"abc"})

    with pytest.raises(StaleConversation):
        store.delete(key, "other")

    assert present(store.load(key)).token == token

    for action in ("inspect", "stats", "validate", "export"):
        extra = [] if action == "stats" else ["--plan", "P"]
        assert 0 == main(["storage", action, path, *extra])

    output = capsys.readouterr().out
    assert "secret" not in output and "redacted" in output
    assert present(store.load(key)).token == token
    store.delete(key, token)
    assert store.load(key) is None


def test_plugin_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate unavailable providers and enforce provider argument requirements."""
    def missing() -> None:
        raise ImportError("Install provider dependencies")

    def register(parser: ArgumentParser) -> None:
        parser.add_argument("--profile", required=True)
        parser.set_defaults(handler=lambda args: 0)

    monkeypatch.setattr(
        "clew.storage_cli.entry_points",
        lambda **_: [
            SimpleNamespace(name="missing", load=missing),
            SimpleNamespace(name="first", load=lambda: register),
        ],
    )
    assert 0 == storage_main(["second", "--profile", "local"], {"second": register})
    assert 0 == storage_main(["first", "--profile", "local"])

    with pytest.raises(SystemExit):
        storage_main(["first"], {"first": register})

    with pytest.raises(SystemExit):
        storage_main(["second"], {"second": register})

    with pytest.raises(SystemExit):
        storage_main(["missing"])


# API-002: pytest passes the fixture.
def test_scoped_desktop_inspection(  # colint: ignore[API-002]
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Limit desktop inspection to the selected storage scope."""
    path = tmp_path / "mixed.db"
    store = SQLitePlanStore(path)
    desktop = record(fresh(store).propose_plan("open project")["plan"])["id"]
    other = record(durable_book(store, FakeDriver()).propose("open project")["plan"])["id"]

    for offset, expected in enumerate((desktop, other)):
        assert (
            0 == storage_main(
                [
                    "inspect",
                    str(path),
                    "--owner",
                    CHAT.owner,
                    "--chat",
                    CHAT.chat,
                    "--limit",
                    "1",
                    "--offset",
                    str(offset),
                ]
            )
        )
        assert json.loads(capsys.readouterr().out)["id"] == expected


# API-002: pytest passes the fixture.
def test_provider_failure_does_not_print_credentials(  # colint: ignore[API-002]
    capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep credentials out of provider failure messages."""

    def fail(args: Namespace) -> None:
        raise RuntimeError("secret-token")

    with pytest.raises(SystemExit):
        storage_main(["test"], {"test": lambda parser: parser.set_defaults(handler=fail)})

    error = capsys.readouterr().err
    assert "RuntimeError" in error and "secret-token" not in error
