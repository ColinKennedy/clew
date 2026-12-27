"""Read and save plan records through the store supplied by the host.

The host chooses the backend and handles any sign-in and access checks.
ClewKit uses the supplied keys to locate records. No login is required.
"""

from __future__ import annotations

import json
import sqlite3
import zlib
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from clew.telemetry import state_change, traced

__all__ = [
    "TABLES",
    "Conversation",
    "HostState",
    "PlanStore",
    "Row",
    "RowStore",
    "SQLitePlanStore",
    "SavedConversation",
    "StaleConversation",
]


@dataclass(frozen=True)
class Conversation:
    """Host-defined storage keys. The owner groups chats and is never a credential."""

    owner: str
    chat: str
    slot: str = ""

    def __post_init__(self) -> None:
        if not self.owner.strip() or not self.chat.strip():
            raise ValueError("An owner and conversation ID are required.")


@dataclass(frozen=True)
class SavedConversation:
    """The token changes on every write, even after deletion and recreation."""

    token: str
    document: str

    def read(self) -> dict[str, object]:
        """Return a fresh JSON tree for inspection without creating a session or driver."""
        data = json.loads(self.document)
        if not isinstance(data, dict):
            raise ValueError("Expected a conversation object.")
        return data


class StaleConversation(RuntimeError):
    """Another process updated the conversation. Reopen before acting again."""


class HostState(Protocol):
    """Return a JSON-compatible snapshot or durable references owned by the host."""

    def capture(self) -> dict[str, object]: ...
    def reopen(self, data: dict[str, object]) -> None: ...  # noqa: DC04


class PlanStore(Protocol):
    """Implement compare-and-swap atomically at the backend, including for a new chat."""

    def load(self, key: Conversation) -> SavedConversation | None: ...
    def save(self, key: Conversation, document: str, expected: str | None) -> str:
        """Create only when expected is None. Return a new token or raise StaleConversation."""
        ...

    def list_slots(self, key: Conversation, offset: int, limit: int) -> tuple[str, ...]: ...
    def list_chats(self, owner: str) -> tuple[str, ...]: ...  # noqa: DC04
    def delete(self, key: Conversation, expected: str) -> None: ...  # noqa: DC04


TABLES = (
    "plans",
    "plan_revisions",
    "plan_steps",
    "revision_steps",
    "execution_attempts",
    "questions",
    "waits",
    "events",
    "view_snapshots",
    "summaries",
    "operations",
)

Row = tuple[str, str]


class RowStore(Protocol):
    """Read partitions of one plan and atomically publish changed rows under a new token."""

    def read_rows(self, key: Conversation, table: str, prefix: str = "") -> dict[str, bytes]: ...  # noqa: DC04
    def commit(
        self, key: Conversation, expected: str | None, changes: Mapping[Row, bytes | None]
    ) -> str: ...


class SQLitePlanStore:
    """File-backed plans. One independently versioned slot per workflow in a chat."""

    @traced("clew.store.open")
    def __init__(self, path: Path | str, *, readonly: bool = False) -> None:
        if not str(path) or str(path) == ":memory:":
            raise ValueError("Choose a database file or omit the store for in-memory use.")
        self.path = Path(path).absolute()
        self.readonly = readonly
        if not readonly:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                return
            if (
                readonly
                or version
                or db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone()
            ):
                raise ValueError("Incompatible database. Back up and migrate it before use.")
            db.execute("""CREATE TABLE conversations (
                owner TEXT NOT NULL, chat TEXT NOT NULL, slot TEXT NOT NULL, token TEXT NOT NULL,
                PRIMARY KEY(owner, chat, slot))""")
            for table in TABLES:
                db.execute(f"""CREATE TABLE {table} (
                    owner TEXT NOT NULL, chat TEXT NOT NULL, slot TEXT NOT NULL,
                    name TEXT NOT NULL, payload BLOB NOT NULL,
                    PRIMARY KEY(owner, chat, slot, name),
                    FOREIGN KEY(owner, chat, slot) REFERENCES conversations ON DELETE CASCADE
                ) WITHOUT ROWID""")
            db.execute("PRAGMA user_version=1")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Keep related reads on a consistent snapshot and roll back incomplete writes."""
        url = self.path.as_uri() + ("?mode=ro" if self.readonly else "")
        with closing(sqlite3.connect(url, uri=True, timeout=10)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN")
            yield db

    @traced("clew.store.list")
    def list_chats(self, owner: str) -> tuple[str, ...]:  # noqa: DC04
        with self.connection() as db:
            return tuple(
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT chat FROM conversations WHERE owner=? ORDER BY chat", (owner,)
                )
            )

    @traced("clew.store.slots")
    def list_slots(self, key: Conversation, offset: int, limit: int) -> tuple[str, ...]:
        with self.connection() as db:
            return tuple(row[0] for row in db.execute(
                "SELECT slot FROM conversations WHERE owner=? AND chat=? AND slot!='' "
                "ORDER BY rowid LIMIT ? OFFSET ?", (key.owner, key.chat, limit, offset)
            ))

    @traced("clew.store.rows")
    def read_rows(self, key: Conversation, table: str, prefix: str = "") -> dict[str, bytes]:  # noqa: DC04
        if table not in TABLES:
            raise ValueError("Unknown record type.")
        with self.connection() as db:
            return {
                name: zlib.decompress(data)
                for name, data in db.execute(
                    f"SELECT name,payload FROM {table} WHERE owner=? AND chat=? AND slot=? "
                    "AND name>=? AND name<? ORDER BY name",
                    (key.owner, key.chat, key.slot, prefix, prefix + chr(0x10FFFF)),
                )
            }

    @traced("clew.store.commit")
    def commit(
        self, key: Conversation, expected: str | None, changes: Mapping[Row, bytes | None]
    ) -> str:
        token = uuid4().hex
        scope = (key.owner, key.chat, key.slot)
        with self.connection() as db:
            if expected is None:
                result = db.execute(
                    "INSERT OR IGNORE INTO conversations VALUES(?,?,?,?)", (*scope, token)
                )
            else:
                result = db.execute(
                    "UPDATE conversations SET token=? WHERE owner=? AND chat=? "
                    "AND slot=? AND token=?",
                    (token, *scope, expected),
                )
            if result.rowcount != 1:
                raise StaleConversation("Reopen the conversation before continuing.")
            for (table, name), data in changes.items():
                if table not in TABLES:
                    raise ValueError("Unknown record type.")
                if data is None:
                    db.execute(
                        f"DELETE FROM {table} WHERE owner=? AND chat=? AND slot=? AND name=?",
                        (*scope, name),
                    )
                else:
                    db.execute(
                        f"INSERT OR REPLACE INTO {table} VALUES(?,?,?,?,?)",
                        (*scope, name, zlib.compress(data, 3)),
                    )
        state_change("conversation.token", expected, token)
        return token

    @traced("clew.store.load")
    def load(self, key: Conversation) -> SavedConversation | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT token,payload FROM conversations JOIN plans USING(owner,chat,slot) "
                "WHERE owner=? AND chat=? AND slot=? AND name='current'",
                (key.owner, key.chat, key.slot),
            ).fetchone()
            if not row:
                return None
            return SavedConversation(row[0], zlib.decompress(row[1]).decode())

    @traced("clew.store.save")
    def save(self, key: Conversation, document: str, expected: str | None) -> str:
        return self.commit(key, expected, {("plans", "current"): document.encode()})

    @traced("clew.store.delete")
    def delete(self, key: Conversation, expected: str) -> None:  # noqa: DC04
        with self.connection() as db:
            result = db.execute(
                "DELETE FROM conversations WHERE owner=? AND chat=? AND slot=? AND token=?",
                (key.owner, key.chat, key.slot, expected),
            )
            if result.rowcount != 1:
                raise StaleConversation("Reopen before deleting.")
        state_change("conversation.token", expected, None)
