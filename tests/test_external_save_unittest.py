"""Offline integration test for a DCC save observed by a host."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from clew import (
    Fact,
    ObservedState,
    Planner,
    Scenario,
    SearchIndex,
    Step,
    Vocabulary,
    load_scenario,
)
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.plugins import GapFillResult
from clew.session import Session
from clew.tracking import EventKind, PlanStatus, PlanTracker, QuestionKind, TrackingConfig


class TextureHost:
    """Fake asset app whose texture appears only after an outside save."""

    def __init__(self, directory: Path) -> None:
        """Watch ``directory`` for saved texture files."""
        self.directory = directory
        self.edit: str | None = None
        self.versions: dict[str, str] = {}
        self.registered: list[str] = []
        self.launched: list[str] = []
        self.indexed: dict[str, str] = {}
        self.completed_independent_work = False

    def execute(self, step: Step) -> None:
        """Open the editor or register the saved texture."""
        if step.id == "open-photoshop":
            self.edit = "chair-edit"
            self.launched.append(self.edit)
        elif step.id == "register-texture":
            assert self.edit is not None
            indexed = Fact.of("indexed", edit=self.edit)
            source = self.indexed if indexed in step.requires else self.versions
            self.registered.append(source[self.edit])
        elif step.id == "check-instructions":
            self.completed_independent_work = True
        elif step.id == "find-catalog-texture":
            assert self.edit is not None
            self.indexed[self.edit] = "chair-v2-from-curated-lookup"
        else:
            raise AssertionError(step.id)

    def refresh(self) -> None:
        """Read the saved texture versions from disk."""
        self.versions = {
            save.stem: save.read_text(encoding="utf-8") for save in self.directory.glob("*.saved")
        }

    def observe(self) -> ObservedState:
        """Report a fact for each saved and each indexed edit."""
        return ObservedState(
            visible=frozenset({"asset"}),
            facts=(
                frozenset(Fact.of("texture_saved", edit=edit) for edit in self.versions)
                | frozenset(Fact.of("indexed", edit=edit) for edit in self.indexed)
            ),
        )


class ExternalSaveTest(TestCase):
    """Test that a plan waits for a texture saved outside the app."""

    def test_authored_requirement_waits_for_photoshop_save(self) -> None:
        """Wait for the Photoshop save required by the scenario."""
        for source in ("poll", "sse", "button"):
            for auto_continue in (False, True):
                with (
                    self.subTest(source=source, auto_continue=auto_continue),
                    TemporaryDirectory() as temp,
                ):
                    self.check_workflow(Path(temp), source, auto_continue)

    def check_workflow(self, directory: Path, source: str, auto_continue: bool) -> None:
        """Run the texture plan, delivering the save through ``source``."""
        scenario = _load_texture_scenario(directory)
        host = TextureHost(directory)
        tracker = PlanTracker(host, config=TrackingConfig(async_facts=("texture_saved",)))
        state = tracker.start(_texture_plan(*scenario.steps))
        tracker.run(state)
        self.assertEqual(state.status, PlanStatus.WAITING)
        self.assertEqual(state.waiting_for, {Fact.of("texture_saved", edit="chair-edit")})
        self.assertEqual(host.launched, ["chair-edit"])

        def refresh(trigger: str) -> None:
            if trigger != source:
                return

            host.refresh()
            events = tracker.tick(state)

            if auto_continue and any(event.kind is EventKind.RESUME_OFFERED for event in events):
                tracker.answer(state, True)
                tracker.run(state)

        (directory / "chair-older-edit.saved").write_text("chair-v1", encoding="utf-8")
        refresh(source)
        self.assertEqual(state.status, PlanStatus.WAITING)
        self.assertEqual(host.registered, [])

        (directory / "chair-edit.saved").write_text("chair-v2", encoding="utf-8")
        tracker.tick(state)
        self.assertEqual(state.status, PlanStatus.WAITING)
        self.assertEqual(host.registered, [])
        refresh(source)

        if not auto_continue:
            self.assertEqual(state.status, PlanStatus.OFFERED)
            self.assertEqual(host.registered, [])
            tracker.answer(state, True)
            tracker.run(state)

        refresh(source)
        self.assertEqual(state.status, PlanStatus.DONE)
        self.assertEqual(host.launched, ["chair-edit"])
        self.assertEqual(host.registered, ["chair-v2"])

    def test_skip_wait_rechecks_downstream_requirements(self) -> None:
        """Recheck downstream requirements even when the wait can be skipped."""
        for outcome in (
            "independent",
            "already-indexed",
            "curated",
            "recover",
            "ask",
            "unverified",
            "wait",
            "defer",
        ):
            with self.subTest(outcome=outcome), TemporaryDirectory() as temp:
                self.check_skip(Path(temp), outcome)

    def check_skip(self, directory: Path, outcome: str) -> None:
        """Skip the save wait and check the result for the given ``outcome``."""
        saved = Fact.of("texture_saved", edit="chair-edit")
        indexed = Fact.of("indexed", edit="chair-edit")
        host = TextureHost(directory)
        catalog = Step("find-catalog-texture", results_in=frozenset({indexed}))
        library = {"catalog": Scenario("catalog", (catalog,))} if outcome == "curated" else None
        tracker = PlanTracker(
            host,
            config=TrackingConfig(async_facts=("texture_saved",)),
            library=library,
        )
        requests = []

        def fill(facts: frozenset[Fact], intent: str, pins: object) -> GapFillResult:
            requests.append(facts)

            if outcome == "recover":
                host.indexed["chair-edit"] = "chair-v2-from-catalog"

                return GapFillResult(True)

            if outcome == "unverified":
                return GapFillResult(True)

            if outcome == "defer":
                if "chair-edit" not in host.versions:
                    return GapFillResult(False, defer_until=frozenset({saved}))

                host.indexed["chair-edit"] = host.versions["chair-edit"]

                return GapFillResult(True)

            return GapFillResult(False, detail="Supply a texture version from the catalog.")

        planner_library = {"example": Scenario("example", (Step("open", action="Open it"),))}
        session = Session(
            Planner(planner_library, SearchIndex.build(planner_library)),
            tracker,
            SimpleNamespace(fill=fill),
        )

        if outcome == "independent":
            downstream = Step("check-instructions")
        elif outcome == "wait":
            downstream = Step("register-texture", requires=frozenset({saved}))
        else:
            downstream = Step("register-texture", requires=frozenset({indexed}))

        session.start_plan(
            _texture_plan(
                Step("open-photoshop"),
                Step(
                    "wait-for-save",
                    results_in=frozenset({saved}),
                    wait_for_result=True,
                ),
                downstream,
            )
        )
        state = session.state
        assert state is not None
        self.assertEqual(state.status, PlanStatus.WAITING)
        self.assertEqual(requests, [])

        if outcome == "already-indexed":
            host.indexed["chair-edit"] = "chair-v2-already-visible"

        if outcome == "recover":
            tracker.pause(state, "user opened a different view")

        events = session.jump_to(2)
        skipped = [event.step for event in events if event.kind is EventKind.SKIPPED]
        self.assertIn(1, skipped)
        self.assertEqual(host.launched, ["chair-edit"])

        if outcome == "independent":
            self.assertTrue(host.completed_independent_work)
            self.assertEqual(requests, [])
        elif outcome in ("recover", "already-indexed", "curated"):
            self.assertEqual(requests, [{indexed}] if outcome == "recover" else [])
            self.assertEqual(host.registered, [host.indexed["chair-edit"]])
        elif outcome in ("wait", "defer"):
            self.assertEqual(requests, [{indexed}] if outcome == "defer" else [])
            self.assertEqual(state.status, PlanStatus.WAITING)

            if outcome == "defer":
                self.assertEqual(state.deferred[state.steps[2].key], {saved})
            else:
                self.assertEqual(state.waiting_for, {saved})

            self.assertEqual(host.registered, [])
            (directory / "chair-edit.saved").write_text("chair-v2", encoding="utf-8")
            host.refresh()
            session.advance()

            if outcome == "wait":
                session.answer(True)
            else:
                self.assertEqual(requests, [{indexed}, {indexed}])

            self.assertEqual(host.registered, ["chair-v2"])
        else:
            self.assertEqual(requests, [{indexed}])
            self.assertEqual(state.status, PlanStatus.ASKING)
            assert state.question is not None
            self.assertEqual(state.question.kind, QuestionKind.GAP_UNVERIFIED)
            self.assertIn(str(indexed), state.question.text)

            if outcome == "ask":
                self.assertIn("Supply a texture version", state.question.text)

            self.assertEqual(host.registered, [])
            host.indexed["chair-edit"] = "chair-v2-supplied-by-user"
            session.recheck_gap()
            self.assertEqual(host.registered, ["chair-v2-supplied-by-user"])

        self.assertEqual(state.status, PlanStatus.DONE)


def _texture_plan(*steps: Step) -> Plan:
    return Plan(
        (),
        tuple(
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (), "texture", step)
            for step in steps
        ),
        0,
    )


def _load_texture_scenario(directory: Path) -> Scenario:
    """Write the texture registration scenario into ``directory`` and load it."""
    feature = directory / "texture.feature"
    feature.write_text(
        "Feature: Register a texture\n"
        "  Scenario: Save the chair texture externally\n"
        "    # step: open-photoshop\n"
        "    When the user opens Photoshop for the chair\n"
        "    # step: register-texture\n"
        '    Given the texture for edit "chair-edit" has been saved\n'
        "    When the user registers the saved texture\n",
        encoding="utf-8",
    )
    feature.with_suffix(".layout.yaml").write_text(
        "start: [asset]\n"
        "steps:\n"
        "  open-photoshop:\n"
        "    action: asset/open_photoshop\n"
        "  register-texture:\n"
        "    action: asset/register_texture\n",
        encoding="utf-8",
    )
    vocabulary = Vocabulary()
    vocabulary.define(
        'the texture for edit "{edit}" has been saved',
        "texture_saved(edit={edit})",
    )

    return load_scenario(feature, vocabulary=vocabulary)
