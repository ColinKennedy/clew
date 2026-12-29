"""Compare writes and paged reads on seeded plan records without a model."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from clew.persistence import Conversation, SQLitePlanStore


def measure(size: int) -> None:
    """Time committing `size` revision step rows."""
    with TemporaryDirectory() as folder:
        store = SQLitePlanStore(Path(folder) / "benchmark.db")
        key = Conversation("artist", "chat", "workflow")
        steps = {
            ("revision_steps", str(i)): json.dumps(
                {"i": i, "title": f"Open sh{i:04}", "done": False}
            ).encode()
            for i in range(size)
        }
        token = store.commit(key, None, steps.items())
        steps["revision_steps", "0"] = b'{"i":0,"title":"Open sh0000","done":true}'
        start = perf_counter()
        store.commit(key, token, steps.items())
        print(size, len(steps), sum(map(len, steps.values())), perf_counter() - start)


if __name__ == "__main__":
    for length in (5, 50, 1000):
        measure(length)
