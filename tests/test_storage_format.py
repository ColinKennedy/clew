"""File compatibility and physical payload costs on the same logical records."""
from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, record

if TYPE_CHECKING:
    from pathlib import Path


import json
import zlib
from copy import deepcopy

import pytest

from clew import _records
from clew.persistence import TABLES, DamagedRecord, SQLitePlanStore
from test_durable_plans import CHAT, fresh
from test_repeat_guard import plan
from test_short_plan_auto_run import OPEN


def _legacy_store(path: Path) -> SQLitePlanStore:
    store = SQLitePlanStore(path)

    with store.connection() as db:
        db.execute("PRAGMA user_version=1")

    return SQLitePlanStore(path)


def _payload_size(store: SQLitePlanStore) -> int:
    with store.connection() as db:
        return sum(
            db.execute(f"SELECT coalesce(sum(length(payload)),0) FROM {table}").fetchone()[0]
            for table in TABLES
        )


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_migration_preserves_old_source_and_reduces_identical_payload(tmp_path: Path) -> None:
    """Keep the old database intact and shrink repeated payloads during migration."""
    old = _legacy_store(tmp_path / "old.db")
    fresh(old).session.start_plan(plan(*([OPEN] * 20)), auto_run=True)
    saved = old.load(CHAT)
    before = old.path.read_bytes()
    target = tmp_path / "new.db"
    assert 1 == SQLitePlanStore.migrate(old.path, target)
    assert old.path.read_bytes() == before
    current = SQLitePlanStore(target)
    assert current.load(CHAT) == saved
    assert _payload_size(current) < _payload_size(old)
    assert fresh(current).show_plan() == fresh(old).show_plan()

    with old.connection() as db:
        for (payload,) in db.execute("SELECT payload FROM events"):
            assert json.loads(zlib.decompress(payload))["operation"]


def test_partition_does_not_mutate_snapshots(tmp_path: Path) -> None:
    """Partition a snapshot without modifying the caller's data."""
    store = SQLitePlanStore(tmp_path / "plans.db")
    tools = fresh(store)
    tools.configure_auto_run(0)
    tools.propose_plan("open project")
    tools.revise_plan([])
    tools.approve_plan()
    checkpoint = present(store.load(CHAT)).read()
    record(checkpoint["current"])["host"]["views"] = {"view": {"notes": ["café"]}}
    original = deepcopy(checkpoint)
    rows = _records.partition(checkpoint)
    assert checkpoint == original
    assert json.loads(_records.join(rows)) == original


@pytest.mark.parametrize("extra", [False, True])
def test_reject_truncated_and_trailing_data(tmp_path: Path, extra: bool) -> None:
    """Reject incomplete records and unexpected bytes after a record."""
    store = SQLitePlanStore(tmp_path / "plans.db")
    store.save(CHAT, "{}", None)

    with store.connection() as db:
        payload, = db.execute("SELECT payload FROM plans").fetchone()
        db.execute("UPDATE plans SET payload=?", (payload + b"oops" if extra else payload[:-1],))

    with pytest.raises(DamagedRecord):
        store.load(CHAT)


def test_read_original_version_two_row(tmp_path: Path) -> None:
    """Read a row compressed with the original version 2 dictionary after reopening SQLite."""
    store = SQLitePlanStore(tmp_path / "plans.db")
    store.save(CHAT, "{}", None)
    payload = bytes.fromhex("787dbb814e18aba64e815e0b009ca71952")

    with store.connection() as db:
        db.execute("UPDATE plans SET payload=?", (payload,))

    rows = SQLitePlanStore(store.path).read_rows(CHAT, "plans")
    assert [
        b'{"operation":"verified","status":"active","progress":"ran","outputs":{}}'
    ] == list(rows.values())
