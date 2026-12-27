"""Compare the same plan across storage implementations. Count logical bytes before compression."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from clew.persistence import Conversation, SQLitePlanStore


class CountingStore(SQLitePlanStore):
    def __init__(self, path):
        self.counts = []
        super().__init__(path)

    def commit(self, key, expected, changes):
        self.counts.append((len(changes), sum(len(b or b"") for b in changes.values())))
        return super().commit(key, expected, changes)


def measure(folder, index):
    from clew import Step
    from test_durable_plans import CHAT, FakeDriver, fresh
    from test_repeat_guard import plan

    store = CountingStore(folder / f"test-{index}.db")
    driver = FakeDriver()

    def factory(slot):
        return fresh(store, driver, key=replace(CHAT, slot=slot))

    key = Conversation(CHAT.owner, CHAT.chat, "seed")
    steps = [Step(f"pick{i}", action=f"Open shot sh{i:04}") for i in range(1000)]
    tools = factory(key.slot)
    tools.session.tracker.stepwise = True
    tools.session.start_plan(plan(*steps), auto_run=False)
    state = tools.session.state
    for i, step in enumerate(state.steps[:index]):
        state.steps[i] = replace(step, progress=step.progress.RAN)
    tools.session.checkpoint()
    store.counts.clear()
    start = perf_counter()
    tools.session.advance()
    elapsed = perf_counter() - start
    assert state.steps[index].done
    rows = sum(c[0] for c in store.counts)
    size = sum(c[1] for c in store.counts)
    print(json.dumps({"position": index + 1, "rows": rows, "bytes": size,
                      "ms": round(elapsed * 1000, 1), "commits": len(store.counts)}))


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        for position in (0, 998):
            measure(Path(folder), position)
