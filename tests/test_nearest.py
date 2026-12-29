"""Korean requests matched by similar wording, when no example line explains every word."""

import io
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, TypedDict, Unpack

import pytest

from clew import (
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    Planner,
    PlanTracker,
    RankingConfig,
    SearchIndex,
    Step,
)
from clew.cli import main
from clew.loader import parse_library
from clew.session import Session

FEATURE = """# __version__: 1.0.0
Feature: Shots
  Scenario Outline: Review a shot
    # step: open-shot
    # example: open shot <shot>
    # example(ko): <shot> 샷 열어줘
    When the user opens shot "<shot>"
    Then shot "<shot>" is selected

    # step: approve
    # example: approve the shot
    # example(ko): 이 샷 승인해줘
    Given shot "<shot>" is selected
    When the user approves the shot

    # step: read-status
    # example(ko): 이 샷 상태 보여줘
    Given shot "<shot>" is selected
    Then the user looks at the status

    # step: write-note
    # example(ko): <body>라고 노트 남겨줘
    When the user writes the note "<body>"

    Examples:
      | shot   | body  |
      | sh0040 | Light |
"""
LAYOUT = """__version__: "1.0.0"
feature: shots.feature
scenario: Review a shot
start: [shots]
steps:
  open-shot: {action: shots}
  approve: {action: shots}
  read-status: {explanation: shots}
  write-note: {action: shots}
"""
LIBRARY = parse_library({"shots": (FEATURE, LAYOUT)})
REFUSED = ("샷 삭제해줘", "샷 이름 바꿔줘")
STATE = ObservedState(visible=frozenset({"shots"}), selection={"shot": "sh0010"})

"""Cutoffs that accept any score, so that only the fixed rules can stop a request."""


class Settings(TypedDict, total=False):
    """Nearest-match settings that a test may override."""

    near_run: float
    near_run_lead: float
    near_ask: float
    near_ask_lead: float
    refused_requests: tuple[str, ...]


# Stays here because it needs Settings at import.
ANYTHING: Settings = {  # colint: ignore[STY-004]
    "near_run": 0.0,
    "near_run_lead": 0.0,
    "near_ask": 0.0,
    "near_ask_lead": 0.0,
    "refused_requests": ("날씨",),
}


# API-002: the planner sets this signature.
def resolve(  # colint: ignore[API-002]
    match: PhraseMatch, state: ObservedState
) -> PhraseResolution:
    """Like a real host, say which record "this shot" is."""
    if match.ref == "shots/write-note":
        return PhraseResolution(match.values)

    return PhraseResolution({"shot": state.selection["shot"], **match.values})


def planner(**settings: Unpack[Settings]) -> Planner:
    """Build a phrase-matching planner with the given ranking settings."""
    config = RankingConfig(use_meaning=False, refused_requests=REFUSED)

    return Planner(
        LIBRARY,
        SearchIndex.build(LIBRARY),
        replace(config, **settings),
        text_slots=frozenset({"body"}),
        resolve_phrase=resolve,
    )


def _outcome(request: str, **settings: Unpack[Settings]) -> tuple[list[str], bool]:
    plan = planner(**settings).plan_request(request, STATE)

    return [ref.removeprefix("shots/") for ref in plan.path], plan.requires_review


def test_a_close_request_runs_and_a_less_certain_one_asks() -> None:
    """Distinguish confident execution from a match requiring confirmation."""
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert (["approve"], False) == _outcome("이 샷 바로 승인해줘")
    assert (["approve"], True) == _outcome("이 샷 바로 승인해줘", near_run=0.99)
    assert (["approve"], True) == _outcome("이 샷 바로 승인해줘", near_run_lead=0.99)
    assert ["GAP"] == _outcome("이 샷 바로 승인해줘", near_ask=0.99)[0]
    assert ["GAP"] == _outcome("이 샷 바로 승인해줘", near_ask_lead=0.99)[0]


def test_refused_requests_and_similar_ones_are_refused() -> None:
    """Keep near variants of refused requests blocked."""
    for request in (*REFUSED, "이 샷 삭제해줘", "이 샷 바로 삭제해 주세요"):
        assert ["GAP"] == _outcome(request)[0], request


def test_without_refused_requests_every_word_needs_an_example() -> None:
    """Require example coverage for every word when no refusals are available."""
    assert ["GAP"] == _outcome("이 샷 바로 승인해줘", refused_requests=())[0]
    assert (["approve"], False) == _outcome("이 샷 승인해 주세요", refused_requests=())


def test_free_text_without_quotes_asks() -> None:
    """Ask before interpreting unquoted free text."""
    assert (["write-note"], False) == _outcome('"승인됨"이라고 새 노트 남겨줘', near_run=0.5)
    assert (["write-note"], True) == _outcome("승인됨이라고 새 노트 남겨줘", near_run=0.5)


@pytest.mark.parametrize(
    "request_text",
    [
        "지금 이 샷 승인하지 마",  # do not
        "지금 이 샷 승인 안 해줘",  # not
        "지금 이 샷 승인 취소해줘",  # undo
        "모든 이 샷 승인해줘",  # all
        "준비되면 이 샷 승인해줘",  # if
        "내일 이 샷 승인해줘",  # tomorrow
        "지금 이 샷 승인해줘 ZX81",  # a name nothing takes
        "지금 asset_77 샷 열어줘",  # not shaped like a shot
    ],
)
def test_words_that_letters_cannot_judge_stop_the_request(request_text: str) -> None:
    """Stop when character similarity cannot distinguish the intended words."""
    assert ["GAP"] == _outcome(request_text, **ANYTHING)[0]


def test_showing_and_changing_are_never_exchanged() -> None:
    """Keep inspection requests distinct from commands that modify data."""
    assert ["read-status"] == _outcome("지금 이 샷 승인됐어?", **ANYTHING)[0]
    assert _outcome("지금 이 샷 상태 바꿔줘", **ANYTHING)[0] != ["read-status"]


def test_a_named_record_reaches_the_host() -> None:
    """Deliver the explicitly named record to the host."""
    seen = []

    def select_first(match: PhraseMatch, state: ObservedState) -> PhraseResolution:
        seen.append((match.ref, dict(match.values)))

        return PhraseResolution(match.values, before=("shots/open-shot",))

    near = planner()
    near.resolve_phrase = select_first
    plan = near.plan_request("sh0020 이 샷 바로 승인해줘", STATE)
    assert ("shots/approve", {"shot": "sh0020"}) == seen[-1]
    assert ["shots/open-shot", "shots/approve"] == plan.path


def test_joined_commands_each_need_an_example() -> None:
    """Require an example for each action in a compound request."""
    assert ["approve", "read-status"] == _outcome("이 샷 바로 승인하고 이 샷 상태 바로 보여줘")[0]
    assert ["GAP"] == _outcome("이 샷 바로 승인하고 이 샷 삭제해줘")[0]


def test_an_unsure_match_waits_for_approval_and_can_be_rejected() -> None:
    """Allow rejection of uncertain matches before execution."""

    class App:
        ran: ClassVar[list[str]] = []

        def observe(self) -> ObservedState:
            return STATE

        def execute(self, step: Step) -> None:
            self.ran.append(step.id)

    near = planner(near_run=0.99)
    session = Session(near, PlanTracker(App(), library=near.lib), filler=SimpleNamespace())
    assert session.propose("이 샷 바로 승인해줘").plan.requires_review
    assert not App.ran
    assert "shots/approve" not in session.revise([0]).plan.path
    session.propose("이 샷 바로 승인해줘")
    session.approve()
    assert ["approve"] == App.ran


def test_settings_are_checked() -> None:
    """Reject invalid nearest-match configuration."""
    config = RankingConfig.from_mapping({"refused_requests": ["샷 삭제해줘"]})
    assert ("샷 삭제해줘",) == config.refused_requests
    assert RankingConfig.from_mapping(config.to_dict()) == config

    with pytest.raises(ValueError, match="refused_requests"):
        RankingConfig(refused_requests="샷 삭제해줘")  # type: ignore[arg-type]


def test_lint_prints_korean_to_a_console_that_cannot_show_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report Korean lint diagnostics safely on a limited console."""
    text = FEATURE.replace("Then shot", "Then 샷이 열린다\n    And shot")
    (tmp_path / "shots.feature").write_text(text, encoding="utf-8")
    (tmp_path / "shots.layout.yaml").write_text(LAYOUT, encoding="utf-8")
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    main(["lint", str(tmp_path)])
    console.flush()
    assert rb"\uc0f7" in console.buffer.getvalue()
