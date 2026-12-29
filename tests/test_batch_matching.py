"""One matching decision per question, with at most one provider call per plan."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal, Protocol, TypedDict, Unpack, cast

from checks import present, record, records

if TYPE_CHECKING:
    from clew.planning import Plan
    from clew.plugins import JudgeBatch


import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from clew import (
    BatchJudge,
    FactorWeights,
    ObservedState,
    Pin,
    Planner,
    PlanTools,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
    load_library,
)
from clew.authoring import ToolFailure
from clew.local_llm import LocalLLM
from clew.plugins import Itemizer, Judge
from clew.session import Session, Turn
from fakes import FakeDriver
from request_suite import (
    FIXTURES,
    REFUSALS,
    REQUESTS,
    SUCCESSES,
    SUPPORTED,
    WITHDRAWALS,
    Choice,
    UnexpectedAI,
    initial,
    modifiers,
)
from test_request_regressions import check_answer, resolve

REQUEST = "open the album and open the folder"
GET = "Open any shot and get its latest version"
EMPTY = ObservedState()


class Recorder(UnexpectedAI):
    """Batch judge that records each batch and answers with a set reply."""

    def __init__(self, reply: object = None) -> None:
        """Answer with ``reply``; ``None`` picks the first candidate every time."""
        self.batches: list[JudgeBatch] = []
        self.reply = reply

    def judge_batch(self, batch: JudgeBatch) -> Sequence[int]:
        """Record the batch, then return or raise the reply."""
        self.batches.append(batch)

        if isinstance(self.reply, Exception):
            raise self.reply

        return [0] * len(batch.questions) if self.reply is None else cast(Sequence[int], self.reply)

    def itemize_guided(self, *args: object) -> None:
        """Fail the test, since a batch revision must not split again."""
        pytest.fail("A batch revision must not ask for another split")

    def judge_guided(self, *args: object) -> None:
        """Fail the test, since a batch revision must not use the classic judge."""
        pytest.fail("A batch revision must not ask the classic judge")


class Reasoner(Itemizer, Judge, Protocol):
    """A test plugin supporting both planning jobs."""


class SampleOptions(TypedDict, total=False):
    """Ranking settings that a test may override in ``sample``."""

    max_judge_calls: int
    weights: FactorWeights


def _item_scenarios(items: Sequence[str], phrases: bool) -> dict[str, Scenario]:
    """Build a local and a remote one-step scenario for each item."""
    library: dict[str, Scenario] = {}

    for item in items:
        for kind in ("local", "remote"):
            name = f"{kind}-{item}"
            step = Step(
                name,
                action=f"open the {item}",
                action_target=Target(name),
                phrases=(f"open the {item}", f"open the {kind} {item}") if phrases else (),
            )
            library[name] = Scenario(name, (step,))

    return library


def sample(
    judge: Reasoner,
    *,
    phrases: bool = True,
    items: tuple[str, str] | tuple[str, str, str, str, str, str] | tuple[str, str, str, str] = (
        "album",
        "folder",
    ),
    **options: Unpack[SampleOptions],
) -> Planner:
    """Build a planner over sample item scenarios that share ambiguous wording."""
    library = _item_scenarios(items, phrases)

    cfg = RankingConfig(use_meaning=False, min_keyword=0, judge_margin=0.2, **options)

    return Planner(library, SearchIndex.build(library), cfg, itemizer=judge, judge=judge)


def tools_for(planner: Planner) -> PlanTools:
    """Wrap ``planner`` in planning tools that run on an empty fake screen."""
    return PlanTools(
        Session(planner, PlanTracker(FakeDriver(EMPTY), library=planner.lib), UnexpectedAI()),
        response_version=1,
    )


def _driver(tools: PlanTools) -> FakeDriver:
    """Inspect the fake driver installed by tools_for."""
    result = tools.session.tracker.driver
    assert isinstance(result, FakeDriver)

    return result


@pytest.mark.parametrize("phrases", [True, False], ids=["phrases", "ranked"])
@pytest.mark.parametrize("matching", ["batched", "ai"])
def test_multiple_ties_make_one_call_in_order(
    phrases: bool, matching: Literal["classic", "batched", "ai"]
) -> None:
    """Resolve tied matches in one call while preserving clause order."""
    judge = Recorder([1, 0])
    p = sample(judge, phrases=phrases)
    plan = p.plan_request(REQUEST, EMPTY, matching=matching, trace=True)
    assert ["remote-album/remote-album", "local-folder/local-folder"] == plan.path
    assert plan.batch_called and present(plan.trace)["judge_calls"] == 1
    (batch,) = judge.batches
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert batch.request == REQUEST
    assert ["open the album", "open the folder"] == [q.intent for q in batch.questions]
    assert [2, 2] == [len(q.candidates) for q in batch.questions]
    data = json.loads(batch.prompt().split("\n", 1)[1])
    assert [
        ["local-album"],
        ["remote-album"],
    ] == [c["targets"] for c in data["questions"][0]["choices"]]


@pytest.mark.parametrize("phrases", [True, False])
def test_six_ties_still_make_one_call_and_never_drop_a_seventh_clause(phrases: bool) -> None:
    """Keep the seventh clause when batching six ambiguous matches."""
    items = ("album", "folder", "calendar", "mailbox", "journal", "document")
    request = " then ".join(f"open the {item}" for item in items)
    judge = Recorder([1, 0, 1, 0, 1, 0])
    p = sample(judge, phrases=phrases, items=items, max_judge_calls=1)
    plan = p.plan_request(request, EMPTY, matching="batched")
    assert [
        "remote-album",
        "local-folder",
        "remote-calendar",
        "local-mailbox",
        "remote-journal",
        "local-document",
    ] == [s.step_id for s in plan.steps]
    assert 6 == len(judge.batches[0].questions)
    too_long = p.plan_request(request + " then delete it", EMPTY, matching="batched")
    assert too_long.path == ["GAP"] and len(judge.batches) == 1


@pytest.mark.parametrize("matching", ["batched", "ai"])
def test_uncertain_steps_are_matched_in_their_original_positions(
    matching: Literal["classic", "batched", "ai"],
) -> None:
    """Return uncertain matches to their original request positions."""
    judge = Recorder()
    p = sample(judge, items=("album", "folder", "calendar", "mailbox"))
    text = (
        "open the local album and open the folder "
        "then open the remote calendar and open the mailbox"
    )
    judge.reply = [1, 0] if matching == "batched" else [0, 1, 0, 0]
    result = p.plan_request(text, EMPTY, matching=matching)
    assert [
        "local-album",
        "remote-folder",
        "remote-calendar",
        "local-mailbox",
    ] == [s.step_id for s in result.steps]
    (batch,) = judge.batches
    assert batch.request == text
    assert len(batch.questions) == (2 if matching == "batched" else 4)


@pytest.mark.parametrize("phrases", [True, False])
@pytest.mark.parametrize(
    "reply",
    [
        [0, -1],
        [-1, 0],
        [],
        [0],
        [0, 0, 0],
        [0, 2],
        [True, 0],
        ["0", 0],
        [0.0, 0],
        [0, -2],
        "00",
        {0: 0, 1: 1},
        bytes([0, 0]),
        TimeoutError("timeout"),
    ],
)
def test_batch_never_approves_a_prefix_or_retries(phrases: bool, reply: object) -> None:
    """Prevent partial approval and implicit retries after a batch failure."""
    judge = Recorder(reply)
    tools = tools_for(sample(judge, phrases=phrases))
    result = tools.propose_plan(REQUEST, matching="batched")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not result["covered"] and result["batch_called"]
    assert ["GAP"] == [s["ref"] for s in records(result["steps"])]
    assert not result["bindings"]

    with pytest.raises(ToolFailure):
        tools.approve_plan()

    assert not _driver(tools).executed and len(judge.batches) == 1


def test_default_is_local_to_one_session_and_overrides_last_one_call() -> None:
    """Keep session defaults isolated and scope overrides to one request."""
    judge = Recorder()
    p = sample(judge)
    first, other = tools_for(p), tools_for(p)
    first.configure_auto_run(0)
    args = {"request": REQUEST}
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not first.call("propose_plan", args)["covered"]
    assert {
        "default_matching": "batched"
    } == first.call("configure_matching", {"default_matching": "batched"})
    assert first.call("propose_plan", args)["covered"]
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not other.call("propose_plan", args)["covered"]
    assert not first.call("propose_plan", {**args, "matching": "classic"})["covered"]
    assert first.call("propose_plan", args)["covered"]
    assert 2 == len(judge.batches)
    exact = {"request": "open the local album"}
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not first.call("propose_plan", exact)["batch_called"]
    assert first.call("propose_plan", {**exact, "matching": "ai"})["batch_called"]
    assert "batched" == first.call("propose_plan", exact)["matching"]
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert 3 == len(judge.batches)
    assert "classic" == other.session.default_matching
    assert not _driver(first).executed


@pytest.mark.parametrize("bad", ["", "AI", "sometimes", 2, False, []])
def test_invalid_mode_cannot_mutate_session_or_pending_proposal(bad: str | int | bool) -> None:
    """Preserve the current session and proposal after an invalid mode."""
    tools = tools_for(sample(Recorder()))
    tools.propose_plan("open the local album")
    before = tools.session.proposal

    with pytest.raises(ToolFailure, match="matching"):
        tools.configure_matching(cast(Literal["classic", "batched", "ai"], bad))

    with pytest.raises(ToolFailure, match="matching"):
        tools.propose_plan(REQUEST, matching=cast(Literal["classic", "batched", "ai"], bad))

    with pytest.raises(ToolFailure, match="matching"):
        tools.revise_plan([], matching=cast(Literal["classic", "batched", "ai"], bad))

    assert tools.session.proposal is before and tools.session.default_matching == "classic"


def test_an_old_judge_is_never_called_as_a_substitute() -> None:
    """Avoid passing batch decisions to an incompatible legacy judge."""
    tools = tools_for(sample(UnexpectedAI()))
    assert tools.propose_plan("open the local album")["covered"]

    with pytest.raises(ToolFailure, match="BatchJudge"):
        tools.propose_plan(REQUEST, matching="ai")

    with pytest.raises(ToolFailure, match="BatchJudge"):
        tools.configure_matching("batched")

    assert "classic" == tools.session.default_matching


@pytest.mark.parametrize("config", [{"max_judge_calls": 0}, {"weights": FactorWeights(judge=0)}])
def test_respect_disabled_judging(config: SampleOptions) -> None:
    """Honor the setting that disables model judging."""
    judge = Recorder()
    tools = tools_for(sample(judge, **config))

    with pytest.raises(ToolFailure, match="disabled"):
        tools.configure_matching("ai")

    assert not judge.batches


def test_revision_keeps_accepted_steps_and_cannot_restore_rejected_steps_after_a_detour() -> None:
    """Preserve accepted steps and rejection bans across a detour."""
    judge = Recorder()
    tools = tools_for(sample(judge))
    tools.propose_plan(REQUEST, matching="batched")
    _driver(tools).state = ObservedState(visible=frozenset({"elsewhere"}))
    result = tools.revise_plan([2], "Use the other folder", matching="ai")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert result["revision_applied"] and result["batch_called"]
    assert [
        "local-album/local-album",
        "remote-folder/remote-folder",
    ] == [s["ref"] for s in records(result["steps"])]
    assert 2 == len(judge.batches)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "Use the other folder" == present(judge.batches[1].feedback).note
    assert "classic" == tools.session.default_matching
    assert not _driver(tools).executed
    before = tools.session.proposal
    judge.reply = [-1, -1]
    failed = tools.revise_plan(
        [], revised_intents=["open the album", "open the folder"], matching="ai"
    )
    assert not failed["revision_applied"] and tools.session.proposal is before


def test_reconfigure_ranking_keeps_resolver_slots_and_batch_judge() -> None:
    """Keep slot resolution and batch judging intact when ranking changes."""
    library = load_library(FIXTURES / "scenarios")
    judge = Recorder()
    p = Planner(
        library,
        SearchIndex.build(library),
        batch_judge=judge,
        resolve_phrase=resolve,
        text_slots=("body",),
    )
    tools = tools_for(p)
    tools.configure_matching("batched")
    tools.configure_ranking(["keyword"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert tools.session.planner.resolve_phrase is resolve
    assert tools.session.planner.batch_judge is judge
    assert {"body"} == tools.session.planner.text_slots
    assert "batched" == tools.session.default_matching


@pytest.mark.parametrize("phrases", [True, False])
def test_preferred_surface_can_resolve_ties_and_change_after_a_detour(phrases: bool) -> None:
    """Allow a new surface preference to settle a tie after a detour."""
    judge = Recorder()
    p = sample(judge, phrases=phrases)
    p.ui_surfaces = {name: name.split("-")[0] for name in p.lib.scenarios}
    tools = tools_for(p)
    tools.configure_matching("batched")
    tools.configure_auto_run(0)
    first = tools.propose_plan("open the album", ui_preferences=["remote"])
    assert "remote-album/remote-album" == records(first["steps"])[0]["ref"]
    assert ["remote"] == first["ui_preferences"]
    _driver(tools).state = ObservedState(visible=frozenset({"elsewhere"}))
    revised = tools.revise_plan([], ui_preferences=["local"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert revised["revision_applied"] and revised["ui_preferences"] == ["local"]
    assert "local-album/local-album" == records(revised["steps"])[0]["ref"]
    assert [] == revised["rejected"]

    if phrases:
        assert not judge.batches

    assert not _driver(tools).executed


@pytest.fixture(scope="module")
def frozen() -> tuple[dict[str, Scenario], SearchIndex]:
    """Load the fixture library and build its index once."""
    lib = load_library(FIXTURES / "scenarios")

    return lib, SearchIndex.build(lib)


def _frozen_planner(frozen: tuple[dict[str, Scenario], SearchIndex], judge: Recorder) -> Planner:
    return Planner(
        *frozen, itemizer=judge, judge=judge, resolve_phrase=resolve, text_slots=("body",)
    )


@pytest.mark.parametrize("matching", ["batched", "ai"])
def test_surface_preferences_do_not_bypass_record_checks_or_review(
    frozen: tuple[dict[str, Scenario], SearchIndex], matching: Literal["classic", "batched", "ai"]
) -> None:
    """Keep record validation and review mandatory across surface preferences."""
    judge = Recorder()
    tools = tools_for(_frozen_planner(frozen, judge))
    _driver(tools).state = initial("screen-31")
    bad = tools.propose_plan("open shot sh9999", matching=matching, ui_preferences=["standalone"])
    assert not bad["covered"] and not bad["batch_called"]
    revision = tools.revise_plan([1], matching=matching, ui_preferences=["chat"])
    assert not revision["revision_applied"]
    assert not judge.batches
    good = tools.propose_plan(GET, matching=matching, ui_preferences=["standalone"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert good["requires_review"] and good["ui_preferences"] == ["standalone"]
    assert "review_version/open-latest" == records(good["steps"])[-1]["ref"]
    assert "shot" not in record(good["bindings"]) and len(judge.batches) == 1
    assert not _driver(tools).executed


def test_all_known_successes_keep_their_existing_results_without_judging(
    frozen: tuple[dict[str, Scenario], SearchIndex], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preserve known successful routes without extra judge calls."""
    judge = Recorder()
    planner = _frozen_planner(frozen, judge)
    plan_request = planner.plan_request

    def batched(
        text: str,
        state: ObservedState,
        *,
        trace: bool = False,
        ui_preferences: Sequence[str] | None = None,
        matching: Literal["classic", "batched", "ai"] = "classic",
    ) -> Plan:
        return plan_request(
            text, state, trace=trace, ui_preferences=ui_preferences, matching="batched"
        )

    monkeypatch.setattr(planner, "plan_request", batched)

    for case in SUCCESSES:
        check_answer(planner, case)

    assert not judge.batches


@pytest.mark.parametrize(
    "case_id,expected,field,bindings",
    [
        ("009", ["browse_project/inspect-shot-list"], "shots", {}),
        ("033", ["play_version/play-preview"], None, {}),
        ("045", ["check_job/submit-review"], None, {}),
        ("056", ["inspect_failed_job/inspect-failed-review"], None, {}),
        ("062", ["submit_task/send-task-for-review"], None, {}),
        (
            "079",
            ["submit_task/choose-animation-task", "update_task/start-task"],
            None,
            {"task": "ORBIT_sh0040_anim"},
        ),
        (
            "080",
            ["update_task/pick-task", "submit_task/send-task-for-review"],
            None,
            {"task": "ORBIT_sh0040_anim"},
        ),
    ],
)
def test_successes_from_the_qml_replay(
    frozen: tuple[dict[str, Scenario], SearchIndex],
    case_id: str,
    expected: list[str],
    field: str | None,
    bindings: dict[str, str],
) -> None:
    """Reproduce successful QML matches using recorded inputs without a live model."""
    # Check what the first choice would do, independently of any model or Qt installation.
    case = next(r for r in REQUESTS if r["case"] == f"archive-ph0_{case_id}")
    judge = Recorder([0])
    planner = _frozen_planner(frozen, judge)
    plan = planner.plan_request(case["request"], initial(case["screen"]), matching="batched")
    assert plan.path == expected and not plan.gaps
    assert plan.steps[-1].answer == field
    assert plan.bindings == bindings
    # Every clause now has a checked local reading, including the old status tie.
    assert not plan.requires_review and not judge.batches


@pytest.mark.parametrize("screen", ["screen-30", "screen-31", "screen-32"])
@pytest.mark.parametrize("text", [GET, GET.replace("any", "a")])
def test_delegated_reference_uses_original_record_rules(
    frozen: tuple[dict[str, Scenario], SearchIndex], screen: str, text: str
) -> None:
    """Apply the original record constraints to delegated references."""
    judge = Recorder()
    planner = _frozen_planner(frozen, judge)
    state = initial(screen)
    driver = FakeDriver(state)
    chooser = Choice()
    session = Session(planner, PlanTracker(driver, library=planner.lib, stepwise=True), chooser)
    proposal = session.propose(text, matching="batched")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not proposal.plan.gaps
    assert ["open_shot/pick-shot", "review_version/open-latest"] == proposal.plan.path[-2:]
    assert not chooser.calls and not driver.executed
    (question,) = judge.batches[0].questions
    assert "get its latest version" == question.intent
    session.approve()
    session.advance()
    assert chooser.calls == ["shot"] and len(judge.batches) == 1
    assert present(session.state).bindings["project"] == state.selection.get("project", "ORBIT")
    assert "sh0010" == present(session.state).bindings["shot"]


@pytest.mark.parametrize("wording", ["delete", "rename", "download", "do not get"])
def test_weak_similarity_blocks_the_entire_request_before_calling_ai(
    frozen: tuple[dict[str, Scenario], SearchIndex], wording: str
) -> None:
    """Block weak requests before spending a model call."""
    judge = Recorder()
    planner = _frozen_planner(frozen, judge)
    state = initial("screen-31")
    result = planner.plan_request(GET.replace("get", wording), state, matching="batched")
    assert result.path == ["GAP"] and not result.bindings
    assert not judge.batches


@pytest.mark.parametrize("matching", ["classic", "batched", "ai"])
@pytest.mark.parametrize("verb", ["open", "show"])
def test_selected_child_cannot_switch_to_a_literal_parent(
    frozen: tuple[dict[str, Scenario], SearchIndex],
    matching: Literal["classic", "batched", "ai"],
    verb: str,
) -> None:
    """Prevent a selected child record from silently changing its parent."""
    # wanna-split: ignore[WS201]  # the act of the test, read beside its assert
    planner = _frozen_planner(frozen, Recorder())
    state = initial("screen-30")
    text = f"Open any shot and {verb} its latest version of sh0040"
    plan = planner.plan_request(text, state, matching=matching)
    assert plan.path == ["GAP"] and not plan.bindings


@pytest.mark.parametrize(
    "text",
    [
        "The selected version",
        "Do not play the selected version",
        "Play the selected version tomorrow",
        "Play the audio track for the selected version",
    ],
)
def test_whole_commands_with_extra_or_missing_words_are_not_substitutions(
    frozen: tuple[dict[str, Scenario], SearchIndex], text: str
) -> None:
    """Reject whole-command substitutions with extra or missing words."""
    judge = Recorder()
    planner = _frozen_planner(frozen, judge)
    result = planner.plan_request(text, initial("screen-21"), matching="ai")
    assert result.path == ["GAP"] and not judge.batches


def test_unsupported_requests_cannot_run_even_if_judge_always_accepts(
    frozen: tuple[dict[str, Scenario], SearchIndex],
) -> None:
    """Keep unsupported commands blocked even when the judge accepts everything."""
    judge = Recorder()
    planner = _frozen_planner(frozen, judge)
    cases = [(case, case["request"]) for case in REFUSALS]
    cases.extend((case, text) for case in SUPPORTED for text in modifiers(case["request"]))

    for case, text in cases:
        before = len(judge.batches)
        result = planner.plan_request(text, initial(case["screen"]), matching="batched")
        assert len(judge.batches) - before == int(result.batch_called), text

        if text in WITHDRAWALS:
            assert result.cancelled and not result.steps and not result.batch_called, text

            continue

        assert result.requires_review or result.path == ["GAP"], text


@pytest.mark.parametrize(
    "text,screen",
    [(GET, "screen-31"), ("Delete the selected version", "screen-21")],
)
def test_an_overconfident_judge_cannot_auto_run_approximate_matches(
    frozen: tuple[dict[str, Scenario], SearchIndex], text: str, screen: str
) -> None:
    """Require review for approximate matches despite high judge confidence."""
    judge = Recorder()
    planner = _frozen_planner(frozen, judge)
    state = initial(screen)
    driver = FakeDriver(state)
    chooser = Choice()
    tracker = PlanTracker(driver, library=planner.lib)
    session = Session(planner, tracker, chooser, default_matching="batched")
    assert not session.turn(Turn.NEW, text)
    assert session.state is None and not driver.executed and not chooser.calls
    assert present(session.proposal).plan.requires_review and len(judge.batches) == 1
    assert PlanTools(session, response_version=1).show_plan()["requires_review"]

    with pytest.raises(ValueError, match="Review"):
        tracker.start(present(session.proposal).plan)

    session.discard()
    assert not driver.executed


def test_matching_an_exact_command_does_not_require_extra_review() -> None:
    """Let exact commands proceed without an unnecessary review."""
    judge = Recorder()
    p = sample(judge)
    driver = FakeDriver(EMPTY)
    s = Session(p, PlanTracker(driver, library=p.lib), UnexpectedAI(), default_matching="batched")
    s.turn(Turn.NEW, "open the local album")
    assert ["local-album"] == [step.id for step in driver.executed]
    assert not judge.batches and not s.proposal


def test_reviewing_a_gap_can_ask_once_without_changing_default(
    frozen: tuple[dict[str, Scenario], SearchIndex],
) -> None:
    """Allow a one-time gap review without changing the session default."""
    judge = Recorder()
    tools = tools_for(_frozen_planner(frozen, judge))
    _driver(tools).state = initial("screen-31")
    assert not tools.propose_plan(GET)["covered"]
    revised = tools.revise_plan([1], matching="ai")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert revised["revision_applied"] and revised["covered"]
    assert 1 == len(judge.batches)
    assert not tools.propose_plan(GET)["covered"]


def test_forced_review_preserves_quoted_text_and_refuses_a_bad_id(
    frozen: tuple[dict[str, Scenario], SearchIndex],
) -> None:
    """Preserve quoted text and reject invalid IDs during forced review."""
    judge = Recorder()
    p = _frozen_planner(frozen, judge)
    state = initial("screen-21")
    text = 'write a review note about "Light and shade, then framing"'
    plan = p.plan_request(text, state, matching="ai")
    assert "Light and shade, then framing" == plan.bindings["body"]
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert 1 == len(judge.batches[0].questions)

    for request in (
        "open shot sh9999",
        "bring me sh9999",
        "open shot <shot>",
        'look at "open shot sh0010',
        " and open the latest version",
    ):
        assert ["GAP"] == p.plan_request(request, state, matching="ai").path

    assert 1 == len(judge.batches)


def test_pin_overrides_batch_selection() -> None:
    """Honor a pin even when the batch judge selects its target."""
    judge = Recorder()
    p = sample(judge)
    obs = replace(EMPTY, pins=frozenset({Pin(Target("local-album"))}))
    result = p.plan_request(REQUEST, obs, matching="batched")
    assert result.path == ["GAP"] and not result.bindings


def test_mcp_exposes_default_and_per_call_choices() -> None:
    """Expose session and per-request matching preferences through MCP."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import CallToolResult

    from clew.mcp_server import register_planning

    tools = tools_for(sample(Recorder()))
    server = MCPServer(name="batch-test")
    register_planning(server, tools)

    async def run() -> None:
        schemas = {t.name: t.input_schema for t in await server.list_tools()}

        for name, field in (
            ("configure_matching", "default_matching"),
            ("propose_plan", "matching"),
            ("revise_plan", "matching"),
        ):
            assert field in schemas[name]["properties"]

        with pytest.raises(ToolError):
            await server.call_tool("configure_matching", {"default_matching": "unknown"})

        await server.call_tool("configure_matching", {"default_matching": "batched"})
        await server.call_tool("configure_auto_run", {"auto_run_max_steps": 0})
        args = {"request": "open the local album"}
        first = await server.call_tool("propose_plan", {**args, "matching": "ai"})
        assert isinstance(first, CallToolResult)
        assert present(first.structured_content)["batch_called"]
        second = await server.call_tool("propose_plan", args)
        assert isinstance(second, CallToolResult)
        assert not present(second.structured_content)["batch_called"]
        revised = await server.call_tool("revise_plan", {"rejected_steps": [], "matching": "ai"})
        assert isinstance(revised, CallToolResult)
        assert present(revised.structured_content)["batch_called"]
        assert "batched" == tools.session.default_matching

    asyncio.run(run())


@pytest.mark.parametrize(
    "response,ok",
    [
        (" [1, 1] ", True),
        ("[0]", False),
        ("[0,-1]", False),
        ("[0,true]", False),
        ("nonsense", False),
    ],
)
def test_local_backend_uses_one_call_and_preserves_repeated_indices(
    response: str, ok: bool
) -> None:
    """Keep repeated positions distinct within a single local model request."""
    calls = []

    def complete(system: str, user: str, schema: dict[str, object], max_tokens: int) -> str:
        calls.append(json.loads(user.split("\n", 1)[1]))
        assert schema["minItems"] == schema["maxItems"] == 2

        return response

    llm = LocalLLM(SimpleNamespace(complete=complete), retries=5)
    assert isinstance(llm, BatchJudge)
    result = sample(llm).plan_request(REQUEST, EMPTY, matching="batched")
    assert len(calls) == 1 and len(calls[0]["questions"]) == 2
    assert result.path == (
        ["remote-album/remote-album", "remote-folder/remote-folder"] if ok else ["GAP"]
    )
