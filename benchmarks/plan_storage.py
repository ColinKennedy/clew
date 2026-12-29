"""Run with python -m benchmarks.plan_storage. Include src and tests on PYTHONPATH."""
from __future__ import annotations

import json
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from clew import ObservedState, PlanTools, PlanTracker, Step, Target
from clew.persistence import TABLES, Conversation, SQLitePlanStore
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.session import Session


class Driver:
    """A driver that always shows the `shots` widget and runs steps as no-ops."""
    def observe(self) -> ObservedState:
        """Report the `shots` widget as visible."""
        return ObservedState(visible=frozenset({"shots"}))

    def execute(self, step: Step) -> None:
        """Do nothing."""
        pass


def _build_plan(count: int, distinct: bool) -> Plan:
    """Make a plan of `count` steps, repeating one target unless `distinct`."""
    def pick(index: int) -> PlannedStep:
        code = f"sh{index if distinct else 30:04d}"
        step = Step(
            "open",
            action=f"Open {code}",
            action_target=Target("shots", f"row[{code}]"),
            action_tip="Choose the requested shot.",
            explanation_tip="Review the shot.",
        )

        return PlannedStep(StepKind.GUIDED, StepRole.MATCH, f"Open {code}", (index,), "demo", step)

    steps = tuple(pick(i) for i in range(count))
    plan = Plan(tuple(s.intent for s in steps), steps, 1.0, request="Open these shots")

    return plan


def measure(folder: Path, count: int, distinct: bool, mode: str="sqlite") -> dict[str, object]:
    """Time saving and reopening `count` plans with one storage mode."""
    # NOTE: `tests/` helpers are importable only once `tests/` is on the import path.
    from checks import record
    from fakes import FakeDriver, FakeGapFiller
    from test_durable_plans import Backend
    from test_short_plan_auto_run import OPEN, setup

    path = folder / f"{count}-{distinct}.db"
    store = SQLitePlanStore(path) if mode == "sqlite" else Backend() if mode == "host" else None
    key = Conversation("artist", "demo")
    planner = setup((OPEN,))[0].session.planner

    def open_session() -> Session:
        return Session(
            planner, PlanTracker(Driver()), FakeGapFiller(FakeDriver()),
            store=store, conversation=key if store else None
        )

    plan = _build_plan(count, distinct)
    session = open_session()
    start = perf_counter()
    session.start_plan(plan, auto_run=True)

    if session.state is None:
        raise RuntimeError("Starting the plan left the session without any state.")

    while session.state.status == "active":
        session.advance()

    elapsed = perf_counter() - start

    if store is None:
        return {"steps": count, "mode": mode, "run_ms": round(elapsed * 1000, 1)}

    saved = store.load(key)

    if saved is None:
        raise RuntimeError("The finished plan was not saved.")

    start = perf_counter()
    tools = PlanTools(open_session())

    if record(tools.show_plan()["plan"])["status"] != "done":
        raise RuntimeError("The reopened plan is not done.")

    reopened = perf_counter() - start
    reloaded = store.load(key)

    if not (reloaded is not None and reloaded.token == saved.token):
        raise RuntimeError("Reopening the plan lost or changed its saved record.")

    if mode == "host":
        return {
            "steps": count,
            "mode": mode,
            "run_ms": round(elapsed * 1000, 1),
            "json": len(saved.document.encode()),
            "reopen_ms": round(reopened * 1000, 1),
        }

    with closing(sqlite3.connect(path)) as db:
        size = sum(
            db.execute(f"SELECT coalesce(sum(length(payload)),0) FROM {t}").fetchone()[0]
            for t in TABLES
        )

    events = saved.read()["events"]

    if not isinstance(events, list):
        raise TypeError(f"Saved events must be a list, not {type(events).__name__}.")

    return {
        "steps": count,
        "distinct": distinct,
        "json": len(saved.document.encode()),
        "stored": size,
        "single_blob": len(zlib.compress(saved.document.encode(), 3)),
        "file": path.stat().st_size,
        "writes": len(events),
        "run_ms": round(elapsed * 1000, 1),
        "reopen_ms": round(reopened * 1000, 1),
    }


def revisions(folder: Path) -> None:
    """Print the cost of revising a plan 100 times with each kind of store."""
    # NOTE: `tests/` helpers are importable only once `tests/` is on the import path.
    from checks import record
    from test_durable_plans import CHAT, Backend, fresh
    from test_short_plan_auto_run import CONFIRM, OPEN

    for store in (None, Backend(), SQLitePlanStore(folder / "versions.db")):
        tools = fresh(store, key=CHAT if store else None, steps=(OPEN, CONFIRM))
        tools.propose_plan("open project then confirm project")

        for revision in range(1, 101):
            start = perf_counter()
            result = tools.revise_plan([])
            elapsed = (perf_counter() - start) * 1000

            if record(result["plan"])["revision"] != revision:
                raise RuntimeError(f"The plan did not reach revision {revision}.")

            if revision in (1, 10, 100):
                saved = store.load(CHAT) if store else None

                for _ in range(10):
                    if tools.show_plan()["plan"] != result["plan"]:
                        raise RuntimeError(
                            "Showing the plan returned something other than the revised plan."
                        )

                if store:
                    loaded = store.load(CHAT)

                    if loaded is None or saved is None or loaded.token != saved.token:
                        raise RuntimeError("Showing the plan lost or changed its saved record.")

                print(
                    json.dumps(
                        {
                            "store": type(store).__name__,
                            "revision": revision,
                            "json": len(saved.document.encode()) if saved else 0,
                            "file": store.path.stat().st_size
                            if isinstance(store, SQLitePlanStore)
                            else 0,
                            "revision_ms": round(elapsed, 1),
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        revisions(Path(directory))

        for count in (1, 5, 20, 50, 100):
            for mode in ("memory", "host"):
                print(json.dumps(measure(Path(directory), count, True, mode)), flush=True)

            for distinct in (False, True):
                print(json.dumps(measure(Path(directory), count, distinct)), flush=True)
