"""Spans and state-change events: what ClewKit emits, checked with an in-memory exporter."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, record

if TYPE_CHECKING:
    from benchmarks.splitter.generalization.production import ProductionResult
    from pytestqt.qtbot import QtBot


from itertools import pairwise
from pathlib import Path

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from clew.authoring import AuthoringTools, folder_sink
from clew.cli import main
from clew.loader import load_library
from clew.telemetry import extract_context, span, state_change, trace_carrier
from clew.thresholds import ThresholdTest, run_thresholds
from test_thresholds import project as threshold_project  # noqa: F401 - pytest fixture

_EXPORTER = InMemorySpanExporter()


@pytest.fixture(scope="session", autouse=True)
def _provider() -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(_EXPORTER))
    trace.set_tracer_provider(provider)


def finished() -> list[ReadableSpan]:
    return list(_EXPORTER.get_finished_spans())


def names() -> list[str]:
    return [s.name for s in finished()]


def test_visibility_discovery_reports_kept_and_hidden_cases(tmp_path: Path) -> None:
    """Report both visible and excluded cases during discovery."""
    from clew.testing import discover_scenario_tests

    for name, tag in (("kept", ""), ("hidden", "@hide:test\n")):
        (tmp_path / f"{name}.feature").write_text(
            f"{tag}Feature: {name}\n  Scenario: {name}\n    # step: inspect\n",
            encoding="utf-8",
        )
        (tmp_path / f"{name}.layout.yaml").write_text(
            "steps: {inspect: {}}\n",
            encoding="utf-8",
        )
    _EXPORTER.clear()
    assert [case.id for case in discover_scenario_tests(tmp_path)] == ["kept"]
    [selection] = [s for s in finished() if s.name == "clew.visibility.filter"]
    [discovery] = [s for s in finished() if s.name == "clew.testing.discover"]
    assert selection.parent == discovery.context
    assert (
        selection.attributes
        == discovery.attributes
        == {
            "clew.feature": "test",
            "clew.kept.count": 1,
            "clew.hidden.count": 1,
        }
    )


def test_compiling_field_names_is_nested_in_matching() -> None:
    """Nest field compilation inside the matching trace."""
    from clew import ObservedState, Planner, Scenario, SearchIndex, Step, Target

    step = Step(
        "look",
        look="the user looks at pressure",
        explanation_target=Target("meter"),
        phrases=("check the ambient pressure",),
    )
    library = {"gauge": Scenario("Telemetry gauge", (step,))}
    planner = Planner(library, SearchIndex.build(library))
    _EXPORTER.clear()
    for _ in range(2):
        assert planner.plan_request("read ambient pressure right now", ObservedState()).path == [
            "gauge/look"
        ]
    [compiled] = [s for s in finished() if s.name == "clew.phrases.compile_commands"]
    assert any(s.name == "clew.phrases.match" and compiled.parent == s.context for s in finished())


def test_conversation_benchmark_checks_the_original_data_and_retries(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check conversation benchmark input and retry behavior."""
    import csv

    from benchmarks.splitter.generalization.conversation_run import measure

    _EXPORTER.clear()
    measure(1)
    rows = csv.DictReader(capsys.readouterr().out.splitlines(), delimiter="\t")
    results = {row["group"]: row for row in rows}
    assert sum(int(r["requests"]) for r in results.values()) == 184
    assert results["sequence"]["local"] == "16"
    assert results["uncertain sequence"]["host"] == "16"
    assert results["withdrawn"]["cancelled"] == "24"
    assert int(results["rambling"]["local"]) + int(results["rambling"]["recovered"]) == 24
    [run] = [s for s in finished() if s.name == "clew.bench.conversation"]
    [data] = [s for s in finished() if s.name == "clew.bench.conversation_samples"]
    assert run.attributes and run.attributes["clew.repeat"] == 1
    assert data.parent == run.context


def test_outcome_report_records_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Trace the creation of an outcome report."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from benchmarks.splitter.generalization.fixtures import Fixture
    from benchmarks.splitter.generalization.outcome_run import save_trials

    from clew.evaluation import Case

    def trial(f: Fixture, *, with_session: bool, include_start: bool) -> ProductionResult:
        return {"case": f.case.name, "grade": "stopped", "ms": 0}

    _EXPORTER.clear()
    output = tmp_path / "report.jsonl"
    save_trials(output, {"example": [Fixture("example", Case("one", "one", (), ()), ())]}, trial)
    [written] = [s for s in finished() if s.name == "clew.bench.outcomes"]
    assert written.attributes["clew.path"] == str(output)
    assert any(e.name == "clew.state.change" for e in written.events)
    assert output.is_file()


def test_compare_identical_screens_and_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compare matching screens and actions without inventing differences."""
    import json

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from benchmarks.splitter.generalization.outcome_run import compare_runs

    row = dict(
        group="group",
        suite="",
        case="demo",
        dataset="original",
        request="open",
        supported=True,
        initial={},
        result="automatic",
        executed=["open"],
        ms=2,
        match_ms=1,
    )
    before, after = tmp_path / "before", tmp_path / "after"
    before.write_text(json.dumps(row), encoding="utf-8")
    after.write_text(json.dumps(dict(row, ms=3)), encoding="utf-8")
    _EXPORTER.clear()
    compare_runs(before, after, tmp_path / "audit.tsv")
    [report] = [s for s in finished() if s.name == "clew.bench.compare_outcomes"]
    reads = [s for s in finished() if s.name == "clew.bench.read_outcomes"]
    assert len(reads) == 2 and all(s.parent == report.context for s in reads)
    assert any(e.name == "clew.state.change" for e in report.events)
    changes: tuple[dict[str, object], ...] = (
        dict(initial={"folder": "F2"}),
        dict(executed=[]),
        dict(result="review"),
    )
    for change in changes:
        after.write_text(json.dumps({**row, **change}), encoding="utf-8")
        with pytest.raises(ValueError):
            compare_runs(before, after, tmp_path / "invalid.tsv")
    assert not (tmp_path / "invalid.tsv").exists()


def test_refinement_traces_validation_and_evaluation(tmp_path: Path) -> None:
    """Trace both validation and evaluation of refinements."""
    from clew.refinement import Refinement
    from test_refinement import FEATURE, LAYOUT, make_study

    _, _, config = make_study(tmp_path)
    _EXPORTER.clear()
    runner = Refinement.from_config(config)
    runner.start()
    report = runner.iterate("baseline", {"shot": (FEATURE, LAYOUT)})
    runner.compare([("baseline", None), (str(report["run_id"]), None)])
    runner.apply(str(report["run_id"]))
    assert {
        "clew.refinement.load_config",
        "clew.refinement.read_inventory",
        "clew.refinement.read_results",
        "clew.refinement.start",
        "clew.refinement.lint",
        "clew.refinement.snapshot",
        "clew.refinement.write_pair",
        "clew.refinement.command",
        "clew.refinement.collect_results",
        "clew.refinement.iterate",
        "clew.refinement.apply",
        "clew.refinement.apply_files",
        "clew.refinement.tutor",
        "clew.refinement.read_tutor",
        "clew.refinement.lock",
        "clew.refinement.visibility",
        "clew.refinement.read_inputs",
        "clew.refinement.compare",
        "clew.refinement.configure",
        "clew.refinement.read_matrix_plan",
        "clew.write.matrix_html",
        "clew.write.agentic_html",
    } <= set(names())


def test_span_records_attributes_and_errors() -> None:
    """Record span attributes and propagate exceptions with error details."""
    _EXPORTER.clear()
    with pytest.raises(ValueError), span("clew.test.work", clew_item_count=3, clew_skip=None):
        raise ValueError("boom")
    (done,) = finished()
    assert done.attributes == {"clew.item.count": 3}
    assert done.status.status_code is trace.StatusCode.ERROR
    assert any(event.name == "exception" for event in done.events)


def test_external_wait_routing_spans() -> None:
    """Trace routing for external wait results."""
    from test_external_waits import ExternalWaitRoutingTest

    _EXPORTER.clear()
    case = ExternalWaitRoutingTest()
    case.setUp()
    case.routing.set_auto_continue("first", True)
    case.publish_save()
    assert {
        "clew.external_waits.register",
        "clew.external_waits.focus",
        "clew.external_waits.auto_continue",
        "clew.external_waits.refresh",
        "clew.external_waits.continue",
    } <= set(names())
    by_name = {record.name: record for record in finished()}
    refresh = by_name["clew.external_waits.refresh"]
    continuation = by_name["clew.external_waits.continue"]
    assert refresh.context is not None and continuation.parent is not None
    assert continuation.parent.span_id == refresh.context.span_id


def test_state_change_is_an_event_and_skips_no_ops() -> None:
    """Emit state events only for actual changes."""
    _EXPORTER.clear()
    with span("clew.test.change"):
        state_change("plan.status", "active", "waiting")
        state_change("plan.status", "waiting", "waiting")
    (done,) = finished()
    (event,) = done.events
    assert event.name == "clew.state.change"
    assert event.attributes is not None
    assert event.attributes["clew.state.before"] == "active"
    assert event.attributes["clew.state.after"] == "waiting"


def test_overlay_explanations_toggle_records_the_user_action(qtbot: QtBot) -> None:
    """Record the user toggling explanations on the overlay."""
    pytest.importorskip("qtpy")
    pytest.importorskip("PySide6")
    from clew.overlay.qt import PlayerOverlay
    from clew.playback import Player
    from fakes_playback import FakeHost

    overlay = PlayerOverlay(Player(FakeHost()), tick_ms=0)
    qtbot.addWidget(overlay)
    _EXPORTER.clear()
    with qtbot.waitSignal(overlay.cues_changed) as changed:
        overlay.explanations_box.click()
    assert changed.args == [False]
    (record,) = finished()
    assert record.name == "clew.overlay.set_explanations"
    assert record.attributes == {"clew.enabled": False}
    assert any(event.name == "clew.state.change" for event in record.events)


def test_extract_context_joins_the_callers_trace() -> None:
    """Join a remote caller's trace using its propagated context."""
    _EXPORTER.clear()
    carrier = {"traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"}
    with extract_context(carrier), span("clew.test.child"):
        pass
    (done,) = finished()
    assert done.context.trace_id == int("0af7651916cd43dd8448eb211c80319c", 16)
    assert done.parent is not None


def test_loading_a_library_spans_the_file_reads(tmp_path: Path) -> None:
    """Trace each scenario file read during library loading."""
    _EXPORTER.clear()
    assert load_library(tmp_path) == {}
    assert "clew.load.library" in names()
    assert "clew.load.find" in names()


def test_threshold_run_traces_observations_and_replies(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> None:
    """Record observations and responses during threshold runs."""
    project = request.getfixturevalue("threshold_project")
    _EXPORTER.clear()
    path = project(host="test_thresholds:host", replies="replies.jsonl")
    run_thresholds(ThresholdTest.load(path), tmp_path / "live", live=True)
    path = project(host="test_thresholds:observing_host")
    run_thresholds(ThresholdTest.load(path), tmp_path / "offline")

    required = {
        "clew.load.thresholds",
        "clew.load.replies",
        "clew.thresholds.connect",
        "clew.thresholds.observe",
        "clew.write.replies_directory",
        "clew.write.reply",
        "clew.write.thresholds",
    }
    assert required <= set(names())
    live, offline = [s for s in finished() if s.name == "clew.thresholds.run"]
    asked = [s for s in finished() if s.name == "clew.plugin.itemize"]
    assert live.context is not None and len(asked) == 2
    assert all(s.context is not None and s.context.trace_id == live.context.trace_id for s in asked)
    [observed] = [s for s in finished() if s.name == "clew.thresholds.observe"]
    assert offline.context is not None and observed.parent is not None
    assert observed.parent.span_id == offline.context.span_id
    scored = [
        s for s in finished() if s.name == "clew.thresholds.score" and s.parent == offline.context
    ]
    assert any(s.attributes and s.attributes["clew.setup"] == "start" for s in scored)


def test_compare_cli_has_a_span(tmp_path: Path) -> None:
    """Trace the comparison command."""
    _EXPORTER.clear()
    assert main(["compare", str(tmp_path), str(tmp_path)]) == 0
    assert "clew.cli.compare" in names()


def test_audit_duplicates_cli_has_a_span(tmp_path: Path) -> None:
    """Trace the duplicate audit command."""
    _EXPORTER.clear()
    assert main(["audit-duplicates", str(tmp_path)]) == 0
    assert "clew.cli.audit-duplicates" in names()


def test_cli_help_map_has_a_span() -> None:
    """Trace generation of the command help map."""
    _EXPORTER.clear()
    with pytest.raises(SystemExit) as exc:
        main(["index", "--help-map"])
    assert exc.value.code == 0
    (done,) = finished()
    assert done.name == "clew.cli.help_map"
    assert done.attributes == {"clew.cli.command": "clew index"}


def test_worker_trace_carrier_preserves_the_sweep_parent() -> None:
    """Connect worker traces to the originating sweep."""
    _EXPORTER.clear()
    with span("clew.test.sweep"):
        carrier = trace_carrier()
    with extract_context(carrier), span("clew.test.worker"):
        pass
    parent, child = finished()
    assert child.parent is not None
    assert child.parent.span_id == parent.context.span_id
    assert child.context.trace_id == parent.context.trace_id


def test_planning_guide_records_a_span() -> None:
    """Trace requests for the planning guide."""
    from clew.index import SearchIndex
    from clew.model import Scenario, Step
    from clew.plan_tools import planning_guide
    from clew.planning import Planner

    library = {"guide": Scenario("guide", steps=(Step("open", action="open the app"),))}
    planner = Planner(library, SearchIndex.build(library))
    _EXPORTER.clear()
    planning_guide(planner)
    selection, guide = finished()
    assert guide.name == "clew.planning.guide"
    assert selection.name == "clew.visibility.filter"
    assert selection.parent == guide.context
    assert selection.attributes == {
        "clew.feature": "guide",
        "clew.kept.count": 1,
        "clew.hidden.count": 0,
    }


def test_saving_a_scenario_spans_the_write_and_logs_the_change(tmp_path: Path) -> None:
    """Record both the file write and the resulting scenario change."""
    _EXPORTER.clear()
    folder_sink(tmp_path)("Open a shot", "Feature: x\n", "feature: x\n")
    write = next(s for s in finished() if s.name == "clew.write.scenario")
    assert [e.name for e in write.events] == ["clew.state.change"]


def test_authoring_tool_calls_have_a_span() -> None:
    """Expose individual authoring tool calls in traces."""
    _EXPORTER.clear()
    AuthoringTools().call("list_records")
    assert "clew.tool.list_records" in names()


def test_ranker_weight_sweep_spans_planning_and_plot_writes(tmp_path: Path) -> None:
    """Trace planning and plot output during a ranking sweep."""
    from clew.evaluation import Case, ranker_weight_effects, write_json
    from clew.index import SearchIndex
    from clew.model import Scenario, Step
    from clew.plotting import try_plot

    library = {"shot": Scenario("Open shot", (Step(id="open", action="Open shot"),))}
    case = Case("shot", "Open shot", ("Open shot",), ("shot/open",))
    index = SearchIndex.build(library)
    _EXPORTER.clear()
    results = ranker_weight_effects([case], library, index, step=1)
    sweep = next(s for s in finished() if s.name == "clew.evaluation.ranker_weight_effects")
    assert any(
        child.name == "clew.planner.plan" and child.parent == sweep.context for child in finished()
    )
    pytest.importorskip("matplotlib")
    source = tmp_path / "ranker.json"
    write_json(source, results)
    assert try_plot(source, tmp_path / "ranker.png")
    assert "clew.write.ranker_plot" in names()


def test_replay_spans_every_driver_call() -> None:
    """Include every replay driver interaction in the trace."""
    from clew import Step
    from clew.model import Scenario
    from clew.replay import replay
    from fakes import FakeDriver

    _EXPORTER.clear()
    scenario = Scenario(name="s", steps=(Step(id="one"),))
    assert replay(scenario, FakeDriver()).ok
    got = names()
    assert got.count("clew.driver.execute") == 1
    assert got.count("clew.driver.observe") == 2


def test_plan_review_has_spans_and_state_changes() -> None:
    """Capture plan review actions and the resulting state transitions."""
    from types import SimpleNamespace

    from clew.plugins import GapFillResult
    from clew.session import Session
    from clew.tracking import PlanTracker
    from test_plan_review import chain_plan, facts_driver

    driver, _ = facts_driver(set())
    filler = SimpleNamespace(fill=lambda facts, intent, pins: GapFillResult(True))
    from unittest.mock import Mock

    from clew.planning import Planner

    session = Session(Mock(spec=Planner), PlanTracker(driver), filler)
    _EXPORTER.clear()
    session.start_plan(chain_plan())
    session.jump_to(1)
    got = names()
    assert "clew.session.jump_to" in got and "clew.tracker.jump" in got
    jump = next(s for s in finished() if s.name == "clew.tracker.jump")
    assert jump.attributes["clew.jump.step"] == 1


def test_slot_gap_waits_for_live_data_and_preserves_its_choice_after_a_detour() -> None:
    """Keep a live slot choice through a detour while awaiting data."""
    from clew import (
        EventKind,
        Fact,
        Plan,
        PlannedStep,
        PlanStatus,
        PlanTracker,
        SlotFillRequest,
        SlotFillResult,
        Step,
        StepKind,
        StepRole,
        Target,
        TrackerState,
    )
    from fakes import FakeDriver

    ready = Fact.of("shot_list_loaded")
    selected = Fact.of("selected", shot="<shot>")
    concrete = Fact.of("selected", shot="live-shot")
    opened = Fact.of("opened", shot="<shot>")
    choose = Step(
        "choose", action_target=Target.parse("shots/row[<shot>]"), results_in=frozenset({selected})
    )
    review = Step("review", requires=frozenset({selected}), results_in=frozenset({opened}))
    plan = Plan(
        ("choose any shot",),
        tuple(
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, "choose any shot", (0,), step=s)
            for s in (choose, review)
        ),
        1.0,
        deferred_slots=frozenset({"shot"}),
    )
    driver = FakeDriver()
    calls: list[SlotFillRequest] = []

    def resolve(request: SlotFillRequest) -> SlotFillResult:
        calls.append(request)
        if ready not in request.observed.facts:
            return SlotFillResult(defer_until=frozenset({ready}))
        return SlotFillResult({"shot": "live-shot"})

    tracker = PlanTracker(driver, stepwise=True, resolve_slots=resolve)
    state = tracker.start(plan)
    _EXPORTER.clear()
    driver.user(add=[Fact.of("selected", shot="old-shot")])
    assert tracker.tick(state)[0].kind is EventKind.GAP_DEFERRED
    state = TrackerState.from_dict(state.to_dict())
    assert tracker.tick(state)[0].kind is EventKind.WAITING
    assert len(calls) == 1 and not driver.executed
    driver.user(add=[ready])
    tracker.tick(state)
    assert driver.executed[0].action_target == Target.parse("shots/row[live-shot]")
    assert state.bindings == {"shot": "live-shot"}
    tracker.pause(state)
    driver.user(remove=[concrete])
    tracker.resume(state)
    assert state.status is PlanStatus.NEEDS_GAP
    driver.user(add=[concrete])
    tracker.resume(state)
    assert state.to_dict()["status"] == PlanStatus.DONE.value
    assert driver.executed[-1].results_in == {Fact.of("opened", shot="live-shot")}
    fills = [s for s in finished() if s.name == "clew.plugin.resolve_slots"]
    assert len(calls) == len(fills) == 2
    assert all(s.attributes and s.attributes["clew.slots"] == "shot" for s in fills)
    assert any(
        e.attributes and e.attributes["clew.state.what"] == "plan.binding.shot"
        for s in finished()
        for e in s.events
        if e.name == "clew.state.change"
    )


def test_advance_plan_traces_one_step() -> None:
    """Limit each advance trace to the requested step."""
    import asyncio
    from types import SimpleNamespace

    pytest.importorskip("mcp")
    from clew.mcp_server import build_server
    from clew.plan_tools import PlanTools
    from clew.session import Session
    from clew.tracking import PlanTracker
    from test_plan_review import chain_plan, facts_driver

    driver, ran = facts_driver(set())
    from unittest.mock import Mock

    from clew.planning import Planner

    planner = Mock(spec=Planner, lib=SimpleNamespace(scenarios={}))
    session = Session(planner, PlanTracker(driver, stepwise=True), SimpleNamespace())
    session.start_plan(chain_plan())
    tools = PlanTools(session, response_version=1)
    server = build_server(AuthoringTools(), plan=tools)
    _EXPORTER.clear()
    tools.call("advance_plan")
    assert ran == ["sa"]
    assert "clew.tool.advance_plan" in names()
    asyncio.run(server.call_tool("advance_plan", {}))
    assert ran == ["sa", "sb"]
    assert "tools/call advance_plan" in names()
    assert names().count("clew.session.advance") == 2


def test_proposing_and_replanning_have_spans() -> None:
    """Distinguish an initial proposal from subsequent replanning in traces."""
    from pathlib import Path
    from types import SimpleNamespace

    from clew import Fact, ObservedState
    from clew.config import RankingConfig
    from clew.index import SearchIndex
    from clew.planning import Planner
    from clew.plugins import Feedback
    from clew.session import Session
    from clew.tracking import PlanTracker
    from fakes import FakeDriver

    library = load_library(Path(__file__).parent / "fixtures" / "ranking" / "scenarios")
    seen: list[Feedback] = []

    class Splitter:
        def itemize(self, request: str) -> list[str]:
            return ["open the shot in the shot list"]

        def itemize_guided(self, request: str, previous: object, feedback: Feedback) -> list[str]:
            seen.append(feedback)
            return ["open the shot in the shot list"]

    planner = Planner(
        library, SearchIndex.build(library), RankingConfig(use_meaning=False), itemizer=Splitter()
    )
    driver = FakeDriver(ObservedState(facts=frozenset({Fact.of("logged_in")})))
    filler = SimpleNamespace(fill=lambda *a: None)
    session = Session(planner, PlanTracker(driver, library=planner.lib), filler)
    _EXPORTER.clear()
    session.propose("open a shot")
    session.revise([0], "wrong")
    got = names()
    for expected in (
        "clew.session.propose",
        "clew.session.revise",
        "clew.planner.replan",
        "clew.plugin.itemizer_guided",
    ):
        assert expected in got, expected
    assert seen and seen[0].note == "wrong"
    changes = [e.name for s in finished() for e in s.events]
    assert "clew.state.change" in changes


def test_mcp_resource_read_and_change_spans() -> None:
    """Trace MCP resource reads and change notifications."""
    import asyncio

    pytest.importorskip("mcp")
    from mcp.client import Client

    from clew import PlanTools
    from clew.mcp_server import build_server
    from test_recovery_contract import Host, tools_for

    tools = PlanTools(tools_for(Host()).session)
    server = build_server(AuthoringTools(), plan=tools)
    uri = "clew://plan/status"

    async def exercise() -> None:
        async with (
            Client(server) as client,
            client.listen(resource_subscriptions=[uri]) as stream,
        ):
            await client.read_resource(uri)
            tools.propose_plan("send")
            await asyncio.wait_for(anext(stream), 5)

    _EXPORTER.clear()
    asyncio.run(exercise())
    for name in ("clew.mcp.plan_read", "clew.mcp.plan_updated"):
        [record] = [s for s in finished() if s.name == name]
        assert record.attributes and record.attributes["resource.uri"] == uri


def test_host_status_notification_span() -> None:
    """Record host status notifications in the trace."""
    from clew import PlanTools
    from test_recovery_contract import Host, tools_for

    updates: list[dict[str, object]] = []
    tools = PlanTools(tools_for(Host()).session, on_status=updates.append)
    _EXPORTER.clear()
    tools.propose_plan("send")
    assert updates == [tools.plan_status()]
    assert names().count("clew.plugin.on_status") == 1


def test_manual_progress_observes_once_and_records_both_steps() -> None:
    """Observe once and trace both manually completed steps."""
    from clew import Fact, ObservedState, Step
    from clew.tracking import PlanTracker
    from fakes import FakeDriver
    from test_observed_progress import plan_for

    facts = frozenset({Fact.of("ready"), Fact.of("saved")})
    tracker = PlanTracker(FakeDriver(ObservedState(facts=facts)))
    state = tracker.start(plan_for(*(Step(f.name, results_in=frozenset({f})) for f in facts)))
    _EXPORTER.clear()
    tracker.reconcile(state)
    observed, progress = finished()
    assert progress.name == "clew.tracker.reconcile"
    assert observed.name == "clew.driver.observe" and observed.parent == progress.context
    assert len([e for e in progress.events if e.name == "clew.state.change"]) == 3


def test_ranking_configuration_spans_and_session_change() -> None:
    """Trace ranking configuration and its effect on the current session."""
    import asyncio

    pytest.importorskip("mcp")
    from types import SimpleNamespace

    from clew import ObservedState, PlanTools
    from clew.index import SearchIndex
    from clew.mcp_server import build_server
    from clew.model import Scenario, Step
    from clew.planning import Planner
    from clew.session import Session
    from clew.tracking import PlanTracker
    from fakes import FakeDriver

    library = {"a": Scenario("Inspect", (Step("open", action="Open the shot"),))}
    planner = Planner(library, SearchIndex.build(library))
    tracker = PlanTracker(FakeDriver(ObservedState()))
    tools = PlanTools(Session(planner, tracker, SimpleNamespace()), response_version=1)
    server = build_server(AuthoringTools(), plan=tools)
    _EXPORTER.clear()
    tools.call("configure_auto_run", {"auto_run_max_steps": 0})
    asyncio.run(server.call_tool("configure_auto_run", {"auto_run_max_steps": 2}))
    tools.call("configure_run_on_approve", {"run_on_approve": True})
    asyncio.run(server.call_tool("configure_run_on_approve", {"run_on_approve": False}))
    tools.call("configure_auto_continue", {"auto_continue_after_wait": True})
    asyncio.run(server.call_tool("configure_auto_continue", {"auto_continue_after_wait": False}))
    tools.external_update()
    tools.call("configure_ranking", {"categories": ["keyword"]})
    asyncio.run(server.call_tool("configure_ranking", {"categories": ["ui"]}))
    assert {
        "clew.tool.configure_auto_run",
        "tools/call configure_auto_run",
        "clew.planning.configure_auto_run",
        "clew.planning.configure_run_on_approve",
        "clew.tool.configure_run_on_approve",
        "tools/call configure_run_on_approve",
        "clew.tool.configure_auto_continue",
        "tools/call configure_auto_continue",
        "clew.planning.configure_auto_continue",
        "clew.session.external_update",
        "clew.tool.configure_ranking",
        "tools/call configure_ranking",
        "clew.planning.configure_ranking",
        "clew.session.use_planner",
    } <= set(names())
    assert any(e.name == "clew.state.change" for s in finished() for e in s.events)


def test_batch_judging_spans_and_per_session_defaults() -> None:
    """Record batch judging and isolate defaults between sessions."""
    import asyncio

    pytest.importorskip("mcp")
    from clew.mcp_server import build_server
    from test_batch_matching import REQUEST, Recorder, sample, tools_for

    judge = Recorder()
    tools = tools_for(sample(judge))
    server = build_server(AuthoringTools(), plan=tools)
    _EXPORTER.clear()
    tools.call("configure_matching", {"default_matching": "batched"})
    asyncio.run(server.call_tool("configure_matching", {"default_matching": "ai"}))
    asyncio.run(server.call_tool("propose_plan", {"request": REQUEST}))
    assert {
        "clew.tool.configure_matching",
        "tools/call configure_matching",
        "clew.session.configure_matching",
        "tools/call propose_plan",
        "clew.planner.request",
    } <= set(names())
    assert any(
        e.name == "clew.state.change"
        and present(e.attributes)["clew.state.what"] == "session.default_matching"
        for s in finished()
        for e in s.events
    )
    (call,) = [s for s in finished() if s.name == "clew.plugin.judge_batch"]
    assert call.attributes["clew.question.count"] == 2
    assert call.attributes["clew.candidate.count"] == 4
    assert call.attributes["clew.batch.result"] == "accepted"
    assert present(call.parent).span_id == next(
        s.context.span_id for s in finished() if s.name == "clew.planner.request"
    )
    assert not {"clew.plugin.itemizer", "clew.plugin.judge"}.intersection(names())
    judge.reply = TimeoutError("timeout")
    assert not tools.propose_plan(REQUEST)["covered"]
    failed = [s for s in finished() if s.name == "clew.plugin.judge_batch"][-1]
    assert failed.status.status_code is trace.StatusCode.ERROR


def test_view_provider_spans() -> None:
    """Expose host view provider calls in traces."""
    import asyncio

    pytest.importorskip("mcp")
    from mcp.types import CallToolResult

    from clew import Step
    from clew.mcp_server import build_server
    from test_plan_views import Views, setup_plan

    previews: list[Step] = []
    explaining: list[bool] = []
    tools, _, _, _ = setup_plan(Views(), preview=previews.append, explain=explaining.append)
    server = build_server(AuthoringTools(), plan=tools)
    _EXPORTER.clear()
    tools.propose_plan("walk")
    mode = asyncio.run(server.call_tool("set_explanation_mode", {"enabled": True}))
    assert isinstance(mode, CallToolResult)
    assert present(mode.structured_content)["explanation_mode"] is True
    assert tools.show_plan()["previous_step_action"] == "restore"
    setting = asyncio.run(
        server.call_tool("configure_navigation", {"previous_step_action": "view"})
    )
    assert isinstance(setting, CallToolResult)
    assert setting.structured_content == {"previous_step_action": "view"}
    assert tools.show_plan()["previous_step_action"] == "view"
    viewed = asyncio.run(server.call_tool("view_plan_step", {"step": 1}))
    assert isinstance(viewed, CallToolResult)
    assert present(viewed.structured_content)["viewed_steps"] == [1]
    assert len(previews) == 1 and explaining == [True]
    tools.approve_plan()
    asyncio.run(server.call_tool("restore_step_view", {"step": 1}))
    tools.call("restore_plan_view", {"step": 0})
    asyncio.run(server.call_tool("restore_plan_view", {"step": 0}))
    tools.session.views.clear()
    assert {
        "clew.plugin.capture_view",
        "clew.plugin.restore_view",
        "clew.plugin.release_view",
        "clew.session.restore_view",
        "clew.session.view_step",
        "clew.plugin.preview_step",
        "clew.session.restore_step_view",
        "clew.session.set_explanation_mode",
        "clew.session.configure_navigation",
        "clew.plugin.explain",
        "clew.session.clear_views",
        "clew.tool.restore_plan_view",
        "tools/call restore_plan_view",
        "tools/call view_plan_step",
        "tools/call restore_step_view",
        "tools/call set_explanation_mode",
        "tools/call configure_navigation",
    } <= set(names())


def test_phrase_matching_and_host_lookup_are_traced() -> None:
    """Capture local phrase matching and host record lookup."""
    from clew import (
        ObservedState,
        PhraseResolution,
        Planner,
        Scenario,
        SearchIndex,
        Step,
        is_withdrawal,
        suggest_phrases,
    )

    step = Step("play", action="Play a clip", phrases=("play a clip",))
    library = {"clips": Scenario("Clips", (step,))}
    _EXPORTER.clear()
    suggest_phrases(step)
    planner = Planner(
        library, SearchIndex.build(library), resolve_phrase=lambda *_: PhraseResolution()
    )
    assert planner.plan_request("play a clip", ObservedState()).path == ["clips/play"]
    spans = {s.name: s for s in finished()}
    assert {"clew.phrases.suggest", "clew.phrases.build"} <= set(spans)
    for child, parent in (
        ("clew.phrases.match", "clew.planner.request"),
        ("clew.planner.phrases", "clew.planner.request"),
        ("clew.plugin.resolve_phrase", "clew.planner.phrases"),
    ):
        assert spans[child].parent == spans[parent].context
    assert "clew.plugin.itemizer" not in spans

    _EXPORTER.clear()
    planner.plan_request("play a clip if the room is empty", ObservedState())
    spans = {s.name: s for s in finished()}
    recorded = spans["clew.planner.phrases"].attributes
    assert recorded and recorded["clew.verification.failure"] == "unverified_request"
    _EXPORTER.clear()
    planner.plan_request("play a clip. Actually, never mind.", ObservedState())
    spans = {s.name: s for s in finished()}
    recorded = spans["clew.planner.request"].attributes
    assert recorded and recorded["clew.cancelled"] is True
    assert "clew.plugin.resolve_phrase" not in spans
    assert is_withdrawal("Actually, never mind.")
    assert not is_withdrawal('Write "never mind"')
    assert [
        s.attributes["clew.cancelled"]
        for s in finished()
        if s.name == "clew.phrases.withdrawal" and s.attributes
    ] == [True, False]


def test_matching_a_korean_request_by_similar_wording_is_traced() -> None:
    """Trace similar wording matches for Korean requests."""
    from test_nearest import REFUSED, STATE, planner

    _EXPORTER.clear()
    assert planner().plan_request("이 샷 바로 승인해줘", STATE).path == ["shots/approve"]
    spans = {s.name: s for s in finished()}
    nearest = spans["clew.phrases.nearest"]
    assert nearest.parent == spans["clew.phrases.match"].context
    assert nearest.attributes and nearest.attributes["clew.decision"] == "run"
    score, lead = nearest.attributes["clew.score"], nearest.attributes["clew.lead"]
    assert isinstance(score, (int, float)) and isinstance(lead, (int, float))
    assert score > lead > 0
    _EXPORTER.clear()
    planner().plan_request(REFUSED[0], STATE)
    attributes = {s.name: s for s in finished()}["clew.phrases.nearest"].attributes
    assert attributes and attributes["clew.decision"] == "refused"


def test_the_optional_korean_model_is_traced() -> None:
    """Make optional Korean model calls visible in traces."""
    from test_example_model import Missing, StandIn, planner
    from test_nearest import STATE

    for model, name in ((StandIn(), "stand-in"), (Missing(), "unavailable")):
        _EXPORTER.clear()
        planner(model).plan_request("이 샷 바로 승인해줘", STATE)
        attributes = {s.name: s for s in finished()}["clew.phrases.nearest"].attributes
        assert attributes and attributes["clew.model"] == name
        assert ("clew.meaning.score" in attributes) == (name == "stand-in")


def test_filler_and_verification_of_a_choice_have_separate_spans() -> None:
    """Distinguish filling a choice from verifying its result."""
    from clew import (
        Fact,
        ObservedState,
        PhraseResolution,
        Planner,
        Scenario,
        SearchIndex,
        Step,
        Target,
    )
    from clew.session import Session, Turn
    from clew.tracking import PlanTracker
    from fakes import FakeDriver, FakeGapFiller

    class Select(FakeGapFiller):
        def choose(self, slot: str, intent: str, state: ObservedState) -> dict[str, str]:
            return {slot: "B"}

    song = Step(
        "pick",
        action="open song <song>",
        action_target=Target("songs", "row[<song>]"),
        phrases=("open song <song>",),
        results_in=frozenset({Fact.of("selected", song="<song>")}),
    )
    library = {"songs": Scenario("Songs", (song,), start=frozenset({"songs"}))}
    planner = Planner(
        library,
        SearchIndex.build(library),
        resolve_phrase=lambda match, _: PhraseResolution(match.values),
    )
    driver = FakeDriver(ObservedState(visible=frozenset({"songs"})))
    session = Session(planner, PlanTracker(driver, library=planner.lib), Select(driver))
    _EXPORTER.clear()
    session.turn(Turn.NEW, "Pick any song")
    spans = {s.name: s for s in finished()}
    assert spans["clew.plugin.gap_filler"].attributes["clew.choice"] == "song"
    assert spans["clew.plugin.resolve_phrase"].parent == spans["clew.planner.bind_choice"].context
    assert "clew.plugin.itemizer" not in spans and "clew.plugin.judge" not in spans


def test_secondary_search_runs_only_on_a_miss_and_never_calls_a_model() -> None:
    """Search locally after a miss without invoking a model."""
    from clew import ObservedState, Planner, RankingConfig, Scenario, SearchIndex, Step, Target

    read = Step(
        "inspect",
        look="the user looks at the album title",
        explanation_target=Target("album"),
        phrases=("inspect this record",),
    )
    lib = {"music": Scenario("Album details", (read,), start=frozenset({"album"}))}
    # Both documents in this tiny index contain the album title, so its IDF is low.
    planner = Planner(lib, SearchIndex.build(lib), RankingConfig(min_keyword=0.1))
    state = ObservedState(visible=frozenset({"album"}))
    _EXPORTER.clear()
    planner.plan_request("inspect this record", state)
    assert "clew.planner.phrase_search" not in {s.name for s in finished()}
    _EXPORTER.clear()
    assert planner.plan_request("show the album title", state).path == ["music/inspect"]
    spans = {s.name: s for s in finished()}
    assert spans["clew.planner.phrase_search"].parent == spans["clew.phrases.match"].context
    assert not {"clew.plugin.itemizer", "clew.plugin.judge"}.intersection(spans)


def test_deny_and_reapprove_have_mcp_and_session_spans() -> None:
    """Connect MCP denial and reapproval calls to session operations."""
    import asyncio

    pytest.importorskip("mcp")
    from clew.mcp_server import build_server
    from test_short_plan_auto_run import CONFIRM, OPEN, setup

    tools, _ = setup([OPEN, CONFIRM])
    tools.propose_plan("open project then confirm project")
    tools.approve_plan()
    server = build_server(AuthoringTools(), plan=tools)
    _EXPORTER.clear()

    async def check() -> None:
        denied = await server.call_tool("deny_plan", {})
        from mcp.types import CallToolResult

        assert isinstance(denied, CallToolResult)
        number = present(denied.structured_content)["denied_plan"]
        await server.call_tool("reapprove_plan", {"denied_plan": number})

    asyncio.run(check())
    tools.session.clear_denied_plans()
    assert {
        "tools/call deny_plan",
        "tools/call reapprove_plan",
        "clew.session.deny",
        "clew.session.reapprove",
        "clew.session.clear_denied_plans",
    } <= set(names())
    assert (
        sum(
            present(e.attributes).get("clew.state.what") == "session.denied_plan.1"
            for s in finished()
            for e in s.events
        )
        == 2
    )


def test_agent_attempt_spans_and_grading() -> None:
    """Trace agent attempts and their grades."""
    from unittest.mock import Mock

    from clew import Planner, SearchIndex
    from clew.evaluation import AgentRun
    from clew.pytest_plugin import pytest_generate_tests
    from clew.run_scoring import record_state
    from fakes import FakeDriver

    _EXPORTER.clear()
    function = Mock()
    function.fixturenames = ["clew_attempt"]
    marker = function.definition.get_closest_marker.return_value
    marker.args = (Path(__file__).parent / "fixtures" / "good",)
    marker.kwargs = dict(pattern="plain", guidance=["action"], repeats=2)
    pytest_generate_tests(function)
    _, attempt = function.parametrize.call_args.args[1]
    library = {"plain": attempt.scenario.scenario}
    planner = Planner(library, SearchIndex.build(library))
    driver = FakeDriver()
    start = record_state(driver.observe())
    report = attempt.scenario.replay(driver)
    end = record_state(driver.observe())
    agent = Mock(
        return_value=AgentRun(
            ("plain/open-chat",), record={"start": start, "events": [], "end": end}
        )
    )
    result = attempt.run(planner, report, agent)
    assert result["repeat"] == 2 and result["guidance"] == "action"
    assert agent.call_args.args[1][-1]["steps"][0]["action_target"] == "chat"
    assert {
        "clew.pytest.collect",
        "clew.pytest.discover",
        "clew.pytest.run",
        "clew.pytest.agent",
        "clew.evaluate.assess",
    } <= set(names())
    with pytest.raises(AssertionError, match="No end state was recorded"):
        attempt.run(planner, report, lambda *_: ["plain/open-chat"])


def test_route_review_and_permutation_plot_spans(tmp_path: Path) -> None:
    """Record route review and permutation plot generation."""
    from clew import Planner, SearchIndex
    from clew.evaluation import AgentRun, Case, evaluate, review_routes, write_json
    from clew.model import ObservedState, Scenario, Step
    from clew.plotting import plot
    from clew.run_scoring import record_state

    library = {"plain": Scenario("Open chat", (Step("open-chat", action="Open chat"),))}
    planner = Planner(library, SearchIndex.build(library))
    case = Case("plain", "Open chat", ("Open chat",), ("plain/open-chat",))
    state = record_state(ObservedState())
    _EXPORTER.clear()
    attempt = AgentRun(case.expected, record={"start": state, "end": state, "events": []})
    rows = evaluate([case], planner, agent=lambda *_: attempt)

    def fail(_evidence: dict[str, object]) -> object:
        raise TimeoutError("judge timed out")

    review_routes(rows, fail)
    assert rows[0]["review_error"] == "judge timed out"
    report = tmp_path / "report.json"
    write_json(report, rows)
    plot(report, tmp_path / "permutations.png")
    assert {"clew.evaluate.route_judge", "clew.write.permutation_plot"} <= set(names())


def test_settling_priorities_is_traced(tmp_path: Path) -> None:
    """Expose priority resolution in traces."""
    from clew import Planner

    shipped = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"
    mine = tmp_path / "mine"
    mine.mkdir()
    for file in shipped.glob("open_shot.*"):
        (mine / file.name).write_bytes(file.read_bytes())
    _EXPORTER.clear()
    Planner.from_paths(shipped, user_folder=mine)
    (settled,) = [span for span in finished() if span.name == "clew.priority.apply"]
    assert settled.attributes is not None and settled.attributes["clew.copy.count"] == 6


def test_saving_a_step_layout_is_traced(tmp_path: Path) -> None:
    """Record persistence of a step's preferred layout."""
    from test_step_layouts import Run

    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"])
    _EXPORTER.clear()
    run.tools.call("review_layout")
    run.tools.call("prefer_layout", {})
    run.tools.call("use_original_layout", {"step": 3})
    assert {
        "clew.layout.review",
        "clew.layout.prefer",
        "clew.layout.forget",
        "clew.load.step_layouts",
        "clew.write.step_layouts",
    } <= set(names())
    (prefer,) = [span for span in finished() if span.name == "clew.layout.prefer"]
    (change,) = [e for e in prefer.events if e.name == "clew.state.change"]
    assert change.attributes is not None
    assert (change.attributes["clew.state.before"], change.attributes["clew.state.after"]) == (
        0,
        1,
    )


def test_recovery_checks_are_observations_under_the_calling_tool() -> None:
    """Nest recovery observations under the tool that requested them."""
    from test_recovery_contract import Host, tools_for

    tools = tools_for(Host())
    tools.propose_plan("send")
    tools.approve_plan()
    tools.continue_at_step(1)
    _EXPORTER.clear()
    tools.call("recheck_plan")
    by_name = {s.name: s for s in finished()}
    assert "clew.driver.execute" not in by_name
    chain = [
        "clew.tool.recheck_plan",
        "clew.session.recheck",
        "clew.tracker.recheck",
        "clew.driver.lookup_result",
    ]
    for parent, child in pairwise(chain):
        assert by_name[child].parent == by_name[parent].context


def test_independent_plans() -> None:
    """Trace operations on separate plans independently."""
    from test_recovery_contract import Host
    from test_workflows import make_book

    book = make_book(Host())
    plan = record(book.propose("send")["plan"])
    book.summaries()
    book.command(plan["id"], plan["revision"], "show_plan")
    operations = ("propose", "list", "open", "factory", "command")
    assert {"clew.book." + op for op in operations} <= set(names())


def test_storage_trace(tmp_path: Path) -> None:
    """Capture storage operations in telemetry."""
    from clew.persistence import Conversation, SQLitePlanStore
    from clew.storage_cli import storage_main

    store = SQLitePlanStore(tmp_path / "plans.db")
    key = Conversation("owner", "chat")
    token = store.save(key, "{}", None)
    store.list_chats(key.owner)
    store.load(key)
    store.read_rows(key, "plans")
    storage_main(["stats", str(store.path)])
    store.delete(key, token)
    operations = ("open", "save", "rows", "load", "list", "commit", "delete")
    assert {"clew.store." + op for op in operations} <= set(names())
    assert {"clew.storage." + op for op in ("command", "providers", "handler")} <= set(names())


def test_durable_conversation_storage_and_host_calls(tmp_path: Path) -> None:
    """Trace durable conversation storage and calls to host adapters."""
    from clew.persistence import SQLitePlanStore
    from test_durable_plans import CHAT, fresh

    class View:
        def capture(self) -> dict[str, object]:
            return {"view": "sensitive-workspace"}

        def reopen(self, data: dict[str, object]) -> None:
            assert data == self.capture()

    store = SQLitePlanStore(tmp_path / "saved.db")
    fresh(store, host_state=View()).propose_plan("open project")
    fresh(store, host_state=View())
    assert store.list_chats(CHAT.owner)
    store.list_slots(CHAT, 0, 10)
    assert "clew.store.slots" in names()
    store.delete(CHAT, present(store.load(CHAT)).token)
    assert {
        "clew.store.open",
        "clew.store.save",
        "clew.store.load",
        "clew.store.list",
        "clew.store.delete",
        "clew.history.open",
        "clew.history.load",
        "clew.history.save",
        "clew.history.commit",
        "clew.history.capture_host",
        "clew.history.reopen_host",
    } <= set(names())
    assert all("sensitive-workspace" not in str(s.attributes) for s in finished())


def test_book_page(tmp_path: Path) -> None:
    """Trace loading a page of plan summaries."""
    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import durable_book

    book = durable_book(SQLitePlanStore(tmp_path / "db"), FakeDriver())
    assert not book.summaries()
    assert "clew.book.page" in names()


def test_wait_reconciliation() -> None:
    """Record reconciliation of pending external results."""
    from test_durable_plans import Backend, test_wait_while_away

    test_wait_while_away(Backend())
    assert {"clew.session.reconcile", "clew.tracker.reconcile"} <= set(names())


def test_history_pages(tmp_path: Path) -> None:
    """Trace paginated history requests."""
    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import durable_book

    book = durable_book(SQLitePlanStore(tmp_path / "test.db"), FakeDriver())
    plan = record(book.propose("open project")["plan"])
    book.summaries()
    book.history(plan["id"], "steps")
    assert {"clew.book.history", "clew.store.page", "clew.store.summaries"} <= set(names())


def test_book_version_lookup(tmp_path: Path) -> None:
    """Expose plan version lookups in traces."""
    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import durable_book

    book = durable_book(SQLitePlanStore(tmp_path / "test.db"), FakeDriver())
    assert not book.versions()
    assert {"clew.store.versions", "clew.book.versions"} <= set(names())


def test_branch_publication(tmp_path: Path) -> None:
    """Trace publication of a forked plan."""
    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import durable_book

    book = durable_book(SQLitePlanStore(tmp_path / "db"), FakeDriver())
    pid = record(book.propose("open project")["plan"])["id"]
    book.fork("one", (pid,))
    assert {"clew.book.fork", "clew.book.publish", "clew.store.fork"} <= set(names())


def test_database_maintenance(tmp_path: Path) -> None:
    """Record database maintenance operations."""
    from test_durable_plans import test_migration_and_cleanup

    test_migration_and_cleanup(tmp_path)
    assert {"clew.store.cleanup", "clew.store.migrate"} <= set(names())


def test_selective_recovery_reads(tmp_path: Path) -> None:
    """Trace the reads needed for selective recovery."""
    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import durable_book
    from test_external_waits import SAVED

    book = durable_book(SQLitePlanStore(tmp_path / "test.db"), FakeDriver())
    assert not book.waiting(SAVED)
    with pytest.raises(KeyError):
        book.snapshot("unknown", 0, -1)
    for area in ("store", "book"):
        for method in ("waiting", "snapshot"):
            assert f"clew.{area}.{method}" in names()


def test_revoke_access_before_read() -> None:
    """Record authorization failure before any plan data is read."""
    from clew.workflows import PlanBook

    book = PlanBook(lambda _: pytest.fail("Unauthorized access"), authorize=lambda: False)
    with pytest.raises(PermissionError):
        book.summaries()
    assert "clew.book.authorize" in names()


def test_message_link(tmp_path: Path) -> None:
    """Trace linking a message to a plan."""
    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import durable_book

    book = durable_book(SQLitePlanStore(tmp_path / "db"), FakeDriver())
    pid = record(book.propose("open project")["plan"])["id"]
    book.link(pid, "first-message")
    assert "clew.book.link" in names()


def test_storage_recovery_span(tmp_path: Path) -> None:
    """Expose storage recovery attempts in traces."""
    from clew.persistence import SQLitePlanStore
    from test_durable_plans import CHAT, fresh

    store = SQLitePlanStore(tmp_path / "live.db")
    fresh(store).propose_plan("open project")
    backup = tmp_path / "backup.db"
    SQLitePlanStore.migrate(store.path, backup)
    store.recover(CHAT, backup, tmp_path / "restored.db")
    assert "clew.store.recover" in names()


def test_session_hook_callbacks_are_traced(tmp_path: Path) -> None:
    """Trace checkpoint, read, branch and host publication without replaying a step."""
    from test_session_hooks import Chats

    host = Chats(tmp_path / "db")
    pid = host.propose()
    host.hooks.on_message("parent", "m", [pid])
    host.copied = [(pid, "m")]
    host.hooks.on_fork("parent", "child")
    host.hooks.on_resume("parent", [pid])
    assert {
        "clew.hooks.resolve", "clew.hooks.references", "clew.hooks.publish",
        "clew.hooks.message", "clew.hooks.resume", "clew.hooks.fork",
    } <= set(names())


def test_acp_callbacks_are_traced(tmp_path: Path) -> None:
    """Keep provider requests and the resulting host callbacks in the same trace."""
    import asyncio

    from clew.acp import wrap_fork, wrap_resume
    from test_acp import Response
    from test_session_hooks import Chats

    host = Chats(tmp_path / "acp.db")

    async def request(session_id: str) -> Response:
        return Response("child")

    async def run() -> None:
        await wrap_fork(request, host.hooks)("parent")
        await wrap_resume(request, host.hooks, lambda _: [], lambda *_: None)("child")

    asyncio.run(run())
    assert {
        "clew.acp.fork", "clew.acp.fork_request", "clew.acp.resume",
        "clew.acp.resume_request", "clew.acp.visible", "clew.acp.display",
    } <= set(names())


def test_mcp_chat_fork_span(tmp_path: Path) -> None:
    """Track optional MCP publication through the shared chat fork handler."""
    import asyncio

    pytest.importorskip("mcp")
    from mcp.server import MCPServer

    from clew.mcp_server import register_book
    from test_session_hooks import Chats

    host = Chats(tmp_path / "fork.db")
    server: MCPServer[None] = MCPServer("test")
    register_book(server, host.book("parent"), session_hooks=host.hooks)
    asyncio.run(server.call_tool("complete_session_fork", {"child_session_id": "child"}))
    assert "tools/call complete_session_fork" in names()


def test_protocol_driver_spans(tmp_path: Path) -> None:
    """Observe the child app lifecycle and dispatched action without tracing answers."""
    import shutil

    pytest.importorskip("mcp")
    from clew.mcp_driver import mapped_session
    from test_protocol_integrations import DEMO, REQUEST

    shutil.copytree(DEMO, tmp_path, dirs_exist_ok=True, ignore=shutil.ignore_patterns(
        "selected.txt", "pinned"
    ))
    _EXPORTER.clear()
    with mapped_session(tmp_path / "driver.yaml") as tools:
        tools.propose_plan(REQUEST, {"shot":"sh0040"})
        tools.approve_plan(True)
    for operation in ("load", "connect", "discover", "observe", "execute", "call", "disconnect"):
        assert f"clew.mcp_driver.{operation}" in names()


def test_protocol_input_spans() -> None:
    """Check the ACP form exchange and nested host authorization."""
    from test_acp import test_acp_forms_require_explicit_support_and_keep_review_open as exercise

    _EXPORTER.clear()
    exercise()
    assert {
        "clew.forms.begin", "clew.forms.finish", "clew.forms.choices",
        "clew.acp.input", "clew.acp.elicit",
    } <= set(names())


def test_protocol_mcp_spans(tmp_path: Path) -> None:
    """Trace an MCP input request and a refinement progress callback."""
    pytest.importorskip("mcp")
    from test_protocol_integrations import test_discovery_and_form_round_trip as exercise
    from test_protocol_integrations import test_refinement_request_progress as progress

    _EXPORTER.clear()
    exercise(tmp_path)
    progress(tmp_path)
    assert {"tools/call ask_plan_input", "clew.refinement.progress"} <= set(names())
