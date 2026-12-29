"""Tests for comparing two versions of a scenario library with the CLI."""

import json
from pathlib import Path
from shutil import copytree

import pytest

from clew.cli import main

GOOD = Path(__file__).parent / "fixtures" / "good"


@pytest.mark.parametrize(("old", "new", "field"), [
    ("# Look only.", "# A comment.", ""),
    ("# step: play", "# step: play\n    # example: start playback", "steps/play/phrases"),
    ("presses play", "starts playback", "steps/play/action"),
    ("Narrow the list", "Filter the list", "steps/filter-shots/action_tip"),
    ("sh0040", "sh0060", "examples"),
    ("play_button", "pause_button", "steps/play/action_target"),
])
def test_compare_edits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old: str, new: str, field: str
) -> None:
    """Highlight edits between the original and revised inputs."""
    edited = copytree(GOOD, tmp_path / "edited")
    suffix = "layout.yaml" if old == "play_button" else "feature"
    file = edited / f"review_version.{suffix}"
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new), encoding="utf-8")
    assert main(["compare", str(GOOD), str(edited)]) == int(bool(field))
    report = json.loads(capsys.readouterr().out)

    if not field:
        assert {} == report

        return

    changes = report["review_version"]
    assert changes[field]["before"] != changes[field]["after"]

    if field.endswith(("action", "action_tip")):
        assert any(key.startswith("search/step:") for key in changes)


def test_compare_directories(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Compare corresponding files across directories."""
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 1 == main(["compare", str(tmp_path), str(GOOD)])
    assert "added" == json.loads(capsys.readouterr().out)["plain"]
    assert 1 == main(["compare", str(GOOD), str(tmp_path)])
    assert "removed" == json.loads(capsys.readouterr().out)["plain"]
    assert 2 == main(["compare", str(GOOD), str(tmp_path / "missing")])
    (tmp_path / "bad.feature").write_text("invalid", encoding="utf-8")
    assert 2 == main(["compare", str(GOOD), str(tmp_path)])
