"""The optional model for Korean requests. A stand-in replaces it, so nothing is downloaded."""

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from clew import Planner, RankingConfig, SearchIndex
from clew._nearest import prepare
from clew.cli import main
from clew.index import Embedder, ExampleVectors
from clew.thresholds import ThresholdTest, run_thresholds
from test_nearest import FEATURE, LAYOUT, LIBRARY, REFUSED, STATE, resolve

APPROVE, STATUS = "이 샷 승인해줘", "이 샷 상태 보여줘"
MEANS = {
    "통과시켜줘": (APPROVE, 0.9),  # "pass it", which shares no letters with "approve"
    "이 샷 통과시키지 마": (APPROVE, 0.9),  # "do not pass this shot"
    "이 샷 바로 승인해줘": (APPROVE, 0.9),
    "이 샷 얼른 바로 승인해줘": (STATUS, 0.9),
}
"""What the stand-in thinks a request means, and how sure it is."""


class StandIn(Embedder):
    """Every text has a meaning of its own, except the requests in ``MEANS``."""

    def __init__(self, name: str = "stand-in", **_options: object) -> None:
        """Count embedding requests without loading a real model."""
        super().__init__(name)
        self.asked: list[str] = []
        self.axes: dict[str, int] = {}

    def embed_similar(self, texts: Sequence[str]) -> NDArray[np.float32]:
        """Return made-up vectors that give each known sentence its scripted score."""
        self.asked += texts
        rows = np.zeros((len(texts), 256), dtype=np.float32)

        for row, text in zip(rows, texts, strict=True):
            line, score = MEANS.get(text, (text, 0.0))
            row[self.axes.setdefault(text, len(self.axes))] = (1 - score**2) ** 0.5
            row[self.axes.setdefault(line, len(self.axes))] += score

        return rows


class Missing(StandIn):
    """Stand-in for an embedding model whose file cannot be loaded."""

    failure = "no such file"

    def embed_similar(self, texts: Sequence[str]) -> None:  # type: ignore[override]
        """Return nothing, as an unavailable model does."""
        return None


def planner(model: Embedder | None, **settings: object) -> Planner:
    """Build a planner that matches examples with ``model``, if one is given."""
    config = RankingConfig(
        use_meaning=False,
        refused_requests=REFUSED,
        example_model=model.model_name if model else None,
    ).with_settings(settings)
    vectors = ExampleVectors(model) if model else None

    return Planner(
        LIBRARY,
        SearchIndex.build(LIBRARY, examples=vectors),
        config,
        text_slots=frozenset({"body"}),
        resolve_phrase=resolve,
    )


def _outcome(request: str, model: Embedder | None, **settings: object) -> tuple[list[str], bool]:
    plan = planner(model, **settings).plan_request(request, STATE)

    return [ref.removeprefix("shots/") for ref in plan.path], plan.requires_review


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_a_model_suggests_a_step_that_letters_miss() -> None:
    """Let semantic matching suggest an action missed by character similarity."""
    assert ["GAP"] == _outcome("통과시켜줘", None)[0]
    assert (["approve"], True) == _outcome("통과시켜줘", StandIn())
    assert ["GAP"] == _outcome("통과시켜줘", StandIn(), example_model_ask=0.95)[0]
    assert ["GAP"] == _outcome("통과시켜줘", StandIn(), example_model_ask_lead=0.95)[0]


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_a_request_runs_when_both_agree_and_one_is_sure() -> None:
    """Run a shared candidate when at least one matcher is confident."""
    request = "이 샷 바로 승인해줘"
    assert (["approve"], True) == _outcome(request, None, near_run=0.99)
    assert (["approve"], False) == _outcome(request, StandIn(), near_run=0.99)
    assert (["approve"], False) == _outcome(request, StandIn(), example_model_run=0.99)
    unsure = {"near_run": 0.99, "example_model_run": 0.99}
    assert (["approve"], True) == _outcome(request, StandIn(), **unsure)
    unsure = {"near_run": 0.99, "example_model_run_lead": 0.99}
    assert (["approve"], True) == _outcome(request, StandIn(), **unsure)


def test_a_disagreement_asks() -> None:
    """Ask for confirmation when the matchers disagree."""
    sure = {"near_run": 0.4, "near_run_lead": 0.2}
    other = "이 샷 얼른 바로 승인해줘"
    assert (["approve"], False) == _outcome(other, None, **sure)
    assert _outcome(other, StandIn(), **sure)[1]  # The model reads it as "show the status".


def test_only_letters_being_sure_asks() -> None:
    """Require review when character similarity alone supports an action."""
    request = "이 샷 당장 승인해줘"  # The model finds nothing.
    sure = {"near_run": 0.4, "near_run_lead": 0.2}
    assert (["approve"], False) == _outcome(request, None, **sure)
    assert (["approve"], True) == _outcome(request, StandIn(), **sure)


def test_the_fixed_rules_come_before_the_model() -> None:
    """Give deterministic matching rules priority over model suggestions."""
    model = StandIn()
    assert ["GAP"] == _outcome("이 샷 통과시키지 마", model)[0]
    assert "이 샷 통과시키지 마" not in model.asked


def test_exact_and_english_requests_never_use_the_model() -> None:
    """Avoid model calls for exact matches and supported English requests."""
    model = StandIn()
    both = planner(model)
    assert ["shots/approve"] == both.plan_request(APPROVE, STATE).path
    assert ["shots/approve"] == both.plan_request("approve the shot", STATE).path
    both.plan_request("make the shot approved somehow", STATE)
    assert not model.asked


@pytest.mark.parametrize("request_text", ["이 샷 바로 승인해줘", "통과시켜줘", *REFUSED])
def test_without_its_files_letters_decide_alone(request_text: str) -> None:
    """Fall back to character matching when the model files are absent."""
    for settings in ({}, {"near_run": 0.99}):
        expected = _outcome(request_text, None, **settings)
        assert _outcome(request_text, Missing(), **settings) == expected


def test_saved_vectors_need_no_model_for_the_lines(tmp_path: Path) -> None:
    """Use saved example vectors without recomputing them at query time."""
    config = RankingConfig(example_model="stand-in", refused_requests=REFUSED)
    vectors = ExampleVectors(StandIn())
    assert prepare(LIBRARY, config, vectors)
    loaded = SearchIndex.load(SearchIndex.build(LIBRARY, examples=vectors).save(tmp_path / "index"))
    assert loaded.examples is not None and loaded.examples.embedder.model_name == "stand-in"
    assert {"open shot sh0040", APPROVE, *REFUSED} <= set(loaded.examples.saved)
    model = loaded.examples.embedder = StandIn()
    Planner(LIBRARY, loaded, config, resolve_phrase=resolve).plan_request("통과시켜줘", STATE)
    assert {"통과시켜줘"} == set(model.asked)
    combined = SearchIndex.combine([loaded, SearchIndex.build(LIBRARY)])
    assert combined.examples is not None and combined.examples.saved == loaded.examples.saved


@pytest.fixture
def scenarios(tmp_path: Path) -> Path:
    """Write the shot scenario files to a folder."""
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "shots.feature").write_text(FEATURE, encoding="utf-8")
    (folder / "shots.layout.yaml").write_text(LAYOUT, encoding="utf-8")

    return folder


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_index_command_saves_the_vectors(
    scenarios: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Persist example embeddings when building the index from the CLI."""
    config = tmp_path / "ranking.json"
    config.write_text(
        json.dumps({"example_model": "stand-in", "refused_requests": REFUSED}), encoding="utf-8"
    )
    command = ["index", str(scenarios), "--config", str(config), "--output"]
    options = []

    def stand_in(name: str, **given: object) -> Embedder:
        options.append(given["download"])

        return StandIn(name)

    monkeypatch.setattr("clew.index.Embedder", stand_in)
    assert 0 == main([*command, str(tmp_path / "index")])
    assert "matched without a model" in capsys.readouterr().err
    assert 0 == main([*command, str(tmp_path / "index"), "--download"])
    assert [False, True] == options
    texts = json.loads((tmp_path / "index" / "examples.json").read_text(encoding="utf-8"))
    assert {APPROVE, "sh0040 샷 열어줘", *REFUSED} <= set(texts)
    monkeypatch.setattr("clew.index.Embedder", Missing)
    capsys.readouterr()
    assert 2 == main([*command, str(tmp_path / "other")])
    error = capsys.readouterr().err
    assert "no such file" in error and "--download" in error


def test_threshold_tests_compare_with_and_without_the_model(
    scenarios: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compare the same threshold cases with and without semantic matching."""
    (tmp_path / "cases.feature").write_text(
        "Feature: Cases\n  Scenario: Weather\n    When request 날씨 알려줘\n"
        "    Then reject request\n",
        encoding="utf-8",
    )
    data = {
        "scenarios": "scenarios",
        "cases": ["cases.feature"],
        "settings": {"refused_requests": ["샷 삭제해줘"]},
        "candidates": {"model": {"example_model": "stand-in"}},
    }

    def run(**changes: object) -> list[str]:
        path = tmp_path / "test.yaml"
        path.write_text(json.dumps({**data, **changes}), encoding="utf-8")
        report = run_thresholds(ThresholdTest.load(path), tmp_path / "report", jobs=1)

        return [row["name"] for row in report.rows]

    models: list[StandIn] = []

    def stand_in(name: str, **_options: object) -> StandIn:
        models.append(StandIn(name))

        return models[-1]

    monkeypatch.setattr("clew.thresholds.Embedder", stand_in)
    assert "model" in run()
    assert len(models) == 1 and "날씨 알려줘" in models[0].asked
    run(candidates={})
    assert 1 == len(models)

    with pytest.raises(ValueError, match="one example_model at a time"):
        run(candidates={name: {"example_model": name} for name in ("one", "two")})

    monkeypatch.setattr("clew.thresholds.Embedder", Missing)

    with pytest.raises(ValueError, match="stand-in is not on this computer"):
        run()


def test_settings_are_checked() -> None:
    """Reject invalid model settings before attempting inference."""
    config = RankingConfig.from_mapping({"example_model": "any", "refused_requests": ["a"]})
    assert RankingConfig.from_mapping(config.to_dict()) == config

    with pytest.raises(ValueError, match="needs refused_requests"):
        RankingConfig(example_model="any")
