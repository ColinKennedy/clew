"""Compare the same plan across storage implementations. Count logical bytes before compression."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from clew import Step
from clew.persistence import Conversation, Row, SQLitePlanStore
from clew.plan_tools import PlanTools


class CountingStore(SQLitePlanStore):
    """A SQLite plan store that counts the rows and bytes of each commit."""

    def __init__(self, path: Path) -> None:
        """Open the store with no counts."""
        self.counts: list[tuple[int, int]] = []
        super().__init__(path)

    def commit(
        self, key: Conversation, expected: str | None, changes: Iterable[tuple[Row, bytes | None]]
    ) -> str:
        """Record the size of the changes, then commit them."""
        rows = list(changes)
        self.counts.append((len(rows), sum(len(b or b"") for _, b in rows)))

        return super().commit(key, expected, rows)


def measure(folder: Path, index: int) -> None:
    """Measure the commits one workflow makes."""
    # NOTE: `tests/` helpers are importable only once `tests/` is on the import path.
    from fakes import FakeDriver
    from test_durable_plans import CHAT, fresh
    from test_repeat_guard import plan

    store = CountingStore(folder / f"test-{index}.db")
    driver = FakeDriver()

    def factory(slot: str) -> PlanTools:
        return fresh(store, driver, key=replace(CHAT, slot=slot))

    key = Conversation(CHAT.owner, CHAT.chat, "seed")
    steps = [Step(f"pick{i}", action=f"Open shot sh{i:04}") for i in range(1000)]
    tools = factory(key.slot)
    tools.session.tracker.stepwise = True
    tools.session.start_plan(plan(*steps), auto_run=False)
    state = tools.session.state

    if state is None:
        raise RuntimeError("The session has no plan state.")

    for i, step in enumerate(state.steps[:index]):
        state.steps[i] = replace(step, progress=step.progress.RAN)

    tools.session.checkpoint()
    store.counts.clear()
    start = perf_counter()
    tools.session.advance()
    elapsed = perf_counter() - start

    if not state.steps[index].done:
        raise RuntimeError(f"Step {index} did not finish.")

    rows = sum(c[0] for c in store.counts)
    size = sum(c[1] for c in store.counts)
    print(
        json.dumps(
            {
                "position": index + 1,
                "rows": rows,
                "bytes": size,
                "ms": round(elapsed * 1000, 1),
                "commits": len(store.counts),
            }
        )
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        for position in (0, 998):
            measure(Path(folder), position)
