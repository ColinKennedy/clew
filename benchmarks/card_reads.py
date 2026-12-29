"""Seed 1,000 records then measure a cold five-card read against either checkout."""

from __future__ import annotations

import json
import sys
import tracemalloc
import zlib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from checks import record
from clew import persistence
from clew.persistence import TABLES, SQLitePlanStore
from fakes import FakeDriver
from test_durable_plans import CHAT, durable_book


def run(folder: Path, count: int) -> None:
    """Time and size the plan card listing for `count` proposals stored in `folder`."""
    store = SQLitePlanStore(folder / "cards.db")
    inflate = getattr(persistence, "_inflate", zlib.decompress)
    compress = getattr(store, "_compress", zlib.compress)
    original_value = record(durable_book(store, FakeDriver()).propose("open project")["plan"])["id"]

    if not isinstance(original_value, str):
        raise TypeError(
            f"The proposed plan's ID must be a string, not {type(original_value).__name__}."
        )

    original = original_value
    saved = store.load(replace(CHAT, slot=original))

    if saved is None:
        raise RuntimeError(f"Plan {original!r} was not saved.")

    raw = saved.document

    with store.connection() as db:
        seed = [
            (table, name, inflate(payload))
            for table in TABLES
            for name, payload in db.execute(
                f"SELECT name,payload FROM {table} WHERE slot=?", (original,)
            )
        ]

        for i in range(count - 1):
            slot = f"{i:032x}"
            db.execute(
                "INSERT INTO conversations VALUES (?,?,?,?)", (CHAT.owner, CHAT.chat, slot, slot)
            )

            for table, name, data in seed:
                updated = data.replace(original.encode(), slot.encode())
                db.execute(
                    f"INSERT INTO {table} VALUES(?,?,?,?,?)",
                    (CHAT.owner, CHAT.chat, slot, name, compress(updated)),
                )

    tracemalloc.start()
    start = perf_counter()
    book = durable_book(SQLitePlanStore(store.path), FakeDriver())
    setup = perf_counter()
    cards = book.summaries(limit=5)
    end = perf_counter()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    if len(cards) != 5:
        raise RuntimeError(f"Expected 5 card summaries, got {len(cards)}.")

    file_bytes = store.path.stat().st_size
    sparse = hasattr(store, "summaries")

    with store.connection() as db:
        table = "summaries" if sparse else "plans"
        records = db.execute(
            f"SELECT payload FROM {table} WHERE name='current' ORDER BY slot LIMIT 5"
        ).fetchall()

    print(
        json.dumps(
            dict(
                count=count,
                file_bytes=file_bytes,
                full_document=len(raw.encode()),
                setup_ms=round((setup - start) * 1000, 2),
                cards_ms=round((end - setup) * 1000, 2),
                peak=peak,
                payload=sum(len(inflate(r[0])) for r in records),
                output=len(json.dumps({"plans": cards}, separators=(",", ":")).encode()),
            )
        )
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        run(Path(folder), int(sys.argv[1]) if len(sys.argv) > 1 else 1000)
