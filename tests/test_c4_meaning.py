"""C4 with the meaning factor on. Skipped when the embedding model is not on this computer.

Only CI downloads it. ClewKit itself never does so unless asked.

The model cache is fastembed's default location unless ``CLEW_TEST_MODEL_CACHE`` is set,
passed explicitly so the ``cache_dir`` path (used on offline VMs) is exercised.
"""

from __future__ import annotations

import os
import statistics
import tempfile
import time
import warnings
from pathlib import Path

import pytest

from checks import record
from clew import Fact, ObservedState
from clew.config import RankingConfig
from clew.index import DEFAULT_MODEL, Embedder, SearchIndex
from clew.loader import load_library
from clew.planning import Planner

SCENARIOS = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"
CACHE = os.environ.get("CLEW_TEST_MODEL_CACHE") or os.path.join(
    tempfile.gettempdir(), "fastembed_cache"
)
SHOT_OPEN = ObservedState(
    visible=frozenset({"shot_list", "shot_detail", "chat"}),
    facts=frozenset({Fact.of("logged_in"), Fact.of("selected", project="ORBIT")}),
    selection={"shot": "sh0040"},
)


@pytest.fixture(scope="module")
def artifact(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build an index with embeddings, or skip if the model is unavailable."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        embedder = Embedder(DEFAULT_MODEL, cache_dir=CACHE, download="CI" in os.environ)

        if not embedder.available:
            pytest.skip(f"embedding model unavailable: {embedder.failure}")

    path = tmp_path_factory.mktemp("meaning") / "index"
    SearchIndex.build(load_library(SCENARIOS), embedder=embedder).save(path)

    return path


@pytest.fixture(scope="module")
def planner(artifact: Path) -> Planner:
    """Build a planner that uses the embedding index."""
    return Planner.from_paths(SCENARIOS, artifact, config=RankingConfig(model_cache_dir=CACHE))


def test_artifact_stores_embeddings(artifact: Path) -> None:
    """Retain semantic vectors in the saved search artifact."""
    index = SearchIndex.load(artifact, model_cache_dir=CACHE)
    assert (artifact / "embeddings.npy").exists()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert index.model_name == DEFAULT_MODEL
    assert 384 == record(index.manifest["model"])["dim"]
    assert index.embeddings is not None and index.embeddings.shape == (len(index.docs), 384)
    keyword_only = SearchIndex.load(artifact, use_meaning=False)
    assert keyword_only.embeddings is None


def test_meaning_catches_other_words(planner: Planner, artifact: Path) -> None:
    """Match paraphrases that share little vocabulary with the authored step."""
    # No shared keywords strong enough; the meaning factor finds the status badge step.
    result = planner.plan(["see if it was approved"], SHOT_OPEN, trace=True)
    assert ["review_version/pick-version", "review_version/read-status"] == result.path
    assert result.trace is not None and result.trace["meaning"]["enabled"] is True
    off = Planner.from_paths(SCENARIOS, artifact, config=RankingConfig(use_meaning=False))
    assert ["GAP"] == off.plan(["see if it was approved"], SHOT_OPEN).path
    assert ["GAP"] == planner.plan(["order a pizza"], SHOT_OPEN).path


@pytest.mark.parametrize(
    ("intents", "expected"),
    [
        (
            ["pick version v003", "check its status", "play it"],
            [
                "review_version/pick-version",
                "review_version/read-status",
                "review_version/play-version",
            ],
        ),
        (["write a note", "send it"], ["add_note/write-note", "add_note/send-note"]),
        (
            ["compare two versions"],
            ["compare_versions/open-versions", "compare_versions/pick-pair"],
        ),
    ],
)
def test_expected_paths_with_meaning(
    planner: Planner, intents: list[str], expected: list[str]
) -> None:
    """Preserve expected routes when semantic ranking is enabled."""
    assert planner.plan(intents, SHOT_OPEN).path == expected


def test_ranking_under_50ms_with_meaning(planner: Planner) -> None:
    """Check the ranking latency budget with semantic matching enabled."""
    intents = ["pick version v003", "check its status", "play it", "write a note", "send it"]
    planner.plan(intents, SHOT_OPEN)  # loads the model once
    embed_ms, rank_ms = [], []

    for _ in range(20):
        start = time.perf_counter()
        vectors = planner.index.embed_queries(intents)
        embed_ms.append((time.perf_counter() - start) * 1000)
        start = time.perf_counter()
        planner._plan(intents, SHOT_OPEN, query_vectors=vectors)
        rank_ms.append((time.perf_counter() - start) * 1000)

    embedder = planner.index.embedder
    assert embedder is not None
    print(
        f"\nquery embedding (5 intents) {statistics.median(embed_ms):.2f} ms; "
        f"ranking {statistics.median(rank_ms):.2f} ms"
    )
    assert statistics.median(rank_ms) < 50
