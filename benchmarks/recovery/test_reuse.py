"""Offline design experiment. Run explicitly with pytest -s benchmarks/recovery."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable

    from clew.loader import LoadResult
    from clew.model import Scenario
    from clew.tracking import TrackerState


from collections import Counter
from dataclasses import replace
from itertools import product

import pytest

from clew.binding import bind_step, slots_of
from clew.loader import check_scenario_text
from clew.model import Fact, ObservedState, Pin, Step, Target, WidgetChange, WidgetChangeKind
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.plugins import DriverError
from clew.tracking import PlanStatus, PlanTracker
from clew.vocabulary import default_vocabulary

VALUES = {"shot": "sh0030", "frames": "1-10", "preset": "preview"}
INPUTS = tuple(VALUES)
LAYOUT = """__version__: "1.0.0"
start: [render]
steps:
  configure: {action: render/preset}
  submit: {action: render/submit}
"""
FEATURE = """# __version__: 1.0.0
Feature: Render
  Scenario Outline: Submit a job
    # step: configure
    When configure "<preset>"
    Then preset "<preset>" is selected

    # step: submit
    Given shot "<shot>" is selected
    And frames "<frames>" is selected
    {preset}
    When submit
    {result}

    Examples:
      | shot | frames | preset |
      | demo | 1-2    | sample |
"""
PRESETS = {
    "exact": 'And preset "<preset>" is selected',
    "any": "And a preset is selected",
    "missing": "",
}
RESULTS = {
    "none": "",
    "generic": "Then a job exists",
    "settings": 'Then job for "<shot>" "<frames>" "<preset>" exists',
    "attempt": 'Then submission "a17" exists',
}


class MutableExecutor(Protocol):
    """A driver whose `execute` can be replaced."""
    execute: Callable[[Step], None]


class RenderDriver:
    """Capture actual settings at dispatch, independent of what the scenario asserts."""

    def __init__(self, current: dict[str, str], pinned: bool = False) -> None:
        """Start from the `current` selection, optionally with the preset pinned."""
        self.current = current
        self.evidence: set[Fact] = set()
        self.pinned = pinned
        self.submissions: list[dict[str, str]] = []
        self.actions: list[str] = []

    def observe(self) -> ObservedState:
        """Report the selection, collected evidence and any pin."""
        pins = frozenset({Pin(Target("render", "preset"))}) if self.pinned else frozenset()
        facts = {Fact.of("selected", **{k: v}) for k, v in self.current.items()}

        return ObservedState(
            visible=frozenset({"render"}),
            facts=frozenset(facts | self.evidence),
            pins=pins,
        )

    def execute(self, step: Step) -> None:
        """Apply a `configure` step, or record the settings of a `submit`."""
        self.actions.append(step.id)

        if step.id == "configure":
            self.current.update(next(iter(step.results_in)).kwargs)
        else:
            assert "submit" == step.id
            self.submissions.append(self.current.copy())


class _RepeatDecision:
    """Isolated policy model for a previously attempted action, independent of QML."""

    def __init__(self, known: bool, protected: bool, wording: bool, bound: bool) -> None:
        """Start a paused run, choosing which question it asks from the four flags."""
        self.question: str | None = None
        self.writes = 0
        self.status = "paused"

        if not known:
            self.question = "unknown"
        elif protected:
            self.question = "custom" if wording and bound else "generic"

    def handle(self, event: str, linked: bool, blocked: bool) -> None:
        """Only a current confirmation may authorize one new attempt."""
        if self.status != "paused" or event in {"review", "stale"}:
            return

        if event == "no":
            self.status = "declined"
        elif linked:
            self.status = "reused"
        elif blocked:
            self.status = "blocked"
        elif (event == "yes" and self.question) or (event == "next" and not self.question):
            self.writes += 1
            self.status = "attempted"


def load(preset: str, result: str) -> LoadResult:
    """Use real vocabulary rules, including a host that can link an attempt to a job."""
    vocabulary = default_vocabulary()
    vocabulary.define("a job exists", "job()")
    vocabulary.define('submission "{id}" exists', "submitted(attempt={id})")
    vocabulary.define(
        'job for "{shot}" "{frames}" "{preset}" exists',
        "render(shot={shot}, frames={frames}, preset={preset})",
    )

    return check_scenario_text(
        FEATURE.format(preset=PRESETS[preset], result=result),
        LAYOUT,
        vocabulary=vocabulary,
        require_version=True,
    )


def scenario_for(preset: str, result: str) -> Scenario:
    """Load the render scenario for a preset and an expected result."""
    loaded = load(preset, RESULTS[result])
    assert loaded.scenario, loaded.diagnostics

    return loaded.scenario


def start(
    scenario: Scenario, driver: RenderDriver, stepwise: bool = False
) -> tuple[PlanTracker, TrackerState]:
    """Start a two-step render plan and return the tracker with its first state."""
    steps = tuple(
        PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (i,), "render", step)
        for i, step in enumerate(scenario.steps)
    )
    tracker = PlanTracker(driver, library={"render": scenario}, stepwise=stepwise)

    return tracker, tracker.start(Plan(("configure", "submit"), steps, 0.0), VALUES)


def finish(tracker: PlanTracker, state: TrackerState) -> None:
    """Leave errors, questions and gaps open. Advance only an active plan."""
    for _ in range(8):
        if state.status != PlanStatus.ACTIVE:
            return

        tracker.tick(state)

    pytest.fail("did not settle")


def test_jump_to_submit() -> None:
    """Each case starts with no prior write. Only the requested preset is valid."""
    outcomes: Counter[tuple[str, str]] = Counter()

    for definition, current, pinned, stepwise, restored, detour in product(
        PRESETS,
        ("preview", "final", None),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
    ):
        driver = RenderDriver(dict(VALUES), pinned)
        tracker, state = start(scenario_for(definition, "none"), driver, stepwise)

        if detour:
            tracker.pause(state, "changed screen")

        if current is None:
            del driver.current["preset"]
        else:
            driver.current["preset"] = current

        if restored:
            state = state.from_dict(state.to_dict())

        tracker.jump(state, 1)
        finish(tracker, state)

        if not driver.submissions:
            outcome = "blocked"
        elif driver.submissions == [VALUES]:
            outcome = "correct"
        else:
            outcome = "wrong"

        outcomes[definition, outcome] += 1
        assert not pinned or "configure" not in driver.actions

        if definition == "exact":
            assert outcome == ("blocked" if pinned and current != "preview" else "correct")

    print("Forward jumps", outcomes)


def test_output_slot_today() -> None:
    """A new result placeholder is still treated as an Examples input."""
    loaded = load("exact", 'Then submission "<job>" exists')
    assert not loaded.scenario
    assert any("<job>" in str(d) and "Examples" in str(d) for d in loaded.diagnostics)


def test_existing_tracker_replay() -> None:
    """Compare live evidence with an independent record that a write actually occurred."""
    outcomes: Counter[tuple[str, str]] = Counter()

    for result, evidence, changed, restored, stepwise in product(
        RESULTS, ("ours", "other", "lost"), (False, True), (False, True), (False, True)
    ):
        driver = RenderDriver(dict(VALUES))
        tracker, state = start(scenario_for("exact", result), driver, stepwise)
        tracker.jump(state, 1)
        finish(tracker, state)
        assert [VALUES] == driver.submissions

        if evidence != "lost":
            driver.evidence.update(
                {
                    Fact.of("job"),
                    Fact.of("render", **VALUES),
                    Fact.of("submitted", attempt="a17" if evidence == "ours" else "a99"),
                }
            )

        if changed:
            driver.current["preset"] = "final"

        if restored:
            state = state.from_dict(state.to_dict())

        tracker.jump(state, 1)
        finish(tracker, state)

        if len(driver.submissions) > 1:
            outcome = "duplicate"
        elif state.status == PlanStatus.DONE:
            outcome = "verified" if evidence == "ours" else "false skip"
        else:
            outcome = "held"

        outcomes[result, outcome] += 1

    print("Revisit after dispatch", outcomes)


def test_compare_input_rules() -> None:
    """Enumerate independent app truth and incomplete host evidence for one prior attempt."""
    # Each state varies the current request independently of the original app settings.
    # A new user request must never inherit a previous result, even for identical inputs.
    counts: Counter[tuple[str, str, str]] = Counter()

    for definition in PRESETS:
        submit = scenario_for(definition, "none").steps[-1]
        inferred = slots_of(replace(submit, slots=frozenset()))
        assert inferred == (set(INPUTS) if definition == "exact" else {"shot", "frames"})

        for settings, result, scope, actual_preset in product(
            product(("same", "different", "unknown"), repeat=3),
            ("queued", "finished", "foreign", "missing", "ambiguous", "stale", "failed"),
            ("original", "other_step", "new_request"),
            ("preview", "final", None),
        ):
            original = dict(VALUES, preset=actual_preset)
            requested = {
                name: VALUES[name] if value == "same" else "changed"
                for name, value in zip(INPUTS, settings, strict=True)
                if value != "unknown"
            }
            # The host can attest the effective inputs and identify a particular operation.
            linked = scope == "original" and result in {"queued", "finished"}
            expected = linked and settings == ("same",) * 3 and actual_preset == "preview"
            compared = {
                "explicit": INPUTS,
                "given": inferred,
                "given+host": set(original) | inferred,
            }

            for rule, keys in compared.items():
                same = all(requested.get(k) and requested[k] == original.get(k) for k in keys)
                reuse = linked and same
                decision = (
                    ("reuse" if expected else "unsafe")
                    if reuse
                    else ("miss" if expected else "hold")
                )
                counts[definition, rule, decision] += 1

                if rule != "given" or definition == "exact":
                    assert reuse == expected

    print("Inferred vs explicit", counts)


def test_indistinguishable_jobs() -> None:
    """Two identical settings cannot disambiguate two real writes to different jobs."""
    driver = RenderDriver(dict(VALUES))
    driver.evidence = {Fact.of("render", **VALUES)}
    first = driver.observe()
    # The host exposes the same fact after replacing the original with someone else's job.
    original_id, other_id = "42", "43"
    second = driver.observe()
    assert first == second and original_id != other_id
    assert Fact.of("submitted", job=original_id) != Fact.of("submitted", job=other_id)


def _verified_driver() -> RenderDriver:
    """Make a driver whose submit records evidence of its own success."""
    driver = RenderDriver(dict(VALUES))
    original = driver.execute

    def execute(
        step: Step, driver: RenderDriver = driver, original: Callable[[Step], None] = original
    ) -> None:
        original(step)
        driver.evidence.update(step.results_in)

    cast(MutableExecutor, driver).execute = execute

    return driver


def test_completed_revisit() -> None:
    """Unlike the delayed write experiment, the first submit has verified success."""
    counts: Counter[tuple[str, str, str]] = Counter()

    for result, evidence, restored, stepwise, detour in product(
        ("settings", "attempt"),
        ("ours", "other", "lost"),
        (False, True),
        (False, True),
        (False, True),
    ):
        driver = _verified_driver()
        tracker, state = start(scenario_for("exact", result), driver, stepwise)
        tracker.jump(state, 1)
        finish(tracker, state)
        assert state.status == PlanStatus.DONE and driver.submissions == [VALUES]

        if restored:
            state = state.from_dict(state.to_dict())

        if detour:
            driver.current["preset"] = "final"

        if evidence == "lost":
            driver.evidence.clear()
        elif evidence == "other":
            driver.evidence = {Fact.of("render", **VALUES), Fact.of("submitted", attempt="a99")}

        tracker.jump(state, 1)
        finish(tracker, state)
        assert state.status == PlanStatus.DONE
        outcome = "repeat" if len(driver.submissions) > 1 else "skip"
        counts[result, evidence, outcome] += 1

    print("Confirmed revisit", counts)


def test_facts_do_not_distinguish_a_new_request() -> None:
    """A prior matching record can hide a deliberate second action."""
    driver = RenderDriver(dict(VALUES))
    driver.evidence = {Fact.of("render", **VALUES)}
    tracker, state = start(scenario_for("exact", "settings"), driver)
    tracker.jump(state, 1)
    finish(tracker, state)
    print("Fresh request with matching job", state.status, driver.submissions)


def test_slot_sources() -> None:
    """A tip and a write's output are both in slots_of but neither is a required input."""
    feature = FEATURE.format(
        preset=PRESETS["exact"],
        result='Then job "<job>" is selected',
    ).replace("When submit", 'When submit\n      """\n      <hint>\n      """')
    feature = feature.replace("| preset |", "| preset | hint | job |").replace(
        "| sample |", "| sample | hello | demo-job |"
    )
    loaded = check_scenario_text(feature, LAYOUT)
    assert loaded.scenario, loaded.diagnostics
    submit = loaded.scenario.steps[-1]
    assert {*INPUTS, "hint", "job"} == slots_of(submit)
    inputs = slots_of(replace(submit, slots=frozenset(), action_tip=None, results_in=frozenset()))
    assert inputs == set(INPUTS)


def test_open_panel_is_not_a_receipt() -> None:
    """Observing a result panel can suppress a step even when no job was created."""
    scenario = scenario_for("exact", "none")
    driver = RenderDriver(dict(VALUES))

    step = replace(
        scenario.steps[-1],
        changes=(WidgetChange(WidgetChangeKind.SHOW, "render"),),
    )
    tracker, state = start(replace(scenario, steps=(*scenario.steps[:-1], step)), driver)
    tracker.jump(state, 1)
    finish(tracker, state)
    print("Open panel without a job", state.status, driver.submissions)


def test_real_submit_retry_after_error() -> None:
    """Check both pre-dispatch and post-dispatch faults with the real tracker."""

    class FaultDriver(RenderDriver):
        fault: str | None = None

        def observe(self) -> ObservedState:
            if self.fault == "before" or (self.fault == "after" and self.submissions):
                self.fault = None

                raise DriverError("lost observation")

            return super().observe()

        def execute(self, step: Step) -> None:
            super().execute(step)

            if self.fault == "inside":
                self.fault = None

                raise DriverError("driver failed after click")

    for fault in ("before", "inside", "after"):
        driver = FaultDriver(dict(VALUES))
        driver.fault = fault
        tracker, state = start(scenario_for("exact", "none"), driver)
        tracker.jump(state, 1)
        assert state.status == PlanStatus.ERROR
        tracker.tick(state)
        print(fault, len(driver.submissions), "submissions")


def test_result_then_is_not_always_a_new_output() -> None:
    """A result can describe an input. Do not promote every Then slot to generated."""
    configure = scenario_for("exact", "none").steps[0]
    # wanna-split: ignore[WS204] # these asserts are what the test checks
    assert {"preset"} == slots_of(configure)
    assert {"preset": "<preset>"} == next(iter(configure.results_in)).kwargs
    assert configure.action is not None
    assert "<preset>" in configure.action


def _check_sequence(
    flags: tuple[bool, ...], arrival: int | None, actions: tuple[str, ...]
) -> str:
    """Run one action sequence, assert it writes at most once, and return the end status."""
    known, protected, wording, bound, blocked = flags
    model = _RepeatDecision(known, protected, wording, bound)

    if not known:
        assert "unknown" == model.question
    elif protected:
        assert model.question == ("custom" if wording and bound else "generic")
    else:
        assert model.question is None

    for index, action in enumerate(actions):
        linked = arrival is not None and index >= arrival
        before = model.writes
        model.handle(action, linked, blocked)

        if model.writes > before:
            assert not blocked and not linked and "no" not in actions[:index]
            assert action == ("yes" if protected or not known else "next")

        assert model.writes <= 1

    return model.status


def test_confirmation_sequences() -> None:
    """Exhaust short sequences including double clicks and late updates on the second call."""
    # wanna-split: ignore[WS201] # the loop over cases is the test itself
    events = ("review", "check", "yes", "no", "stale", "next")
    counts: Counter[str] = Counter()

    for flags, arrival, actions in product(
        product((False, True), repeat=5),
        (0, 1, 2, None),
        product(events, repeat=3),
    ):
        counts[_check_sequence(flags, arrival, actions)] += 1

    print("Decision model only", counts)


def _observed_updates(delay: bool, records: str) -> list[list[tuple[str, str]]]:
    """List the (attempt, job) records the host sees at each observation."""
    jobs = []

    if records in {"unique", "two", "unrelated"}:
        jobs.append(("a17", "42"))

    if records == "two":
        jobs.append(("a17", "43"))

    if records in {"foreign", "unrelated"}:
        jobs.append(("a99", "99"))

    updates = [[], jobs] if delay else [jobs]

    return updates


def test_bind_verified_output_without_yaml() -> None:
    """Prototype output binding at the host boundary, independent of the loader."""
    vocabulary = default_vocabulary()
    vocabulary.define('render job "{job}" is created', "created(job={job})")
    receipt = vocabulary.parse('render job "<job>" is created')
    next_step = Step("inspect", explanation_target=Target("monitor", "row[<job>]"))
    kinds = ("driver", "manual", "filler")
    outcomes: Counter[tuple[str, str]] = Counter()

    for source, delay, records, setting, active in product(
        kinds,
        (False, True),
        ("unique", "missing", "foreign", "two", "unrelated"),
        ("same", "changed", "unknown"),
        ("queued", "finished", "failed"),
    ):
        # Source and delay change when the same evidence is visible. Neither is proof.
        expected = {"shot": "sh0030", "preset": "preview", "frames": "1-10"}
        actual = dict(expected)

        if setting == "changed":
            actual["preset"] = "final"

        if setting == "unknown":
            del actual["preset"]

        updates = _observed_updates(delay, records)

        for observed in updates:
            # Only the host can attest which operation produced an observed record.
            facts = {
                Fact.of("created", job=job)
                for attempt, job in observed
                if attempt == "a17" and actual == expected and active != "failed"
            }
            matches = [f for f in facts if f.name == receipt.name]

            if not observed:
                assert not matches

        if len(matches) == 1:
            bound = bind_step(next_step, matches[0].kwargs)
            assert "monitor/row[42]" == str(bound.explanation_target)
            outcome = "follow" if active == "queued" else "complete"
        else:
            outcome = "hold"

        eligible = records in {"unique", "unrelated"} and setting == "same" and active != "failed"
        assert (outcome != "hold") == eligible
        outcomes[source, outcome] += 1

    print("Host output prototype", outcomes)


def test_absent_host_keys() -> None:
    """Compare a missing key with a known missing value. All jobs have a verified identity."""
    totals: Counter[tuple[str, str]] = Counter()

    for definition in PRESETS:
        step = scenario_for(definition, "none").steps[-1]
        inferred = slots_of(replace(step, slots=frozenset()))

        for mask, request in product(
            product((False, True), repeat=3),
            product(("same", "changed", "unknown"), repeat=3),
        ):
            reported = {k: VALUES[k] for k, supplied in zip(INPUTS, mask, strict=True) if supplied}
            wanted = {
                k: VALUES[k] if state == "same" else "different"
                for k, state in zip(INPUTS, request, strict=True)
                if state != "unknown"
            }
            # Every field matters in this fixture, independent of what the host exposes.
            complete = all(mask)
            correct = request == ("same",) * 3
            keys = inferred | reported.keys()
            permissive = all(k in reported and reported[k] == wanted.get(k) for k in keys)
            explicit = all(k in reported and reported[k] == wanted.get(k) for k in INPUTS)
            guarded = complete and permissive
            assert explicit == guarded == (complete and correct)

            if permissive != explicit:
                assert definition in {"any", "missing"}
                assert (True, True, False) == mask
                assert ("same", "same") == request[:2]
                totals[definition, request[2]] += 1

    print("Explicit list changes the answer", totals)
    assert 6 == sum(totals.values())


def test_when_identity_fields_matter() -> None:
    """Settings and display fields may both be bound. Enumerate which ones affect the job."""
    totals: Counter[tuple[str, str]] = Counter()
    names = (*INPUTS, "caption")

    for relevant, changed in product(product((False, True), repeat=4), repeat=2):
        # All values are independently recorded at execution and available on revisit.
        # The host knows the old job but lacks metadata about which fields affect it.
        essential = {k for k, needed in zip(names, relevant, strict=True) if needed}
        differences = {k for k, new in zip(names, changed, strict=True) if new}
        expected = not (essential & differences)

        for name, fields in (
            ("submit inputs", set(INPUTS)),
            ("all fields", set(names)),
            ("author list", essential),
        ):
            reuse = not (fields & differences)

            if reuse != expected:
                totals[name, "unsafe" if reuse else "unnecessary pause"] += 1

    print("Dependency choices", totals)
    assert not any(rule == "author list" for rule, _ in totals)


def test_output_name_cannot_select_a_record() -> None:
    """One required output name is shared by all matching records."""
    vocab = default_vocabulary()
    vocab.define('render job "{job}" is created', "created(job={job})")
    receipt = vocab.parse('render job "<job>" is created')

    for job_ids in [(), ("42",), ("42", "43")]:
        candidates = [Fact.of("created", job=job) for job in job_ids]
        inferred = [job for job in candidates if job.kwargs.keys() == receipt.kwargs.keys()]
        explicit = [job for job in candidates if job.kwargs.keys() == {"job"}]
        assert inferred == explicit == candidates
