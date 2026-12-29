"""Offline comparison for record names that also occur in polite requests."""

from types import SimpleNamespace

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    Planner,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
)
from clew.session import Session
from fakes import FakeDriver

ASSETS = {"please", "Thanks", "for me", "and", "then", "the", "chair", "Pine", "R42"}
NAMES = {
    "open asset please": "please",
    'open asset "please"': "please",
    "please open asset please": "please",
    "open asset Thanks!": "Thanks",
    "could you open asset Thanks please?": "Thanks",
    'open asset "for me"': "for me",
    'open asset "and"': "and",
    'open asset "then"': "then",
    "open asset the": "the",
}
ORDINARY = {
    "open asset Pine": "Pine",
    "open asset Pine please": "Pine",
    "open asset chair thanks": "chair",
    "please open asset R42": "R42",
    "open asset chair": "chair",
}
NEGATIVE = (
    "open asset missing",
    'open asset "missing"',
    "open asset tomorrow",
    "open asset please or Pine",
    "open asset Pine or chair",
    "open asset and",
    "open asset then",
    "open asset please then erase it",
    "thank you",
    "calculate seven",
)


def _resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    if match.ref == "open/pick" and match.values.get("asset") in ASSETS:
        return PhraseResolution(match.values)

    return None


def _make_session(phrases: bool, defaults: bool = True, verify: bool = True) -> Session:
    pick = Step(
        "pick",
        action='open asset "<asset>"',
        action_target=Target("assets", "<asset>"),
        slots=frozenset({"asset"}),
        results_in=frozenset({Fact.of("selected", asset="<asset>")}),
        phrases=("open asset <asset>",) if phrases else (),
    )
    library = {
        "open": Scenario("open", (pick,), examples=({"asset": "chair"},)),
        "other": Scenario(
            "other", (Step("erase", action="delete song", action_target=Target("songs")),)
        ),
    }
    planner = Planner(
        library,
        SearchIndex.build(library),
        RankingConfig(use_meaning=False),
        itemizer=SimpleNamespace(itemize=lambda text: [text]),
        resolve_phrase=_resolve if verify else None,
    )
    driver = FakeDriver(ObservedState(visible=frozenset({"assets"})))

    return Session(
        planner,
        PlanTracker(driver, library=planner.lib),
        SimpleNamespace(),
        use_example_defaults=defaults,
    )


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("phrases", [False, True])
@pytest.mark.parametrize(("text", "value"), [*NAMES.items(), *ORDINARY.items()])
def test_selected_asset(phrases: bool, text: str, value: str) -> None:
    """Bind the named asset as an explicit choice on the selection step."""
    proposal = _make_session(phrases).propose(text)
    assert ["open/pick"] == proposal.plan.path
    assert proposal.bindings.get("asset") == value
    assert "asset" not in proposal.defaults


@pytest.mark.parametrize("phrases", [False, True])
@pytest.mark.parametrize("text", NEGATIVE)
def test_no_automatic_asset(phrases: bool, text: str) -> None:
    """Leave an ambiguous asset unbound rather than silently choosing an example."""
    proposal = _make_session(phrases).propose(text)
    assert "asset" not in proposal.bindings
    assert proposal.plan.gaps or "asset" in proposal.unbound


# wanna-split: ignore[WS201, WS204]  # short setup and the checks it feeds.
@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("open the asset please", "please"),
        ('please open the asset "then"', "then"),
        ("open asset Pine, please", "Pine"),
        ("open asset please thanks", "please"),
    ],
)
def test_ranked_target_reaches_driver(text: str, name: str) -> None:
    """Deliver the ranked asset target to the driver."""
    session = _make_session(False, defaults=False)
    session.propose(text)
    session.approve()
    driver = session.tracker.driver
    assert isinstance(driver, FakeDriver)
    assert [Target("assets", name)] == [step.action_target for step in driver.executed]
    assert Fact.of("selected", asset=name) in driver.observe().facts


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize(
    "text",
    [
        'open asset "please',
        'open asset "Pine" and "please"',
        'open asset "please" now',
        "open asset please and thank you",
        "open asset please, then delete song",
    ],
)
def test_unresolved_tail_cannot_start_with_example(text: str) -> None:
    """Block execution when the remaining name cannot be resolved."""
    session = _make_session(False)
    plan = session.propose(text).plan
    assert [] == session.start_plan(plan, auto_run=True)
    assert session.state is None
    assert session.proposal and "asset" in session.proposal.unbound


def test_no_resolver_asks_only_when_a_name_is_present() -> None:
    """Ask for a missing resolver only when the user supplied a name."""
    session = _make_session(False, verify=False)
    assert "asset" in session.propose("open asset please").unbound
    assert "asset" in session.propose("open asset").defaults


def test_recover_original_name_even_when_itemizer_dropped_it() -> None:
    """Recover an explicit asset name omitted during request splitting."""
    session = _make_session(False)
    session.planner.itemizer = SimpleNamespace(itemize=lambda text: ["open asset"])
    assert {"asset": "please"} == session.propose("open asset please").bindings


@pytest.mark.parametrize("phrases", [False, True])
@pytest.mark.parametrize("delimiter", ["`", "``"])
@pytest.mark.parametrize("name", ["please", "and", "for me"])
def test_backtick_names(phrases: bool, delimiter: str, name: str) -> None:
    """Preserve asset names delimited by backticks."""
    session = _make_session(phrases)
    proposal = session.propose(f"open asset {delimiter}{name}{delimiter} please")
    assert ["open/pick"] == proposal.plan.path
    assert {"asset": name} == proposal.bindings
    session.approve()
    assert Fact.of("selected", asset=name) in session.tracker.driver.observe().facts


@pytest.mark.parametrize("phrases", [False, True])
@pytest.mark.parametrize("tail", ["`please", "please`", "``please`", "`please``"])
def test_mismatched_backticks_never_supply_an_asset(phrases: bool, tail: str) -> None:
    """Ignore unmatched backticks when extracting asset identifiers."""
    assert "asset" not in _make_session(phrases).propose(f"open asset {tail}").bindings


@pytest.mark.parametrize("phrases", [False, True])
def test_backtick_name_before_polite_suffix(phrases: bool) -> None:
    """Exclude trailing politeness from a quoted asset name."""
    assert {
        "asset": "please"
    } == _make_session(phrases).propose("open asset `please`, thanks").bindings
