"""Run with python -m benchmarks.plan_storage. Include src and tests on PYTHONPATH."""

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
    def observe(self):
        return ObservedState(visible=frozenset({"shots"}))

    def execute(self, step):
        pass


def measure(folder, count, distinct, mode="sqlite"):
    from test_durable_plans import Backend

    path = folder / f"{count}-{distinct}.db"
    store = SQLitePlanStore(path) if mode == "sqlite" else Backend() if mode == "host" else None
    key = Conversation("artist", "demo")

    def open_session():
        return Session(
            None, PlanTracker(Driver()), None, store=store, conversation=key if store else None
        )

    def pick(index):
        code = f"sh{index if distinct else 30:04d}"
        step = Step(
            "open",
            action=f"Open {code}",
            action_target=Target("shots", f"row[{code}]"),
            action_tip="Choose the requested shot.",
            explanation_tip="Review the shot.",
        )
        return PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.action, (index,), "demo", step)

    steps = tuple(pick(i) for i in range(count))
    plan = Plan(tuple(s.intent for s in steps), steps, 1.0, request="Open these shots")
    session = open_session()
    start = perf_counter()
    session.start_plan(plan, auto_run=True)
    while session.state.status == "active":
        session.advance()
    elapsed = perf_counter() - start
    if store is None:
        return {"steps": count, "mode": mode, "run_ms": round(elapsed * 1000, 1)}
    saved = store.load(key)
    start = perf_counter()
    tools = PlanTools(open_session())
    assert tools.show_plan()["plan"]["status"] == "done"
    reopened = perf_counter() - start
    assert store.load(key).token == saved.token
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
    return {
        "steps": count,
        "distinct": distinct,
        "json": len(saved.document.encode()),
        "stored": size,
        "single_blob": len(zlib.compress(saved.document.encode(), 3)),
        "file": path.stat().st_size,
        "writes": len(saved.read()["events"]),
        "run_ms": round(elapsed * 1000, 1),
        "reopen_ms": round(reopened * 1000, 1),
    }


def revisions(folder):
    from test_durable_plans import CHAT, CONFIRM, OPEN, Backend, fresh

    for store in (None, Backend(), SQLitePlanStore(folder / "versions.db")):
        tools = fresh(store, key=CHAT if store else None, steps=(OPEN, CONFIRM))
        tools.propose_plan("open project then confirm project")
        for revision in range(1, 101):
            start = perf_counter()
            result = tools.revise_plan([])
            elapsed = (perf_counter() - start) * 1000
            assert result["plan"]["revision"] == revision
            if revision in (1, 10, 100):
                saved = store.load(CHAT) if store else None
                for _ in range(10):
                    assert tools.show_plan()["plan"] == result["plan"]
                if store:
                    assert store.load(CHAT).token == saved.token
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
