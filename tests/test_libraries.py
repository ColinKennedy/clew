"""``load_libraries``: developer and user scenario sources consumed together."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from checks import present
from clew import ObservedState, Planner, SearchIndex, load_libraries, load_library
from clew.cli import main
from clew.index import IndexFormatError
from clew.plugins import GapFiller, GapFillResult
from clew.session import Session
from clew.tracking import PlanTracker
from clew.writer import write_scenario

FIXTURES = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"


def _user_folder(tmp_path: Path, name: str = "mine") -> Path:
    """A user's folder with one scenario named like a developer one, and one new one."""
    folder = tmp_path / name
    library = load_library(FIXTURES)
    first = next(iter(library))
    write_scenario(library[first], folder, name=first)
    renamed = library["add_note"].__class__(
        "Archive the old notes", library["add_note"].steps, start=library["add_note"].start
    )
    write_scenario(renamed, folder, name="archive_notes")

    return folder


def test_one_folder_is_indexed_in_memory_and_writes_nothing(tmp_path: Path) -> None:
    """Build a searchable in-memory library without modifying its directory."""
    folder = tmp_path / "dev"
    shutil.copytree(FIXTURES, folder)
    before = sorted(p.name for p in folder.rglob("*"))
    libraries = load_libraries(folder)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert set(libraries.scenarios) == set(load_library(FIXTURES))
    assert libraries.index is not None
    assert not libraries.index.verify(libraries.scenarios)
    assert sorted(p.name for p in folder.rglob("*")) == before


def test_prebuilt_index_is_used_when_it_matches(tmp_path: Path) -> None:
    """Reuse a prebuilt index only when it matches the source."""
    index_dir = SearchIndex.build(load_library(FIXTURES)).save(tmp_path / "db")
    libraries = load_libraries(FIXTURES, index_dir)
    assert libraries.index is not None
    assert libraries.index.manifest["created"] == SearchIndex.load(index_dir).manifest["created"]


def test_two_sources_merge_and_a_clash_keeps_both(tmp_path: Path) -> None:
    """Keep both scenarios when merged sources share a name."""
    mine = _user_folder(tmp_path)
    libraries = load_libraries(FIXTURES, mine)
    clash = next(iter(load_library(FIXTURES)))
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert clash in libraries.scenarios
    assert f"mine/{clash}" in libraries.scenarios
    assert "archive_notes" in libraries.scenarios
    assert libraries.sources[clash] == str(FIXTURES.resolve())
    assert libraries.sources["archive_notes"] == str(mine.resolve())
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert libraries.notes and clash in libraries.notes[0]
    assert libraries.index is not None
    assert not libraries.index.verify(libraries.scenarios)


def test_prebuilt_index_plus_user_folder_search_finds_both(tmp_path: Path) -> None:
    """Search indexed and user-authored scenarios together."""
    index_dir = SearchIndex.build(load_library(FIXTURES)).save(tmp_path / "db")
    libraries = load_libraries(FIXTURES, index_dir, _user_folder(tmp_path))
    assert libraries.index is not None
    scores = libraries.index.keyword_scores("archive the old notes")
    best = libraries.index.docs[max(range(len(scores)), key=lambda i: scores[i])]
    assert "archive_notes" == best.scenario
    other = libraries.index.keyword_scores("render the shot")
    assert libraries.index.docs[
        max(range(len(other)), key=lambda i: other[i])
    ].scenario in load_library(FIXTURES)


def test_a_renamed_folder_does_not_use_a_stale_index(tmp_path: Path) -> None:
    """Invalidate the index when the source directory changes identity."""
    mine = _user_folder(tmp_path)
    own_index = SearchIndex.build(load_library(mine)).save(tmp_path / "mine_db")
    libraries = load_libraries(FIXTURES, mine, own_index)
    assert libraries.index is not None
    assert not libraries.index.verify(libraries.scenarios)


def test_bad_paths_are_reported(tmp_path: Path) -> None:
    """Identify invalid library paths at load time."""
    with pytest.raises(ValueError, match="neither"):
        load_libraries(tmp_path / "missing")

    index_dir = SearchIndex.build(load_library(FIXTURES)).save(tmp_path / "db")
    mine = _user_folder(tmp_path)

    with pytest.raises(IndexFormatError, match="no scenario folder"):
        load_libraries(mine, index_dir)


def _stale_index_arguments(tmp_path: Path) -> list[str]:
    """Build ``clew evaluate`` arguments pairing a user folder with an older index."""
    folder = _user_folder(tmp_path)
    index_dir = SearchIndex.build(load_library(FIXTURES)).save(tmp_path / "db")
    cases = tmp_path / "cases.feature"
    cases.write_text("Feature: Cases\n", encoding="utf-8")
    output = str(tmp_path / "out.json")

    return ["evaluate", str(cases), str(folder), "--index", str(index_dir), "--output", output]


def test_a_stale_index_says_how_to_fix_it(  # colint: ignore[API-002] - pytest passes the fixture
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Explain how to rebuild an outdated search index."""
    args = _stale_index_arguments(tmp_path)
    assert 2 == main(args)
    assert "rebuild it with 'clew index'" in capsys.readouterr().err


def test_planner_from_paths_finds_a_users_scenario(tmp_path: Path) -> None:
    """Find user-authored scenarios through the path-based planner."""
    planner = Planner.from_paths(FIXTURES, _user_folder(tmp_path))
    plan = planner.plan(["archive the old notes"], ObservedState())
    assert "archive_notes" in {p.scenario for p in plan.steps}


def test_session_swaps_planner_only_when_idle(tmp_path: Path) -> None:
    """Prevent planner replacement from disrupting an active session."""
    class NoFill(GapFiller):
        def fill(self, facts: object, intent: str, pins: object) -> GapFillResult:
            return GapFillResult(False, "no")

    first = Planner.from_paths(FIXTURES)
    second = Planner.from_paths(FIXTURES, _user_folder(tmp_path))

    class Dummy:
        def observe(self) -> object: ...

    session = Session(first, PlanTracker(Dummy(), library=first.lib), NoFill())  # type: ignore[arg-type]
    assert session.idle
    session.use_planner(second)
    assert session.planner is second
    assert "archive_notes" in present(session.tracker.lib).scenarios
