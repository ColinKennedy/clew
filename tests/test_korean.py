"""Korean requests matched against ``# example(ko):`` lines, with no model."""

import unicodedata

import pytest

from clew import ObservedState, PhraseResolution, Planner, SearchIndex
from clew.config import RankingConfig
from clew.loader import check_scenario_text, parse_library
from clew.phrases import PhraseIndex
from clew.vocabulary import default_vocabulary
from clew.writer import render_feature

FEATURE = """# __version__: 1.0.0
Feature: Shots
  Scenario Outline: Review a shot
    # step: open-shot
    # example: open shot <shot>
    # example(ko): <shot> 샷 열어줘
    # example(ko): <shot> 열어줘
    When the user opens shot "<shot>"
    Then shot "<shot>" is selected

    # step: play
    # example(ko): 최신 버전 재생해줘
    When the user plays the latest version

    # step: read-status
    # example(ko): 이 버전 상태 보여줘
    # example(ko): 이 버전 승인됐어?
    Then the user looks at the status

    # step: write-note
    # example(ko): <body>에 대한 노트 남겨줘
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
  play: {action: shots}
  read-status: {explanation: shots}
  write-note: {action: shots}
"""


@pytest.fixture(scope="module")
def index() -> PhraseIndex:
    scenario = parse_library({"shots": (FEATURE, LAYOUT)})["shots"]
    return PhraseIndex({("shots", s.id): s for s in scenario.steps}, frozenset({"body"}))


def found(index: PhraseIndex, request: str) -> list[tuple[str, dict[str, str]]] | None:  # colint: ignore[API-002]  # noqa: E501 - calling the object is this function's job
    matches = index.match(request)
    if matches is None:
        return None
    return [(m.ref.removeprefix("shots/"), dict(m.values)) for m in matches]


@pytest.mark.parametrize(
    "request_text",
    [
        "최신 버전 재생해줘",
        "최신 버전을 재생해 주세요",
        "최신버전 좀 재생해줄래?",
        "최신 버전 틀어줘",
        "최신 버전 재생",
        unicodedata.normalize("NFD", "최신 버전 재생해줘"),
    ],
)
def test_spacing_particles_and_politeness(index: PhraseIndex, request_text: str) -> None:
    """Recognize Korean requests across spacing, particle and politeness variants."""
    assert [("play", {})] == found(index, request_text)


@pytest.mark.parametrize("request_text", ["sh0060 열어줘", "sh0060을 열어줘", "sh0060 샷을 띄워줘"])
def test_an_id_is_captured_without_its_particle(index: PhraseIndex, request_text: str) -> None:
    """Keep Korean particles out of captured record identifiers."""
    assert [("open-shot", {"shot": "sh0060"})] == found(index, request_text)


@pytest.mark.parametrize("request_text", ["이 버전 승인됐나요?", "이 버전 승인됐는지 확인해줘"])
def test_question_endings(index: PhraseIndex, request_text: str) -> None:
    """Recognize Korean question endings as requests for information."""
    assert [("read-status", {})] == found(index, request_text)


def test_joined_commands_keep_their_order(index: PhraseIndex) -> None:
    """Preserve execution order when Korean commands are joined."""
    assert [
        ("open-shot", {"shot": "sh0060"}),
        ("play", {}),
    ] == found(index, "sh0060 열고 최신 버전 재생해줘")
    assert [
        ("write-note", {"body": "조명"}),
        ("play", {}),
    ] == found(index, "조명에 대해 노트 남기고 최신 버전 재생해줘")


@pytest.mark.parametrize(
    "request_text",
    [
        "최신 버전 삭제해줘",
        "최신 버전 재생하지 마",
        "이 버전 승인해줘",
        "피자 주문해줘",
        "최신 버전 두 개 재생해줘",
        "sh0060 복제해줘",
        "sh0060 열고 최신 버전 삭제해줘",
        "최신 버전 지우고 조명에 대해 노트 남겨줘",
    ],
)
def test_an_unexplained_word_leaves_the_request_unmatched(
    index: PhraseIndex, request_text: str
) -> None:
    """Reject phrases containing an unexplained word."""
    assert found(index, request_text) is None


def test_english_still_matches(index: PhraseIndex) -> None:
    """Preserve English matching alongside Korean language support."""
    assert [("open-shot", {"shot": "sh0060"})] == found(index, "open shot sh0060")


def test_unknown_language_and_slot_are_errors() -> None:
    """Diagnose unknown language tags and invalid slot references."""
    for old, new, message in (
        ("example(ko): 최신", "example(kr): 최신", "unknown language 'kr'"),
        ("<shot> 샷 열어줘", "<clip>을 열어줘", "unknown slot <clip>"),
    ):
        result = check_scenario_text(FEATURE.replace(old, new), LAYOUT, name="shots")
        assert any(message in d.message for d in result.diagnostics)


def test_tagged_examples_survive_writing() -> None:
    """Retain language-tagged examples through scenario serialization."""
    scenario = parse_library({"shots": (FEATURE, LAYOUT)})["shots"]
    feature = render_feature(scenario)
    again = parse_library({"shots": (feature, LAYOUT)})["shots"]
    assert [s.examples for s in again.steps] == [s.examples for s in scenario.steps]


KOREAN_FEATURE = """# __version__: 1.0.0
# language: ko
기능: 샷
  시나리오: 샷 검토하기
    # step: open-shot
    # example(ko): 최신 샷 열어줘
    만일 사용자가 최신 샷을 연다
    그러면 샷이 선택되어 있다

    # step: read-status
    # example(ko): 상태 보여줘
    먼저 샷이 선택되어 있다
    그러면 the user looks at 상태 배지
"""
KOREAN_LAYOUT = """__version__: "1.0.0"
feature: shots.feature
scenario: 샷 검토하기
start: [shots]
steps:
  open-shot: {action: shots}
  read-status: {explanation: shots}
"""


class _Whole:
    def itemize(self, request: str) -> list[str]:
        return [request]


@pytest.mark.parametrize(
    ("request_text", "path"),
    [
        ("최신 샷 열고 상태 보여줘", ["shots/open-shot", "shots/read-status"]),
        ("최신 샷 삭제해줘", ["GAP"]),
        ("latest shot 최신 샷 상태", ["GAP"]),
    ],
)
def test_a_korean_file_runs_and_never_guesses(request_text: str, path: list[str]) -> None:
    """Execute a Korean scenario without guessing missing values."""
    vocabulary = default_vocabulary()
    vocabulary.define("샷이 선택되어 있다", "selected(shot=*)")
    library = parse_library({"shots": (KOREAN_FEATURE, KOREAN_LAYOUT)}, vocabulary=vocabulary)
    config = RankingConfig(use_meaning=False, min_keyword=0.0)
    planner = Planner(
        library,
        SearchIndex.build(library),
        config,
        itemizer=_Whole(),
        resolve_phrase=lambda match, _state: PhraseResolution(
            match.values, selections={"shot": "sh0010"}
        ),
    )
    state = ObservedState(visible=frozenset({"shots"}))
    assert planner.plan_request(request_text, state).path == path
