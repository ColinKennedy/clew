"""Provider policy and recovery without replay or in-place replacement."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, record

if TYPE_CHECKING:
    from pathlib import Path

    from clew.persistence import Conversation


import json
from dataclasses import replace

import pytest

from clew.persistence import DamagedRecord, RetentionStore, SQLitePlanStore
from clew.storage_cli import storage_main
from fakes import FakeDriver
from test_durable_plans import CHAT, Backend, durable_book, fresh


class HeldStore(Backend):
    """Store that refuses to delete anything."""

    def cleanup(self, key: Conversation, expected: str, *, apply: bool = False) -> dict[str, int]:
        """Report one held record, and refuse to apply the cleanup."""
        if apply:
            raise PermissionError("Retention hold")

        return {"held": 1}

    def delete(self, key: Conversation, expected: str) -> None:
        """Refuse to delete."""
        raise PermissionError("Retention hold")


def test_retention_is_an_explicit_provider_decision() -> None:
    """Honor a provider's retention hold for both cleanup and deletion."""
    store: RetentionStore = HeldStore()
    fresh(store).propose_plan("open project")
    previous = store.load(CHAT)
    assert {"held": 1} == store.cleanup(CHAT, present(previous).token)

    with pytest.raises(PermissionError):
        store.cleanup(CHAT, present(previous).token, apply=True)

    with pytest.raises(PermissionError):
        store.delete(CHAT, present(previous).token)

    assert store.load(CHAT) == previous


@pytest.mark.parametrize(
    "table",
    [
        "revision_steps",
        "plan_steps",
        "events",
        "execution_attempts",
        "view_snapshots",
        "summaries",
        "plans",
        "plan_revisions",
    ],
)
def test_recover_only_one_plan(tmp_path: Path, table: str) -> None:
    """Repair only the damaged workflow in a copy and preserve later unrelated work."""
    store = SQLitePlanStore(tmp_path / "live.db")
    driver = FakeDriver()
    book = durable_book(store, driver)
    pid = record(book.propose("open project")["plan"])["id"]
    key = replace(CHAT, slot=pid)
    original = store.load(key)
    backup, restored = tmp_path / "backup.db", tmp_path / "restored.db"
    SQLitePlanStore.migrate(store.path, backup)
    unrelated = record(book.propose("open project")["plan"])["id"]

    with store.connection() as db:
        count = db.execute(f"UPDATE {table} SET payload=? WHERE slot=?", (b"bad", pid)).rowcount

    damaged = store.path.read_bytes()
    assert store.recover(key, backup, restored) == count > 0
    assert store.path.read_bytes() == damaged
    copy = SQLitePlanStore(restored)
    assert present(copy.load(key)).read() == present(original).read()
    assert copy.version(key) != present(original).token
    assert copy.version(replace(CHAT, slot=unrelated)) == book.versions()[unrelated]
    assert present(durable_book(copy, driver).open(pid).session.state).attempts
    assert 2 == len(driver.executed)


def test_stale_backup_cannot_erase_a_later_decision(tmp_path: Path) -> None:
    """Reject a backup that predates the current decision."""
    store = SQLitePlanStore(tmp_path / "live.db")
    tools = fresh(store)
    tools.propose_plan("open project")
    backup, target = tmp_path / "backup.db", tmp_path / "restored.db"
    SQLitePlanStore.migrate(store.path, backup)
    tools.continue_at_step(1)

    with pytest.raises(ValueError, match="exact version"):
        store.recover(CHAT, backup, target)

    assert not target.exists()

    with pytest.raises(FileExistsError):
        store.recover(CHAT, backup, store.path)

    assert record(fresh(store).show_plan()["plan"])["question"]


def test_restore_missing_receipt_via_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Restore missing receipt evidence into a separate file through the CLI."""
    store = SQLitePlanStore(tmp_path / "live.db")
    fresh(store).propose_plan("open project")
    backup, target = tmp_path / "backup.db", tmp_path / "restored.db"
    SQLitePlanStore.migrate(store.path, backup)

    with store.connection() as db:
        count = db.execute("DELETE FROM execution_attempts").rowcount

    with pytest.raises(DamagedRecord):
        store.load(CHAT)

    assert (
        0 == storage_main(
            [
                "recover",
                str(store.path),
                "--backup",
                str(backup),
                "--to",
                str(target),
                "--owner",
                CHAT.owner,
                "--chat",
                CHAT.chat,
            ]
        )
    )
    assert json.loads(capsys.readouterr().out)["repaired"] == count > 0
    assert present(fresh(SQLitePlanStore(target)).session.state).attempts
