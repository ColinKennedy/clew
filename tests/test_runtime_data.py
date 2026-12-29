"""Plan against live data and follow logical references into SQLite-generated rows."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from checks import present
from clew import (
    DriverError,
    Fact,
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    Planner,
    PlanStatus,
    PlanTracker,
    RankingConfig,
    Step,
)
from clew.planning import PlannedStep, StepKind, StepRole
from clew.plugins import GapFillResult
from clew.session import Session, Turn
from clew.tracking import EventKind
from clew.vocabulary import default_vocabulary

FIXTURES = Path(__file__).parent / "fixtures" / "runtime_data"


class AssetStore:
    """Fake app whose assets and their approval state live in SQLite."""

    def __init__(
        self, db: sqlite3.Connection, parent: str, future_version: str, fault: bool
    ) -> None:
        """Create the asset table in ``db``."""
        self.db = db
        self.parent = parent
        self.future_version = future_version
        self.fault = fault
        self.actions: list[tuple[str, int]] = []
        self.visible = frozenset({"assets"})
        db.execute("""
            CREATE TABLE assets (
                id INTEGER PRIMARY KEY,
                ref TEXT NOT NULL UNIQUE,
                parent INTEGER REFERENCES assets(id),
                inspected INTEGER NOT NULL DEFAULT 0,
                approved INTEGER NOT NULL DEFAULT 0
            )
        """)
        db.execute("PRAGMA foreign_keys = ON")

    def insert(self, ref: str, parent_id: int | None = None) -> int:
        """Add an asset and return its row id."""
        rowid = self.db.execute(
            "INSERT INTO assets (ref, parent) VALUES (?, ?)", (ref, parent_id)
        ).lastrowid
        assert rowid is not None

        return rowid

    def row(self, ref: str) -> tuple[int, int | None, int, int] | None:
        """Return an asset's id, parent, inspected and approved values, or ``None``."""
        row = self.db.execute(
            "SELECT id, parent, inspected, approved FROM assets WHERE ref = ?", (ref,)
        ).fetchone()

        if row is None:
            return None

        identifier, parent, inspected, approved = row
        assert isinstance(identifier, int) and (parent is None or isinstance(parent, int))
        assert isinstance(inspected, int) and isinstance(approved, int)

        return identifier, parent, inspected, approved

    def _asset_facts(self) -> frozenset[Fact]:
        """Read what the asset rows currently say is true."""
        facts = set()

        for ref, parent, inspected, approved in self.db.execute("""
            SELECT item.ref, parent.ref, item.inspected, item.approved
            FROM assets AS item LEFT JOIN assets AS parent ON item.parent = parent.id
        """):
            facts.add(Fact.of("exists", ref=ref))

            if parent:
                facts.add(Fact.of("version_of", ref=ref, parent=parent))

            if inspected:
                facts.add(Fact.of("inspected", ref=ref))

            if approved:
                facts.add(Fact.of("approved", ref=ref))

        return frozenset(facts)

    def observe(self) -> ObservedState:
        """Report the asset facts read from the database."""
        return ObservedState(visible=self.visible, facts=self._asset_facts())

    def resolve(self, match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
        """Accept a phrase match only if the database allows that change."""
        values = dict(match.values)
        step = match.ref.rsplit("/", 1)[-1]

        if step == "create-version":
            if self.row(values["parent"]) is None or self.row(self.future_version):
                return None

            values["ref"] = self.future_version
        elif step == "approve-version":
            values = {"ref": self.future_version, "parent": self.parent}
        else:
            exists = Fact.of("exists", ref=values["ref"]) in state.facts

            if exists == (step == "create"):
                return None

        return PhraseResolution(values)

    def _create_version(self, parent_ref: str) -> int:
        """Insert the next version of `parent_ref`, or a wrong one when faulty."""
        parent = self.row(parent_ref)
        assert parent is not None
        new_ref = "unexpected-version" if self.fault else self.future_version

        return self.insert(new_ref, parent[0])

    def _existing_row(self, ref: str) -> tuple[int, int | None, int, int]:
        """Find the row for `ref`, which must already exist."""
        row = self.row(ref)

        if row is None:
            raise DriverError(f"No row for {ref}")

        return row

    def execute(self, step: Step) -> None:
        """Create, inspect or approve the targeted asset."""
        assert step.action_target is not None
        operation, ref = step.action_target.element_address
        assert ref is not None and "<" not in ref

        if operation == "create":
            row_id = self.insert(ref)
        elif operation == "create_version":
            row_id = self._create_version(ref)
        else:
            row_id = self._existing_row(ref)[0]

            if operation == "inspect":
                self.db.execute("UPDATE assets SET inspected = 1 WHERE id = ?", (row_id,))
            elif operation == "approve":
                self.db.execute("UPDATE assets SET approved = 1 WHERE id = ?", (row_id,))
            else:
                raise DriverError(f"Unknown operation {operation}")

        self.actions.append((operation, row_id))

    def add_newer_version(self) -> None:
        """Add another version under the parent, as a change made during a pause."""
        parent = self.row(self.parent)
        assert parent is not None
        self.insert("version-added-during-pause", parent[0])
        self.visible |= {"dashboard"}


def _asset_planner(store: AssetStore) -> Planner:
    """Build a planner that words asset facts and resolves names through `store`."""
    vocab = default_vocabulary()
    vocab.define('asset "{ref}" exists', "exists(ref={ref})")
    vocab.define('asset "{ref}" was inspected', "inspected(ref={ref})")
    vocab.define('asset "{ref}" is approved', "approved(ref={ref})")
    vocab.define(
        'version "{ref}" belongs to asset "{parent}"', "version_of(ref={ref}, parent={parent})"
    )

    return Planner.from_paths(
        FIXTURES,
        vocabulary=vocab,
        config=RankingConfig(use_meaning=False),
        resolve_phrase=store.resolve,
        text_slots=("ref", "parent"),
    )


def _make_session(store: AssetStore) -> Session:
    planner = _asset_planner(store)

    return Session(
        planner,
        PlanTracker(store, stepwise=True),
        SimpleNamespace(fill=lambda *_: pytest.fail("Unexpected gap")),
    )


@pytest.mark.parametrize(
    "mode", ["existing", "create", "version", "version-pause", "version-wrong-result"]
)
@pytest.mark.parametrize("suffix", ["41", "82"])
def test_plan_binds_runtime_data(
    mode: str, suffix: str, record_property: Callable[[str, object], None]
) -> None:
    """Substitute runtime values into planned steps."""
    parent = f"asset-{suffix}"
    is_version = mode.startswith("version")
    fault = mode == "version-wrong-result"
    ref = f"pending-{suffix}" if is_version else parent

    with closing(sqlite3.connect(":memory:")) as db:
        store = AssetStore(db, parent, ref, fault)
        sibling_id = store.insert("unrelated")

        if is_version:
            parent_id = store.insert(parent)
            sibling_id = store.insert("older-version", parent_id)
            request = f"create a new version of asset {parent} then approve the new version"
            expected_path = ["version/create-version", "version/approve-version"]
            first_op = "create_version"
        else:
            first_op = "inspect" if mode == "existing" else "create"

            if mode == "existing":
                store.insert(ref)

            subject = "inspected" if mode == "existing" else "new"
            request = f"{first_op} asset {ref} then approve the {subject} asset {ref}"
            expected_path = [f"{mode}/{first_op}", f"{mode}/approve"]
            parent_id = None

        db.execute("UPDATE assets SET approved = 1 WHERE id = ?", (sibling_id,))
        before = store.row(ref)
        assert (before is not None) == (mode == "existing")
        session = _make_session(store)

        proposal = session.propose(request)
        assert proposal.plan.path == expected_path
        assert not proposal.plan.gaps
        assert not proposal.defaults and not proposal.unbound
        assert proposal.bindings == ({"ref": ref, "parent": parent} if is_version else {"ref": ref})
        assert store.row(ref) == before and not store.actions
        session.approve()
        events = session.advance()

        if fault:
            assert present(session.state).status is PlanStatus.ERROR
            assert any(event.kind is EventKind.ERROR for event in events)
            assert store.row(ref) is None
            wrong = store.row("unexpected-version")
            assert wrong is not None and wrong[1:] == (parent_id, 0, 0)
            assert [(first_op, wrong[0])] == store.actions
        else:
            created = store.row(ref)
            assert created is not None and created[1:] == (parent_id, int(mode == "existing"), 0)

            if before is not None:
                assert created[0] == before[0]

            if mode == "version-pause":
                session.turn(Turn.PAUSE)
                store.add_newer_version()
                assert present(session.state).status is PlanStatus.PAUSED
                newer = store.row("version-added-during-pause")
                assert newer is not None and newer[0] > created[0]
                events += session.turn(Turn.RESUME)

            if len(store.actions) == 1:
                events += session.advance()

            assert present(session.state).status is PlanStatus.DONE
            assert (*created[:3], 1) == store.row(ref)

            if mode == "version-pause":
                assert store.row("version-added-during-pause") == newer

            assert [(first_op, created[0]), ("approve", created[0])] == store.actions
            assert 2 == len([event for event in events if event.kind is EventKind.RAN])

        assert (0, 1) == db.execute(
            "SELECT inspected, approved FROM assets WHERE id = ?", (sibling_id,)
        ).fetchone()
        record_property("guided_steps_planned", len(proposal.plan.path))
        record_property("database_actions", len(store.actions))
        record_property("plans_completed", int(present(session.state).status is PlanStatus.DONE))
        record_property(
            "wrong_results_blocked", int(present(session.state).status is PlanStatus.ERROR)
        )


def test_gap_waits_for_a_generated_version_id() -> None:
    """Wait for the generated version identifier before continuing a gap."""
    parent, ref = "live-asset", "pending-version"

    with closing(sqlite3.connect(":memory:")) as db:
        store = AssetStore(db, parent, ref, fault=False)
        parent_id = store.insert(parent)
        older_id = store.insert("older-version", parent_id)
        db.execute("CREATE TABLE indexed_versions (id INTEGER PRIMARY KEY REFERENCES assets(id))")
        db.execute("INSERT INTO indexed_versions VALUES (?)", (older_id,))
        readiness = Fact.of("version_of", ref=ref, parent=parent)
        indexed = Fact.of("indexed", ref=ref)
        attempts = []

        def observe() -> ObservedState:
            state = store.observe()
            indexed_refs = db.execute("""
                SELECT assets.ref FROM indexed_versions JOIN assets USING (id)
            """)
            facts = state.facts | {Fact.of("indexed", ref=value) for (value,) in indexed_refs}

            return replace(state, facts=facts)

        def fill(wanted: frozenset[Fact], _intent: str, _pins: object) -> GapFillResult:
            assert {indexed} == wanted
            version = store.row(ref)
            attempts.append(version[0] if version else None)

            if version is None:
                return GapFillResult(False, defer_until=frozenset({readiness}))

            db.execute("INSERT INTO indexed_versions VALUES (?)", (version[0],))

            return GapFillResult(True)

        planner = _make_session(store).planner
        driver = SimpleNamespace(execute=store.execute, observe=observe)
        session = Session(planner, PlanTracker(driver), SimpleNamespace(fill=fill))
        proposed = session.propose(
            f"create a new version of asset {parent} then approve the new version"
        ).plan
        assert ["version/create-version", "version/approve-version"] == proposed.path
        gap = PlannedStep(
            StepKind.GAP,
            StepRole.REQUIREMENT,
            "index the new version",
            (),
            facts=frozenset({indexed}),
        )

        assert store.row(ref) is None
        events = session.start_plan(replace(proposed, steps=(gap, *proposed.steps)))

        assert present(session.state).status is PlanStatus.DONE
        version = store.row(ref)
        assert version is not None
        assert [None, version[0]] == attempts
        assert [("create_version", version[0]), ("approve", version[0])] == store.actions
        assert [
            (EventKind.GAP_DEFERRED, 0),
            (EventKind.RAN, 1),
            (EventKind.GAP_FILLED, 0),
            (EventKind.RAN, 2),
        ] == [
            (event.kind, event.step)
            for event in events
            if event.kind in {EventKind.GAP_DEFERRED, EventKind.GAP_FILLED, EventKind.RAN}
        ]
