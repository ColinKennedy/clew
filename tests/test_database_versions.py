"""Exercise the SQLite format gates before a migration can create a destination."""

import json
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

import pytest

from clew.persistence import SQLitePlanStore


@pytest.mark.parametrize(
    ("version", "table"),
    [
        (0, "conversations"),
        (1, "clew_chats"),
        (2, "clew_chats"),
        (3, "conversations"),
        (1, "conversations"),
        (2, "conversations"),
    ],
)
def test_incomplete_or_wrong_format_is_rejected_before_copying(
    tmp_path: Path, version: int, table: str
) -> None:
    """Reject mismatched headers and missing row tables without touching either file."""
    source = tmp_path / "old.db"
    target = tmp_path / "copy.db"

    with closing(sqlite3.connect(source)) as db:
        db.execute(f"PRAGMA user_version={version}")
        db.execute(f"CREATE TABLE {table} (owner TEXT)")

    original = source.read_bytes()

    with pytest.raises(ValueError, match="database"):
        SQLitePlanStore.migrate(source, target)

    with pytest.raises(ValueError, match="database"):
        SQLitePlanStore(source)

    assert source.read_bytes() == original and not target.exists()


def test_empty_file_is_initializable_but_not_a_migration_source(tmp_path: Path) -> None:
    """Distinguish a new unversioned file from a prototype database with saved chats."""
    source = tmp_path / "empty.db"
    source.touch()

    with pytest.raises(ValueError, match="empty"):
        SQLitePlanStore.migrate(source, tmp_path / "copy.db")

    with pytest.raises(ValueError, match="Incompatible"):
        SQLitePlanStore(source, readonly=True)

    assert () == SQLitePlanStore(source).list_chats("owner")


@pytest.mark.parametrize(
    ("schema", "valid"),
    [(1, True), (True, False), (1.0, False), ("1", False), (2, False)],
    ids=["current", "bool", "float", "text", "future"],
)
def test_prototype_uses_its_separate_document_schema(
    tmp_path: Path, schema: object, valid: bool
) -> None:
    """Import the original chat table only when its compressed document has a known schema."""
    source = tmp_path / "prototype.db"
    target = tmp_path / "copy.db"
    payload = json.dumps({"schema": schema, "owner": "user", "chat": "review"}).encode()

    with closing(sqlite3.connect(source)) as db, db:
        db.execute("CREATE TABLE clew_chats(owner TEXT, chat TEXT, document BLOB)")
        db.execute("INSERT INTO clew_chats VALUES ('user','review',?)", (zlib.compress(payload),))

    if valid:
        assert 1 == SQLitePlanStore.migrate(source, target)
        assert ("review",) == SQLitePlanStore(target).list_chats("user")
    else:
        with pytest.raises(ValueError, match="legacy conversation"):
            SQLitePlanStore.migrate(source, target)

        assert not target.exists()
