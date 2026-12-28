"""Measure one manual progress update. Run with src and tests on PYTHONPATH."""

from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from clew import Fact, ObservedState, PlanTracker
from clew.persistence import Conversation, SQLitePlanStore
from clew.session import Session
from fakes import FakeDriver, FakeGapFiller
from test_observed_progress import action, plan_for
from test_short_plan_auto_run import OPEN, setup


def measure(count: int, database: Path | None, *, only_last: bool) -> tuple[float, float]:
    """Time a new observation and an identical refresh, including any checkpoint."""
    driver = FakeDriver()
    session = Session(
        setup((OPEN,))[0].session.planner,
        PlanTracker(driver, stepwise=True),
        FakeGapFiller(driver),
        store=SQLitePlanStore(database) if database else None,
        conversation=Conversation("artist", "shots") if database else None,
    )
    results = [Fact.of("reviewed", shot=str(i)) for i in range(count)]
    required = [Fact.of("ready", shot=str(i)) for i in range(count)]
    steps = [
        action(str(i), result, requires=[required[i]]) for i, result in enumerate(results)
    ]
    session.start_plan(plan_for(*steps))
    visible = [results[-1]] if only_last else results[::2]
    screen = ObservedState(facts=frozenset([*visible, *required]))
    start = perf_counter()
    changes = session.reconcile(screen)
    middle = perf_counter()
    repeated = session.reconcile(screen)
    end = perf_counter()

    if not (len(changes) == len(visible) and not repeated and not driver.executed):
        raise RuntimeError(
            "Reconcile did not report each visible change exactly once without running actions."
        )

    return (middle - start) * 1000, (end - middle) * 1000


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        for size in (100, 500, 1000):
            for durable in (False, True):
                for sparse in (True, False):
                    runs = [
                        measure(
                            size,
                            Path(folder) / f"{size}-{sparse}-{i}.db" if durable else None,
                            only_last=sparse,
                        )
                        for i in range(3)
                    ]
                    print(
                        size, "SQLite" if durable else "memory", "last" if sparse else "half",
                        *(round(median(column), 2) for column in zip(*runs, strict=True)),
                        flush=True,
                    )
