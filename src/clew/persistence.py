"""Read and save plan records through the store supplied by the host.

The host chooses the backend and handles any sign-in and access checks.
ClewKit uses the supplied keys to locate records. No login is required.
"""

from __future__ import annotations

import json
import sqlite3
import zlib
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import IntEnum
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Protocol
from uuid import uuid4

from clew import _records
from clew.model import Fact
from clew.telemetry import state_change, traced

__all__ = [
    "TABLES",
    "Claimed",
    "Conversation",
    "DamagedRecord",
    "HostState",
    "PlanStore",
    "RetentionStore",
    "Row",
    "RowStore",
    "SQLitePlanStore",
    "SavedConversation",
    "StaleConversation",
]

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


@dataclass(frozen=True)
class Conversation:
    """Host-defined storage keys. The owner groups chats and is never a credential."""

    owner: str
    chat: str
    slot: str = ""

    def __post_init__(self) -> None:
        """Require a non-blank owner and conversation ID."""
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


class DamagedRecord(ValueError):
    """Show a scoped recovery message without putting the original contents into logs."""

    def __init__(self, table: str, name: str) -> None:
        """Name the damaged record by table and, for revision steps, step number."""
        self.table = table
        _, _, tail = name.rpartition(":")
        self.step = int(tail) if table == "revision_steps" and tail.isdigit() else None
        subject = f"step {self.step}" if self.step else "this plan"
        super().__init__(f"We couldn't recover {subject} because its saved data is damaged.")


class Claimed(RuntimeError):
    """Another branch reserved this occurrence. Check the previous attempt before retry."""

    def __init__(self, attempt_id: str) -> None:
        """Record which attempt already reserved the action."""
        super().__init__("Another branch already attempted this action.")
        self.attempt_id = attempt_id


class StaleConversation(RuntimeError):
    """Another process updated the conversation. Reopen before acting again."""


class HostState(Protocol):
    """Return a JSON-compatible snapshot or durable references owned by the host."""

    def capture(self) -> dict[str, object]:
        """Return a snapshot of the host's state."""

    def reopen(self, data: dict[str, object]) -> None:
        """Restore references from a captured snapshot."""
        ...  # noqa: DC04


class PlanStore(Protocol):
    """Implement compare-and-swap atomically at the backend, including for a new chat."""

    def load(self, key: Conversation) -> SavedConversation | None:
        """Return the saved conversation, or None."""

    def save(self, key: Conversation, document: str, expected: str | None) -> str:
        """Create only when expected is None. Return a new token or raise StaleConversation."""
        ...

    def list_slots(self, key: Conversation, offset: int, limit: int) -> tuple[str, ...]:
        """Return a page of the chat's workflow slot names."""

    def list_chats(self, owner: str) -> tuple[str, ...]:
        """Return the IDs of the owner's chats."""
        ...  # noqa: DC04

    def delete(self, key: Conversation, expected: str) -> None:
        """Delete a conversation if its token is still ``expected``."""
        ...  # noqa: DC04


class RetentionStore(PlanStore, Protocol):
    """Optional provider policy. Only host administrators request maintenance.

    Return provider-defined counts. Preview by default. Apply only against the
    expected version. A provider can refuse cleanup or deletion with PermissionError.
    """

    def cleanup(
        self, key: Conversation, expected: str, *, apply: bool = False
    ) -> dict[str, int]:
        """Count, and with ``apply`` remove, data that the provider's policy allows."""
        ...  # noqa: DC04


class RowStore(Protocol):
    """Read partitions of one plan and atomically publish changed rows under a new token."""

    def read_rows(self, key: Conversation, table: str, prefix: str = "") -> dict[str, bytes]:
        """Return the rows of one table whose names start with ``prefix``."""
        ...  # noqa: DC04

    def commit(
        self, key: Conversation, expected: str | None, changes: Iterable[tuple[Row, bytes | None]]
    ) -> str:
        """Publish the changed rows and return the new token. A None value deletes the row."""


class _DatabaseFormat(IntEnum):
    PROTOTYPE = 0
    ROWS = 1
    COMPRESSED_ROWS = 2

    def stores_rows(self) -> bool:
        return self in (self.ROWS, self.COMPRESSED_ROWS)

    def uses_legacy_compression(self) -> bool:
        return self is self.ROWS


class SQLitePlanStore:
    """File-backed plans. One independently versioned slot per workflow in a chat."""

    @traced("clew.store.open")
    def __init__(self, path: Path | str, *, readonly: bool = False) -> None:
        """Open the database, creating its folder unless ``readonly``."""
        if not str(path) or str(path) == ":memory:":
            raise ValueError("Choose a database file or omit the store for in-memory use.")

        self.path = Path(path).absolute()
        self.readonly = readonly
        self._lock = Lock()
        self._recent: dict[tuple[Conversation, str], dict[Row, bytes]] = {}

        if not readonly:
            self.path.parent.mkdir(parents=True, exist_ok=True)

        with self.connection() as db:
            version = _database_format(db)
            self._compress = _compress

            if version is not None and version.stores_rows():
                if version.uses_legacy_compression():
                    self._compress = _legacy_compress

                if not readonly:
                    db.execute("CREATE INDEX IF NOT EXISTS plan_order ON conversations(owner,chat)")
                    db.execute(
                        "CREATE INDEX IF NOT EXISTS wait_by_result ON waits(owner,chat,name,slot)"
                    )

                return

            if readonly or version is not None:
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

            db.execute("CREATE INDEX plan_order ON conversations(owner,chat)")
            db.execute("CREATE INDEX wait_by_result ON waits(owner,chat,name,slot)")
            _mark_current(db)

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
        """Return the IDs of the owner's chats, sorted."""
        with self.connection() as db:
            return tuple(
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT chat FROM conversations WHERE owner=? ORDER BY chat", (owner,)
                )
            )

    @traced("clew.store.versions")
    def versions(self, key: Conversation) -> dict[str, str]:
        """Return small invalidation tokens without opening any plan bodies."""
        with self.connection() as db:
            return dict(
                db.execute(
                    "SELECT slot,token FROM conversations WHERE owner=? AND chat=? AND slot!=''",
                    (key.owner, key.chat),
                )
            )

    @traced("clew.store.versions")
    def version(self, key: Conversation) -> str | None:
        """Check one card without requesting every token in a long conversation."""
        with self.connection() as db:
            row = db.execute(
                "SELECT token FROM conversations WHERE owner=? AND chat=? AND slot=?",
                (key.owner, key.chat, key.slot),
            ).fetchone()

            return str(row[0]) if row else None

    @traced("clew.store.slots")
    def list_slots(self, key: Conversation, offset: int, limit: int) -> tuple[str, ...]:
        """Return a page of the chat's workflow slot names, oldest first."""
        with self.connection() as db:
            return tuple(
                row[0]
                for row in db.execute(
                    "SELECT slot FROM conversations WHERE owner=? AND chat=? AND slot!='' "
                    "ORDER BY rowid LIMIT ? OFFSET ?",
                    (key.owner, key.chat, limit, offset),
                )
            )

    @traced("clew.store.rows")
    def read_rows(self, key: Conversation, table: str, prefix: str = "") -> dict[str, bytes]:  # noqa: DC04
        """Return the decompressed rows of one table whose names start with ``prefix``."""
        if table not in TABLES:
            raise ValueError("Unknown record type.")

        with self.connection() as db:
            return {
                name: _inflate(data)
                for name, data in db.execute(
                    f"SELECT name,payload FROM {table} WHERE owner=? AND chat=? AND slot=? "
                    "AND name>=? AND name<? ORDER BY name",
                    (key.owner, key.chat, key.slot, prefix, prefix + chr(0x10FFFF)),
                )
            }

    @traced("clew.store.fork")
    def fork_many(
        self,
        source: Conversation,
        destination: Conversation,
        expected: Iterable[tuple[str, str]],
        documents: Iterable[tuple[str, str]],
    ) -> None:
        """Publish a branch atomically only if every source version still matches."""
        if source.owner != destination.owner:
            raise ValueError("Forks require the same authorized owner.")

        with self.connection() as db:
            # Acquire the writer lock before validating the source snapshot.
            db.execute("UPDATE conversations SET token=token WHERE 0")

            for slot, token in expected:
                if not db.execute(
                    "SELECT 1 FROM conversations WHERE owner=? AND chat=? AND slot=? AND token=?",
                    (source.owner, source.chat, slot, token),
                ).fetchone():
                    raise StaleConversation("Source changed. Refresh before forking.")

            for slot, document in documents:
                scope = (destination.owner, destination.chat, slot)
                inserted = db.execute(
                    "INSERT OR IGNORE INTO conversations VALUES(?,?,?,?)", (*scope, uuid4().hex)
                )

                if not inserted.rowcount:
                    raise StaleConversation("Branch already exists. Refresh the destination.")

                for (table, name), raw in _records.split(document).items():
                    db.execute(
                        f"INSERT INTO {table} VALUES(?,?,?,?,?)",
                        (*scope, name, self._compress(raw)),
                    )

                state_change("fork.created", None, slot)

    @traced("clew.store.commit")
    def commit(
        self, key: Conversation, expected: str | None, changes: Iterable[tuple[Row, bytes | None]]
    ) -> str:
        """Write the changed rows in one transaction and return the new token."""
        token = uuid4().hex
        scope = (key.owner, key.chat, key.slot)

        with self.connection() as db:
            if expected is None:  # colint: ignore[API-006] - "" is not None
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

            for (table, name), data in changes:
                if table == "events" and data:
                    event = json.loads(data)

                    if event.get("claim") and event.get("plan_id") == key.slot:
                        db.execute(
                            "CREATE TABLE IF NOT EXISTS claims("
                            "owner TEXT, claim TEXT, attempt TEXT, PRIMARY KEY(owner,claim))"
                        )
                        claim = event["claim"]
                        prior = db.execute(
                            "SELECT attempt FROM claims WHERE owner=? AND claim=?",
                            (key.owner, claim),
                        ).fetchone()

                        if prior and prior[0] != event["attempt_id"]:
                            raise Claimed(prior[0])

                        db.execute(
                            "INSERT OR IGNORE INTO claims VALUES(?,?,?)",
                            (key.owner, claim, event["attempt_id"]),
                        )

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
                        (*scope, name, self._compress(data)),
                    )

        state_change("conversation.token", expected, token)

        return token

    def _remember(self, key: Conversation, token: str, rows: dict[Row, bytes]) -> None:
        with self._lock:
            if len(self._recent) >= 8:
                del self._recent[next(iter(self._recent))]

            self._recent[key, token] = rows

    @traced("clew.store.load")
    def load(self, key: Conversation) -> SavedConversation | None:
        """Return the saved conversation, or None if there is none."""
        scope = (key.owner, key.chat, key.slot)

        with self.connection() as db:
            head = db.execute(
                "SELECT token FROM conversations WHERE owner=? AND chat=? AND slot=?", scope
            ).fetchone()

            if not head:
                return None

            rows = {
                (table, name): _decode(table, name, payload)
                for table in TABLES
                if table != "operations"
                for name, payload in db.execute(
                    f"SELECT name,payload FROM {table} WHERE owner=? AND chat=? AND slot=?",
                    scope,
                )
            }

        try:
            record = SavedConversation(head[0], _records.join(rows))
        except KeyError as error:
            missing = error.args[0]

            if isinstance(missing, tuple):
                raise DamagedRecord(*missing) from error

            raise DamagedRecord("plans", "current") from error
        except (TypeError, ValueError, AttributeError, IndexError) as error:
            raise DamagedRecord("plans", "current") from error

        self._remember(key, head[0], rows)

        return record

    @traced("clew.store.save")
    def save(self, key: Conversation, document: str, expected: str | None) -> str:
        """Save the document as rows and return the new token."""
        return self._save_rows(key, _records.split(document), expected)

    @traced("clew.store.save")
    def save_checkpoint(
        self, key: Conversation, checkpoint: dict[str, object], expected: str | None
    ) -> str:
        """Partition a session snapshot directly, preserving custom save hooks."""
        if type(self).save is not SQLitePlanStore.save:
            document = json.dumps(
                checkpoint, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )

            return self.save(key, document, expected)

        return self._save_rows(key, _records.partition(checkpoint), expected)

    def _save_rows(
        self, key: Conversation, rows: dict[Row, bytes], expected: str | None
    ) -> str:
        previous: dict[Row, bytes] | None = {}

        if expected:
            with self._lock:
                previous = self._recent.pop((key, expected), None)

            if previous is None:  # colint: ignore[API-006] - empty is not None
                record = self.load(key)

                if not record or record.token != expected:
                    raise StaleConversation("Refresh the plan before saving.")

                previous = _records.split(record.document)

        if previous is None:  # colint: ignore[API-006] - narrows the type
            raise RuntimeError("There are no previous rows to compare the plan against.")

        changes: dict[Row, bytes | None] = {
            row: data for row, data in rows.items() if previous.get(row) != data
        }
        changes.update({row: None for row in previous.keys() - rows.keys()})
        token = self.commit(key, expected, changes.items())
        self._remember(key, token, rows)

        return token

    @traced("clew.store.summaries")
    def summaries(
        self, key: Conversation, offset: int, limit: int, slots: tuple[str, ...] = ()
    ) -> list[dict[str, object]]:
        """Return one page of plan summaries, optionally only for ``slots``."""
        if len(slots) > 100 or not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Choose up to 100 plans.")

        subset = (
            " AND conversations.slot IN (" + ",".join("?" for _ in slots) + ")" if slots else ""
        )

        with self.connection() as db:
            query = (
                "SELECT conversations.slot,token,payload FROM conversations LEFT JOIN summaries "
                "ON conversations.owner=summaries.owner AND conversations.chat=summaries.chat "
                "AND conversations.slot=summaries.slot AND name='current' "
                "WHERE conversations.owner=? AND conversations.chat=? AND conversations.slot!=''"
                + subset
                + " ORDER BY conversations.rowid LIMIT ? OFFSET ?"
            )
            cards = []

            for slot, token, payload in db.execute(
                query, (key.owner, key.chat, *slots, limit, offset)
            ):
                try:
                    item = json.loads(_decode("summaries", "current", payload))

                    if not isinstance(item, dict) or item.get("id") != slot:
                        raise DamagedRecord("summaries", "current")

                    cards.append(dict(item, state_version=token))
                except DamagedRecord as error:
                    cards.append({"id": slot, "status": "unavailable", "guidance": str(error)})

            return cards

    @traced("clew.store.summaries")
    def cards(
        self, key: Conversation, selections: tuple[tuple[str, int | None], ...]
    ) -> list[dict[str, object]]:
        """Read mixed current and historical cards in caller order with a single query."""
        if not selections:
            return []

        if len(selections) > 100:
            raise ValueError("Choose up to 100 cards.")

        params = _card_parameters(selections)

        values = ",".join("(?,?,?)" for _ in selections)
        query = (
            f"WITH wanted(n,slot,name) AS (VALUES {values}) "
            "SELECT w.slot,w.name,c.token,s.payload FROM wanted w "
            "LEFT JOIN conversations c ON c.owner=? AND c.chat=? AND c.slot=w.slot "
            "LEFT JOIN summaries s ON s.owner=c.owner AND s.chat=c.chat "
            "AND s.slot=c.slot AND s.name=w.name ORDER BY w.n"
        )
        result = []

        with self.connection() as db:
            for pid, name, token, payload in db.execute(query, (*params, key.owner, key.chat)):
                result.append(_card(pid, name, token, payload))

        return result

    @traced("clew.store.page")
    def page(
        self, key: Conversation, table: str, prefix: str, offset: int, limit: int
    ) -> list[object]:
        """Return one page of decoded records whose names start with ``prefix``."""
        if table not in TABLES or offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid page.")

        with self.connection() as db:
            return [
                json.loads(_decode(table, name, payload))
                for name, payload in db.execute(
                    f"SELECT name,payload FROM {table} WHERE owner=? AND chat=? AND slot=? "
                    "AND name>=? AND name<? ORDER BY name LIMIT ? OFFSET ?",
                    (key.owner, key.chat, key.slot, prefix, prefix + chr(0x10FFFF), limit, offset),
                )
            ]

    @traced("clew.store.waiting")
    def waiting(self, key: Conversation, fact: Fact) -> tuple[str, ...]:
        """Find exact outstanding waits in this conversation from one service observation."""
        data = {"name": fact.name, "args": [list(pair) for pair in fact.args]}
        digest = sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())

        with self.connection() as db:
            return tuple(
                row[0]
                for row in db.execute(
                    "SELECT slot FROM waits WHERE owner=? AND chat=? AND name=?",
                    (key.owner, key.chat, "active:" + digest.hexdigest()),
                )
            )

    @traced("clew.store.snapshot")
    def snapshot(self, key: Conversation, position: int, step_key: int) -> object:
        """Resolve a saved run view without reading any other screen or step."""
        name = f"{position:012}"

        with self.connection() as db:
            scope = (key.owner, key.chat, key.slot)
            link = db.execute(
                "SELECT payload FROM summaries WHERE owner=? AND chat=? AND slot=? AND name=?",
                (*scope, f"view:{name}:{step_key}:"),
            ).fetchone()

            if not link:
                raise KeyError("No saved view.")

            handle = json.loads(_decode("summaries", name, link[0]))
            view = db.execute(
                "SELECT payload FROM view_snapshots WHERE owner=? AND chat=? AND slot=? AND name=?",
                (*scope, f"{name}:{handle}"),
            ).fetchone()

            return json.loads(_decode("view_snapshots", name, view[0])) if view else handle

    @traced("clew.store.cleanup")
    def cleanup(self, key: Conversation, expected: str, *, apply: bool = False) -> dict[str, int]:
        """Preview or clear disposable previews. Preserve run views and receipts."""
        record = self.load(key)

        if not record or record.token != expected:
            raise StaleConversation("Refresh before cleanup.")

        data = json.loads(record.document)
        count = 0

        for revision in [data["current"], *data["archive"]]:
            views = revision["views"]
            previews = views["previews"]
            runs = {v for _, v in views["runs"]["entries"]}
            removable = set(previews.values()) - runs
            count += len(previews)
            views["previews"] = {}
            handles = revision["host"].get("views")

            if isinstance(handles, dict):
                for handle in removable:
                    handles.pop(handle, None)

        before = len(_records.split(record.document))
        updated = json.dumps(data, separators=(",", ":"), ensure_ascii=False)

        if apply and count:
            self.save(key, updated, expected)

        return {
            "previews": count,
            "rows": before - len(_records.split(updated)),
            "bytes": len(record.document.encode()) - len(updated.encode()),
        }

    @traced("clew.store.recover")
    def recover(self, key: Conversation, backup: Path, destination: Path) -> int:
        """Repair a copy using a trusted backup of the same record at the same version."""
        trusted = SQLitePlanStore(backup, readonly=True)
        saved = _require_saved(trusted, key, "The backup does not contain this plan.")

        data = saved.read()

        if (data.get("owner"), data.get("chat"), data.get("slot", "")) != (
            key.owner, key.chat, key.slot
        ) or not _records.supports_schema(data.get("schema")):
            raise ValueError("Unexpected backup identity or format.")

        rows = _records.split(saved.document)
        destination.touch(exist_ok=False)

        try:
            with self.connection() as original, closing(sqlite3.connect(destination)) as target:
                original.backup(target)

            copy = SQLitePlanStore(destination)

            if copy.version(key) != saved.token:
                raise ValueError("The backup must match the damaged plan's exact version.")

            repairs = copy._damaged_rows(key, rows)

            if repairs:
                copy.commit(key, saved.token, repairs.items())

            restored = copy.load(key)

            if not restored or restored.read() != data:
                raise ValueError("Recovered data does not match the backup.")

            state_change("recovery.rows", None, len(repairs))

            return len(repairs)
        except BaseException:
            destination.unlink(missing_ok=True)

            raise

    def _damaged_rows(
        self, key: Conversation, verified: dict[Row, bytes]
    ) -> dict[Row, bytes | None]:
        missing = dict(verified)

        with self.connection() as db:
            for table in TABLES:
                if table == "operations":
                    continue

                for name, payload in db.execute(
                    f"SELECT name,payload FROM {table} WHERE owner=? AND chat=? AND slot=?",
                    (key.owner, key.chat, key.slot),
                ):
                    expected = verified.get((table, name))

                    if expected is None:
                        raise ValueError("Unexpected record. Check the backup and schema.")

                    try:
                        actual = _decode(table, name, payload)
                    except DamagedRecord:
                        # The replacement comes from the same version of this exact row.
                        continue

                    if actual == expected or json.loads(actual) == json.loads(expected):
                        del missing[table, name]

        return {row: data for row, data in missing.items()}

    # API-002: takes paths, opens the database itself.
    @staticmethod
    @traced("clew.store.migrate")
    def migrate(source: Path, destination: Path) -> int:  # colint: ignore[API-002]
        """Write and verify a new file. Never upgrade or overwrite the original in place."""
        with closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True)) as old:
            old.execute("BEGIN")
            version = _database_format(old)

            if version is None:
                raise ValueError("An empty database has no saved plans to migrate.")

            destination.touch(exist_ok=False)

            try:
                if version.stores_rows():
                    with closing(sqlite3.connect(destination)) as target:
                        old.backup(target)

                        if version.uses_legacy_compression():
                            target.create_function(
                                "repack", 1, lambda payload: _compress(_inflate(payload))
                            )

                            with target:
                                for table in TABLES:
                                    target.execute(f"UPDATE {table} SET payload=repack(payload)")

                                _mark_current(target)

                            target.execute("VACUUM")

                new = SQLitePlanStore(destination)

                if not version.stores_rows():
                    _copy_legacy_chats(old, new)

                keys = _verify_migrated(new)

                state_change("migration.records", None, len(keys))

                return len(keys)
            except BaseException:
                destination.unlink(missing_ok=True)

                raise

    @traced("clew.store.delete")
    def delete(self, key: Conversation, expected: str) -> None:  # noqa: DC04
        """Delete a conversation if its token is still ``expected``."""
        with self.connection() as db:
            result = db.execute(
                "DELETE FROM conversations WHERE owner=? AND chat=? AND slot=? AND token=?",
                (key.owner, key.chat, key.slot, expected),
            )

            if result.rowcount != 1:
                raise StaleConversation("Reopen before deleting.")

        state_change("conversation.token", expected, None)


def _card_parameters(selections: tuple[tuple[str, int | None], ...]) -> list[object]:
    """Flatten the selections into ``(order, slot, record name)`` query parameters."""
    params: list[object] = []

    for index, (slot, position) in enumerate(selections):
        if not slot or (position is not None and position < 0):
            raise ValueError("Select a plan and an optional nonnegative history position.")

        name = "current" if position is None else f"revision:{position:012}"
        params.extend((index, slot, name))

    return params


def _card(pid: str, name: str, token: str, payload: bytes | None) -> dict[str, object]:
    """Decode one stored summary, or describe why it can't be shown."""
    if payload is None:  # colint: ignore[API-006] - empty bytes are a damaged record
        return {"id": pid, "status": "unavailable"}

    try:
        row = json.loads(_decode("summaries", name, payload))

        if not isinstance(row, dict) or row.get("id") != pid:
            raise DamagedRecord("summaries", name)

        return dict(row, state_version=token)
    except DamagedRecord as error:
        return {"id": pid, "status": "unavailable", "guidance": str(error)}


def _require_saved(store: SQLitePlanStore, key: Conversation, missing: str) -> SavedConversation:
    """Load one conversation, raising ``missing`` as a ValueError if there is none."""
    saved = store.load(key)

    if not saved:
        raise ValueError(missing)

    return saved


def _copy_legacy_chats(old: sqlite3.Connection, new: SQLitePlanStore) -> None:
    """Save each whole-document legacy conversation into the new database."""
    for owner, chat, payload in old.execute("SELECT owner,chat,document FROM clew_chats"):
        data = json.loads(zlib.decompress(payload))

        if (
            not _records.supports_schema(data.get("schema"))
            or data["owner"] != owner
            or data["chat"] != chat
        ):
            raise ValueError("Unsupported legacy conversation.")

        new.save(Conversation(owner, chat), json.dumps(data), None)


def _verify_migrated(new: SQLitePlanStore) -> list[Conversation]:
    """Add any missing summary rows and check that each record still reads the same."""
    with new.connection() as db:
        keys = [
            Conversation(*r)
            for r in db.execute("SELECT owner,chat,slot FROM conversations")
        ]

    for key in keys:
        record = _require_saved(new, key, "Missing saved record.")

        if not new.read_rows(key, "summaries", "current"):
            new.commit(key, record.token, _records.split(record.document).items())

        check = new.load(key)

        if not check or record.read() != check.read():
            raise ValueError("Migration verification failed.")

    return keys


def _row_dictionary() -> bytes:
    """Encode the fixed schema examples used to compress version 2 SQLite rows."""

    def encode(row: dict[str, object]) -> str:
        return json.dumps(row, separators=(",", ":"))

    progress: dict[str, object] = {
        "number": 0,
        "previous_completion": None,
        "id": "",
        "title": "",
        "progress": "pending",
    }
    dispatch: dict[str, object] = {
        "at": "+00:00",
        "operation": "dispatch",
        "plan_id": "",
        "revision": 0,
        "status": "error",
        "attempt_id": "",
        "step_id": "",
        "target": None,
        "inputs": {},
        "claim": "",
    }
    verified: dict[str, object] = {
        "operation": "verified",
        "status": "active",
        "progress": "ran",
        "outputs": {},
    }
    occurrence: dict[str, object] = {
        "occurrence_id": "",
        "pending": None,
        "progress": "ran",
        "key": 0,
        "fill_for": None,
        "kind": "guided",
        "role": "match",
        "intent": "",
        "intent_indices": [],
        "scenario": "",
        "step": {
            "phrases": [],
            "id": "",
            "requires": [],
            "results_in": [],
            "repeatable": True,
            "repeat_message": None,
            "repeat_confirm": None,
            "repeat_confirm_tip": None,
            "output_slots": [],
            "action": "",
            "look": None,
            "action_target": None,
            "explanation_target": None,
            "user_input": False,
            "wait_for_result": False,
            "action_tip": None,
            "explanation_tip": None,
            "changes": [],
            "slots": [],
        },
        "facts": [],
        "pins": [],
        "unit": None,
        "scores": {},
        "guard": {},
        "answer": None,
    }
    target: dict[str, object] = {
        "type": "Target",
        "fields": {"widget": "", "element": "", "source": None},
    }
    planned_step: dict[str, object] = {
        "type": "PlannedStep",
        "fields": {
            "kind": {"enum": "StepKind", "value": "guided"},
            "role": {"enum": "StepRole", "value": "match"},
            "intent": "",
            "intent_indices": [0],
            "scenario": "",
            "step": {
                "type": "Step",
                "fields": {
                    "id": "",
                    "requires": {"set": []},
                    "results_in": {"set": []},
                    "action": None,
                    "look": None,
                    "action_target": None,
                    "explanation_target": None,
                    "action_tip": None,
                    "explanation_tip": None,
                    "changes": [],
                    "slots": {"set": []},
                    "allow_moves": False,
                    "placements": [],
                    "user_input": False,
                    "phrases": [],
                    "examples": [],
                    "wait_for_result": False,
                    "repeatable": True,
                    "repeat_message": None,
                    "repeat_confirm": None,
                    "output_slots": {"set": []},
                    "attempt_id": None,
                    "repeat_confirm_tip": None,
                },
            },
            "facts": {"set": []},
            "pins": {"set": []},
            "unit": None,
            "scores": {"entries": []},
            "answer": None,
            "guard": {"entries": []},
            "occurrence_id": "",
            "pending": None,
        },
    }

    # Version 2 omits the first number and the braces around the verified fields.
    # Preserve those fragments and field order so existing rows still decompress.
    return "".join(
        (
            encode(progress).replace('"number":0', '"number":', 1),
            encode(dispatch),
            encode(verified)[1:-1],
            encode(occurrence),
            encode(target),
            encode(planned_step),
        )
    ).encode("utf-8")


# Stays here because it needs _row_dictionary at import.
_ROW_DICTIONARY = _row_dictionary()  # colint: ignore[STY-004]


def _legacy_compress(data: bytes) -> bytes:
    return zlib.compress(data, 3)


def _compress(data: bytes) -> bytes:
    encoder = zlib.compressobj(3, zdict=_ROW_DICTIONARY)

    return encoder.compress(data) + encoder.flush()


def _inflate(payload: bytes) -> bytes:
    decoder = zlib.decompressobj(zdict=_ROW_DICTIONARY)
    data = decoder.decompress(payload) + decoder.flush()

    if not decoder.eof or decoder.unused_data:
        raise zlib.error("Invalid saved row.")

    return data


def _decode(table: str, name: str, payload: bytes) -> bytes:
    try:
        data = _inflate(payload)
        json.loads(data)

        return data
    except (zlib.error, ValueError, TypeError) as error:
        raise DamagedRecord(table, name) from error


def _database_format(db: sqlite3.Connection) -> _DatabaseFormat | None:
    """Return None only for an empty, unversioned database that can be initialized."""
    try:
        version = _DatabaseFormat(db.execute("PRAGMA user_version").fetchone()[0])
    except ValueError as error:
        raise ValueError("Unsupported database version.") from error

    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    if not tables and version is _DatabaseFormat.PROTOTYPE:
        return None

    required = {"conversations", *TABLES} if version.stores_rows() else {"clew_chats"}

    if not required.issubset(tables):
        raise ValueError("Incompatible database tables for the declared version.")

    return version


def _mark_current(db: sqlite3.Connection) -> None:
    db.execute(f"PRAGMA user_version={_DatabaseFormat.COMPRESSED_ROWS.value}")
