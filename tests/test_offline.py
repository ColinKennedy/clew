"""ClewKit must work on a computer with no internet and no model files."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from clew import Planner, RankingConfig
from clew.cli import main
from clew.index import DEFAULT_MODEL, EXAMPLE_MODEL, Embedder, SearchIndex
from clew.thresholds import ThresholdTest, run_thresholds
from test_nearest import FEATURE, LAYOUT, REFUSED, STATE, resolve


@pytest.fixture(autouse=True)
def lookups(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Refuse every outside address and record it. The model cache is empty."""
    seen: list[str] = []
    resolve_address, connect = socket.getaddrinfo, socket.socket.connect
    local = {None, "", "localhost", "127.0.0.1", "::1"}

    def guarded_lookup(
        host: bytes | str | None,
        port: bytes | str | int | None,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> object:
        if host in local:
            return resolve_address(host, port, family, type, proto, flags)

        seen.append(str(host))

        raise socket.gaierror("no network in this test")

    def guarded_connect(
        self: socket.socket, address: tuple[object, ...] | str | bytes
    ) -> None:
        if not isinstance(address, tuple) or address[0] in local:
            return connect(self, address)

        seen.append(str(address[0]))

        raise OSError("no network in this test")

    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path / "models"))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)

    return seen


@pytest.fixture
def scenarios(tmp_path: Path) -> Path:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "shots.feature").write_text(FEATURE, encoding="utf-8")
    (folder / "shots.layout.yaml").write_text(LAYOUT, encoding="utf-8")

    return folder


@pytest.mark.filterwarnings("error")
def test_index_and_planner_need_no_model(  # colint: ignore[API-002] - pytest passes the fixture
    scenarios: Path, tmp_path: Path, lookups: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Build and search an index offline without installing a model."""
    index = tmp_path / "index"
    assert 0 == main(["index", str(scenarios), "--output", str(index)])
    assert "model none" in capsys.readouterr().err
    config = RankingConfig(refused_requests=REFUSED)
    planner = Planner.from_paths(scenarios, index, config=config, resolve_phrase=resolve)

    for request in ("approve the shot", "이 샷 승인해줘", "이 샷 바로 승인해줘"):
        assert ["shots/approve"] == planner.plan_request(request, STATE).path, request

    assert not lookups


# API-002: pytest passes the fixture.
def test_index_help_says_how_to_get_the_model_back(  # colint: ignore[API-002]
    capsys: pytest.CaptureFixture[str]
) -> None:
    """Explain how to restore optional model support in CLI help."""
    with pytest.raises(SystemExit) as stopped:
        main(["index", "--help"])

    text = " ".join(capsys.readouterr().out.split())
    assert 0 == stopped.value.code
    assert f"add --model {DEFAULT_MODEL} --download" in text


def test_threshold_tests_need_no_model(scenarios: Path, tmp_path: Path, lookups: list[str]) -> None:
    """Run threshold evaluation without a model or network connection."""
    (tmp_path / "cases.feature").write_text(
        "Feature: Cases\n  Scenario: Weather\n    When request show the weather\n"
        "    Then reject request\n",
        encoding="utf-8",
    )
    path = tmp_path / "test.yaml"
    path.write_text("scenarios: scenarios\ncases: [cases.feature]\n", encoding="utf-8")
    report = run_thresholds(ThresholdTest.load(path), tmp_path / "report")
    assert not report.problems
    path.write_text(
        "scenarios: scenarios\ncases: [cases.feature]\nembeddings: true\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="not on this computer"), pytest.warns(RuntimeWarning):
        run_thresholds(ThresholdTest.load(path), tmp_path / "report")

    assert not lookups


# API-002: pytest passes the fixture.
def test_a_missing_model_fails_at_once_and_says_what_to_do(  # colint: ignore[API-002]
    scenarios: Path, tmp_path: Path, lookups: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Report missing model files immediately with recovery instructions."""
    command = ["index", str(scenarios), "--output", str(tmp_path / "index"), "--model"]

    with pytest.warns(RuntimeWarning, match="does not download models by itself"):
        assert 2 == main([*command, DEFAULT_MODEL])

    error = capsys.readouterr().err
    assert "Leave out --model" in error and "--download" in error
    assert not lookups


def test_only_an_explicit_request_may_download(
    scenarios: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Allow model downloads only after an explicit request."""
    local_only = []

    def refuse(*_args: object, local_files_only: bool, **_options: object) -> None:
        local_only.append(local_files_only)

        raise ValueError("stopped by the test")

    monkeypatch.setattr("fastembed.TextEmbedding", refuse)
    command = ["index", str(scenarios), "--output", str(tmp_path / "index"), "--model", "any"]

    with pytest.warns(RuntimeWarning):
        assert main(command) == main([*command, "--download"]) == 2
        assert not Embedder("any").available

    assert [True, False, True] == local_only


def test_korean_requests_work_when_the_configured_model_is_missing(
    scenarios: Path, lookups: list[str]
) -> None:
    """Keep Korean matching usable when configured model files disappear."""
    config = RankingConfig(refused_requests=REFUSED, example_model=EXAMPLE_MODEL)
    planner = Planner.from_paths(scenarios, config=config, resolve_phrase=resolve)

    with pytest.warns(RuntimeWarning, match="does not download models by itself") as warned:
        for _ in range(2):
            plan = planner.plan_request("이 샷 바로 승인해줘", STATE)
            assert plan.path == ["shots/approve"] and not plan.requires_review

    assert 1 == len(warned)
    assert ["GAP"] == planner.plan_request("이 샷 바로 삭제해줘", STATE).path
    assert not lookups


def test_an_index_with_a_model_still_plans_without_its_files(
    scenarios: Path, tmp_path: Path, lookups: list[str]
) -> None:
    """Search a model-built index offline without its original model."""
    index = tmp_path / "index"
    assert 0 == main(["index", str(scenarios), "--output", str(index)])
    manifest = json.loads((index / "manifest.json").read_text(encoding="utf-8"))
    manifest["model"] = {"name": DEFAULT_MODEL, "dim": 2}
    (index / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    # NOTE: `numpy` is slow to load; only this code path needs it.
    import numpy as np

    np.save(index / "embeddings.npy", np.ones((manifest["doc_count"], 2), dtype=np.float32))
    assert SearchIndex.load(index).model_name == DEFAULT_MODEL
    planner = Planner.from_paths(scenarios, index, resolve_phrase=resolve)

    with pytest.warns(RuntimeWarning, match="does not download models by itself"):
        plan = planner.plan(["approve the shot"], STATE)

    assert "shots/approve" in plan.path
    assert not lookups
