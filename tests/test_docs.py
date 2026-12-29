"""Run the files readers copy from the downstream tutorial."""

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from gherkin.errors import CompositeParserException
from gherkin.parser import Parser

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SUFFIXES = {"python": ".py", "yaml": ".yaml", "gherkin": ".feature"}


@dataclass(frozen=True)
class _Example:
    page: str
    fence: int
    source: str

    def location(self, line: int) -> str:
        return f"{self.page}:{self.fence + line}"

    def replace_location(self, match: re.Match[str]) -> str:
        return self.location(int(match[1]))


def _examples() -> dict[str, _Example]:
    files: dict[str, _Example] = {}

    for page in sorted(DOCS.rglob("*.md")):
        if "design" in page.relative_to(DOCS).parts:
            continue  # design notes: prose only, no runnable examples

        lines = iter(enumerate(page.read_text(encoding="utf-8").splitlines(keepends=True), 1))
        count = 0

        for number, line in lines:
            if not line.strip().startswith(("```", "~~~")):
                continue

            relative = page.relative_to(ROOT).as_posix()
            origin = f"{relative}:{number}"
            language, _, name = line.strip()[3:].partition(" ")
            assert line.startswith("```") and language in SUFFIXES, origin
            assert name.endswith(SUFFIXES[language]) and name not in files, origin
            assert not Path(name).anchor and ".." not in Path(name).parts, origin
            body = []

            for _, code in lines:
                if code.strip() == "```":
                    break

                body.append(code)
            else:
                pytest.fail(f"Unclosed example at {origin}")

            assert body, origin
            files[name] = _Example(relative, number, "".join(body))
            count += 1

        assert count, f"No executable examples in {page}"

    assert files

    return files


# Stays here because it needs _Example and _examples at import.
FILES = _examples()  # colint: ignore[STY-004]


@pytest.mark.parametrize("name", [name for name in FILES if not name.endswith(".py")])
def test_tutorial_data(name: str) -> None:
    """Validate tutorial data extracted from the documentation."""
    example = FILES[name]

    try:
        if name.endswith(".feature"):
            feature = Parser().parse(example.source).get("feature")
            assert feature and feature["children"], example.location(1)
        else:
            assert isinstance(yaml.safe_load(example.source), dict), example.location(1)
    except yaml.MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        where = example.location(mark.line + 1) if mark else example.location(1)
        pytest.fail(f"{where}: {error}", pytrace=False)
    except CompositeParserException as error:
        message, count = re.subn(
            r"\((\d+):(\d+)\)",
            lambda m: f"{example.location(int(m[1]))}:{m[2]}",
            str(error),
        )

        if not count:
            message = f"{example.location(1)}: {message}"

        pytest.fail(message, pytrace=False)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Write every extracted docs file into an empty project folder."""
    for name, example in FILES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(example.source, encoding="utf-8")

    return tmp_path


def _markdown_locations(output: str, project: Path) -> str:
    """Map Python traceback frames and file:line[:column] diagnostics to the fences."""
    for name, example in FILES.items():
        paths = {name, str(Path(name)), str(project / name), (project / name).as_posix()}
        filenames = "|".join(re.escape(path) for path in paths)
        pattern = rf'(?<![\w./\\-])(?:File ")?(?:{filenames})(?::|", line )(\d+)'
        output = re.sub(pattern, example.replace_location, output)

    return output


def test_failure_locations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point documentation failures back to the offending source location."""
    monkeypatch.setitem(FILES, "sample.py", _Example("docs/guide.md", 40, ""))
    output = (
        f'  File "{tmp_path / "sample.py"}", line 3, in run\n'
        "sample.py:4:8: F821 Undefined name\n"
        "sample.py:6: error: Invalid type\n"
        "other/sample.py:9: unrelated"
    )
    assert (
        "  docs/guide.md:43, in run\n"
        "docs/guide.md:44:8: F821 Undefined name\n"
        "docs/guide.md:46: error: Invalid type\n"
        "other/sample.py:9: unrelated"
    ) == _markdown_locations(output, tmp_path)


def _run(project: Path, *args: str) -> None:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", MPLBACKEND="Agg")
    result = subprocess.run(
        [sys.executable, *args], cwd=project, env=env, capture_output=True, text=True, timeout=90
    )

    if result.returncode:
        output = _markdown_locations(result.stdout + "\n" + result.stderr, project)
        pytest.fail(f"{args}\n{output}", pytrace=False)


@pytest.mark.parametrize("tool", ["ruff", "mypy"])
def test_tutorial_quality(project: Path, tool: str) -> None:
    """Check extracted tutorial scripts for lint and type errors."""
    config = str(ROOT / "pyproject.toml")

    if tool == "ruff":
        _run(project, "-m", tool, "check", "--output-format=concise", "--config", config, ".")
    else:
        cache = ROOT / ".mypy_cache" / "tutorial"
        _run(project, "-m", tool, "--config-file", config, "--cache-dir", str(cache), ".")


@pytest.mark.parametrize("script", [name for name in FILES if name.endswith(".py")])
def test_tutorial_script(project: Path, script: str) -> None:
    """Run each documented example as a complete program."""
    if script in {
        "route.py", "chat.py", "review.py", "views.py", "reopen.py",
        "prefer_layout.py", "evaluate_files.py",
        "test_agents.py",
    }:
        _run(project, "build_index.py")

    if script.startswith("test_"):
        _run(project, "-m", "pytest", "-q", script)

        if script == "test_replay.py":
            _run(project, "-m", "unittest", "test_replay")
    else:
        _run(project, script)
