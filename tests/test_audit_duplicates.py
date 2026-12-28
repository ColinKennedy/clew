from __future__ import annotations

import json
from pathlib import Path

import pytest

from clew.cli import main


def test_audit_prompt_accepts_multiple_paths(  # colint: ignore[API-002] - pytest passes the fixture
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Include every supplied path in the duplicate audit."""
    folder = tmp_path / "main scenarios"
    folder.mkdir()
    feature = tmp_path / "other.feature"
    feature.write_text("Feature: Task review\n", encoding="utf-8")
    layout = tmp_path / "third.layout.yaml"
    layout.touch()

    assert 0 == main(["audit-duplicates", str(folder), str(feature), str(layout), str(folder)])
    output = capsys.readouterr()
    assert "" == output.err

    for path in (folder, feature, layout):
        assert 1 == output.out.count(json.dumps(path.resolve().as_posix()))

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "Review these scopes together" in output.out
    assert "Preserve their original names" in output.out
    assert "Preserve # repeatable: false" in output.out
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "# repeat-message:" in output.out and "# repeat-confirm:" in output.out
    assert "without changing policy" in output.out
    assert "Feature: Task review\n" == feature.read_text(encoding="utf-8")


def test_audit_prompt_rejects_invalid_paths(  # colint: ignore[API-002] - pytest passes the fixture
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject invalid audit inputs before building the prompt."""
    assert 2 == main(["audit-duplicates", str(tmp_path), str(tmp_path / "missing.feature")])
    output = capsys.readouterr()
    assert "missing.feature" in output.err
    assert "" == output.out
