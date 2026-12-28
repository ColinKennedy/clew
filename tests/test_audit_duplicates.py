from __future__ import annotations

import json
from pathlib import Path

import pytest

from clew.cli import main


def test_audit_prompt_accepts_multiple_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Include every supplied path in the duplicate audit."""
    folder = tmp_path / "main scenarios"
    folder.mkdir()
    feature = tmp_path / "other.feature"
    feature.write_text("Feature: Task review\n", encoding="utf-8")
    layout = tmp_path / "third.layout.yaml"
    layout.touch()

    assert main(["audit-duplicates", str(folder), str(feature), str(layout), str(folder)]) == 0
    output = capsys.readouterr()
    assert output.err == ""

    for path in (folder, feature, layout):
        assert output.out.count(json.dumps(path.resolve().as_posix())) == 1

    assert "Review these scopes together" in output.out
    assert "Preserve their original names" in output.out
    assert "Preserve # repeatable: false" in output.out
    assert "# repeat-message:" in output.out and "# repeat-confirm:" in output.out
    assert "without changing policy" in output.out
    assert feature.read_text(encoding="utf-8") == "Feature: Task review\n"


def test_audit_prompt_rejects_invalid_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject invalid audit inputs before building the prompt."""
    assert main(["audit-duplicates", str(tmp_path), str(tmp_path / "missing.feature")]) == 2
    output = capsys.readouterr()
    assert "missing.feature" in output.err
    assert output.out == ""
