"""Offline tests for refinement, replay artifacts, and the version gate."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from checks import records
from clew.authoring import AuthoringTools
from clew.cli import main
from clew.loader import LoadResult, check_scenario_text
from clew.refinement import Refinement

FEATURE = """# __version__: 1.0.0
Feature: Shot browser
  Scenario: Open a shot
    # step: open
    When the user opens the shot
"""
LAYOUT = '__version__: "1.0.0"\nsteps:\n  open:\n    action: shot_list\n'


def make_study(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Write a scenario, a fake evaluator and a run config for refinement."""
    source = tmp_path / "scenarios"
    source.mkdir()
    (source / "shot.feature").write_bytes(FEATURE.replace("\n", "\r\n").encode())
    (source / "shot.layout.yaml").write_text(LAYOUT, encoding="utf-8")
    evaluate = tmp_path / "evaluate.py"
    evaluate.write_text(
        """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request['scenario_directory'])
improved = '# example:' in (root / 'shot.feature').read_text(encoding='utf-8')
print(json.dumps([{
    'case': 'open shot', 'expected': ['shot/open'], 'actual': ['shot/open'],
    'grade': {'route_score': 1, 'passed': improved, 'end_state_ok': improved},
}]))
""",
        encoding="utf-8",
    )
    output = tmp_path / "runs"
    config = tmp_path / "run.json"
    config.write_text(
        json.dumps(
            {
                "scenarios": "scenarios",
                "output": "runs",
                "evaluator": [sys.executable, str(evaluate)],
            }
        ),
        encoding="utf-8",
    )

    return source, output, config


def test_schema_declaration_and_pair_lint(tmp_path: Path) -> None:
    """Validate schema declarations across both scenario files."""
    assert check_scenario_text(FEATURE, LAYOUT, require_version=True).scenario is not None

    for feature, layout in [
        (FEATURE.split("\n", 1)[1], LAYOUT),
        (FEATURE, LAYOUT.replace("1.0.0", "2.0.0")),
        ("# __version__: 1.0.0\n" + FEATURE, LAYOUT),
        (FEATURE, '__version__: "1.0.0"\n' + LAYOUT),
    ]:
        result = check_scenario_text(feature, layout, require_version=True)
        assert result.scenario is None
        assert any("__version__" in problem.message for problem in result.diagnostics)

    source, _, _ = make_study(tmp_path)
    (source / "unrelated.feature").write_text("invalid", encoding="utf-8")
    assert 0 == main(["lint", str(source / "shot.layout.yaml"), str(source / "shot.feature")])
    assert 1 == main(["lint", str(source / "shot.layout.yaml"), str(source)])
    assert 1 == main(["lint", str(source)])
    (source / "shot.feature").write_text(FEATURE.split("\n", 1)[1], encoding="utf-8")
    (source / "shot.layout.yaml").write_text(LAYOUT.split("\n", 1)[1], encoding="utf-8")
    assert 1 == main(["lint", str(source / "shot.feature")])
    assert 0 == main(["lint", str(source / "shot.feature"), "--allow-legacy"])


def _lint_tutor_example(
    config: Path, capsys: pytest.CaptureFixture[str]
) -> LoadResult:
    """Strictly lint the example scenario that the tutor prints."""
    assert 0 == main(["refine", "tutor", str(config)])
    # wanna-split: ignore[WS201]  # already one named step
    text = json.loads(capsys.readouterr().out)["instructions"]
    feature = text.split("```gherkin render.feature\n", 1)[1].split("```", 1)[0]
    layout = text.split("```yaml render.layout.yaml\n", 1)[1].split("```", 1)[0]
    result = check_scenario_text(feature, layout, name="render", require_version=True, strict=True)

    return result


def test_cli_tutor_protected_action_passes_strict_lint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Produce a protected action that passes strict lint from the CLI tutor."""
    _, _, config = make_study(tmp_path)
    result = _lint_tutor_example(config, capsys)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert not result.diagnostics
    assert result.scenario is not None
    assert result.scenario.steps[0].repeatable is False


def _start_and_check_tutor(
    config: Path, capsys: pytest.CaptureFixture[str]
) -> list[str]:
    """Start a study, check its instructions and return the resume step lines."""
    assert 0 == main(["refine", "start", str(config)])
    start = json.loads(capsys.readouterr().out)
    instructions: str = start["clewkit-tutor"]["instructions"]
    # wanna-split: ignore[WS204]  # already one named step
    assert "Author routes for user-preferred surfaces" in instructions
    assert "# repeatable: false" in instructions
    assert "# repeat-message:" in instructions and "# repeat-confirm:" in instructions
    # wanna-split: ignore[WS204]  # already one named step
    assert "# repeat-confirm-tip:" in instructions
    assert "clew lint --strict" in instructions
    assert "third-party service" in instructions
    # wanna-split: ignore[WS204]  # already one named step
    assert "asynchronous render job" in instructions
    assert "subprocess" in instructions and "read-only" in instructions
    assert "# __version__: 1.1.0" in instructions
    wait_lifecycle = instructions.split("## How a `perform: wait` step resumes", 1)[1]
    steps = wait_lifecycle.strip().split("\n\n", 1)[0].splitlines()

    return steps


def test_cli_evaluates_and_applies_explicitly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Separate refinement evaluation from explicitly applying the edits."""
    source, output, config = make_study(tmp_path)
    original = (source / "shot.feature").read_bytes()
    steps = _start_and_check_tutor(config, capsys)
    assert [line.partition(". ")[0] for line in steps] == list("123456")
    assert "The host notifies ClewKit that the state changed." in steps[3]
    assert (output / "baseline/scenarios/shot.feature").read_bytes() == original

    edits = tmp_path / "edits.json"
    edits.write_text(json.dumps({"shot": ["invalid", LAYOUT]}), encoding="utf-8")
    assert 1 == main(["refine", "iterate", str(config), str(edits)])
    assert json.loads(capsys.readouterr().out)["diagnostics"]
    assert {"baseline"} == {path.name for path in output.iterdir()}

    edited = FEATURE.replace("    When", "    # example: pull up the shot\n    When")
    edits.write_text(json.dumps({"shot": [edited, LAYOUT]}), encoding="utf-8")
    assert 0 == main(["refine", "iterate", str(config), str(edits)])
    report = json.loads(capsys.readouterr().out)
    run_id = report["run_id"]
    assert 1 == report["improved_outcomes"]
    assert report["recommended"] is True
    assert (source / "shot.feature").read_bytes() == original
    assert (
        0 == main(
            [
                "refine",
                "compare",
                str(config),
                "baseline",
                run_id,
                "--before-tag",
                "1 Before",
                "--after-tag",
                "2 After",
            ]
        )
    )
    comparison = json.loads(capsys.readouterr().out)
    rows = json.loads(Path(comparison["results"]).read_text(encoding="utf-8"))
    assert ["1 Before", "2 After"] == [row["label"]["tag"] for row in rows]
    assert all(
        tag in Path(comparison["html"]).read_text(encoding="utf-8")
        for tag in ("1 Before", "2 After")
    )
    assert (
        "label" not in json.loads((output / "baseline/results.json").read_text(encoding="utf-8"))[0]
    )
    assert 0 == main(["refine", "apply", str(config), run_id])
    assert (source / "shot.feature").read_bytes() == edited.encode()
    assert [] == Refinement.from_config(config).apply(run_id)["applied"]


def test_apply_reports_conflicts_before_writing(tmp_path: Path) -> None:
    """Report all application conflicts before writing any changes."""
    source, _, config = make_study(tmp_path)
    runner = Refinement.from_config(config)
    runner.start()
    report = runner.iterate("baseline", {"shot": (FEATURE, LAYOUT)})
    original = "uncommitted edit"
    (source / "shot.feature").write_text(original, encoding="utf-8")

    with pytest.raises(ValueError, match="changed since baseline"):
        runner.apply(str(report["run_id"]))

    assert (source / "shot.feature").read_text(encoding="utf-8") == original


def test_listed_roots_apply_to_the_matching_original_directories(tmp_path: Path) -> None:
    """Apply each proposed change to its matching original source directory."""
    source, output, config = make_study(tmp_path)
    other = tmp_path / "viewer"
    other.mkdir()

    for path in source.iterdir():
        (other / path.name).write_bytes(path.read_bytes())

    evaluator = tmp_path / "evaluate.py"
    evaluator.write_text(
        evaluator.read_text(encoding="utf-8").replace(
            "request['scenario_directory']", "request['scenario_directories']['root-1']"
        ),
        encoding="utf-8",
    )
    settings = json.loads(config.read_text(encoding="utf-8"))
    settings["scenarios"] = ["scenarios", "viewer"]
    config.write_text(json.dumps(settings), encoding="utf-8")
    runner = Refinement.from_config(config)
    runner.start()
    edited = FEATURE.replace("    When", "    # example: pull up the shot\n    When")
    report = runner.iterate("baseline", {"root-1/shot": (edited, LAYOUT), "root-2/shot": None})
    run_id = str(report["run_id"])
    assert (other / "shot.feature").exists()
    assert (output / run_id / "scenarios/root-1/shot.feature").read_bytes() == edited.encode()
    settings["scenarios"].reverse()
    config.write_text(json.dumps(settings), encoding="utf-8")

    with pytest.raises(ValueError, match="directories or their order changed"):
        Refinement.from_config(config).apply(run_id)

    assert ["root-1/shot", "root-2/shot"] == runner.apply(run_id)["applied"]
    assert (source / "shot.feature").read_bytes() == edited.encode()
    assert not (other / "shot.feature").exists()


def _run_repairing_loop(tmp_path: Path) -> dict[str, object]:
    """Refine with an agent whose first edit is invalid and second one is good."""
    # wanna-split: ignore[WS201]  # already one named step
    _, _, config = make_study(tmp_path)
    settings = json.loads(config.read_text(encoding="utf-8"))
    agent = tmp_path / "agent.py"
    agent.write_text(
        r"""
import json
import sys

request = json.load(sys.stdin)
assert 'preferred surfaces' in request['system_prompt']
assert '# repeatable: false' in request['system_prompt']
feature, layout = request['scenarios']['shot']
if not request['diagnostics']:
    feature = 'invalid'
else:
    feature = feature.replace('Feature:', '@hide:agent\nFeature:', 1)
    feature = feature.replace('    When', '    # example: open this shot\n    When', 1)
print(json.dumps({'edits': {'shot': [feature, layout]}}))
""",
        encoding="utf-8",
    )
    settings["agent"] = [sys.executable, str(agent)]
    config.write_text(json.dumps(settings), encoding="utf-8")
    results = Refinement.from_config(config).run_loop(2)

    return results


def test_loop_repairs_invalid_edits_and_reports_visibility(tmp_path: Path) -> None:
    """Repair invalid edits and report which scenarios are discoverable."""
    results = _run_repairing_loop(tmp_path)
    rejected, accepted = records(results["iterations"])
    assert rejected["diagnostics"]
    assert accepted["recommended"]
    visibility = accepted["visibility"]["shot"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [0] == visibility["before"]["agent"]
    assert "agent" not in visibility["after"]
    assert [0] == visibility["after"]["test"]


def _study_losing_hidden_cases(tmp_path: Path) -> Path:
    """Make a study whose evaluator drops cases hidden from agents."""
    # wanna-split: ignore[WS213]  # already one named step
    source, _, config = make_study(tmp_path)
    evaluator = source.parent / "evaluate.py"
    evaluator.write_text(
        evaluator.read_text(encoding="utf-8").replace(
            "improved = ",
            "if '@hide:agent' in (root / 'shot.feature').read_text():\n"
            "    print('[]')\n    raise SystemExit\nimproved = ",
        ),
        encoding="utf-8",
    )

    return config


def _iterate_hiding_from_agents(config: Path) -> dict[str, object]:
    """Evaluate a candidate that hides the scenario from agents."""
    runner = Refinement.from_config(config)
    runner.start()
    candidate = FEATURE.replace("Feature:", "@hide:agent\nFeature:")
    result = runner.iterate("baseline", {"shot": (candidate, LAYOUT)})

    return result


def test_disappearing_case_is_coverage_loss(tmp_path: Path) -> None:
    """Count disappearing evaluation cases as lost coverage."""
    config = _study_losing_hidden_cases(tmp_path)
    result = _iterate_hiding_from_agents(config)
    assert {"missing": ["open shot"], "added": []} == result["coverage"]
    assert result["recommended"] is False


def test_native_tags_preserve_prompt_conditions_in_multi_run_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Retain prompt conditions when exporting several tagged runs."""
    source, output, config = make_study(tmp_path)
    evaluator = source.parent / "evaluate.py"
    evaluator.write_text(
        evaluator.read_text(encoding="utf-8")
        .replace(
            "    'case': 'open shot'",
            "    'label': {'tag': request['tag'], 'prompt': prompt},\n    'case': 'open shot'",
        )
        .replace("}]))", "} for prompt in ('default', 'direct')]))"),
        encoding="utf-8",
    )
    assert 0 == main(["refine", "start", str(config), "--tag", "01 Baseline"])
    capsys.readouterr()
    runner = Refinement.from_config(config)
    first = runner.iterate("baseline", {"shot": (FEATURE, LAYOUT)}, tag="02 First")
    first_id = str(first["run_id"])
    second = runner.iterate(first_id, {"shot": (FEATURE, LAYOUT)}, tag="03 Second")
    second_id = str(second["run_id"])
    assert {"added": [], "missing": []} == second["coverage"]
    assert 2 == len(records(second["cases"]))
    (output / second_id / "matrix-plan.json").write_text(
        json.dumps({"conditions": [{"prompt": "Use the direct route."}]}),
        encoding="utf-8",
    )
    assert 0 == main(["refine", "compare", str(config), "baseline", first_id, second_id])
    exported = json.loads(capsys.readouterr().out)
    assert {
        "01 Baseline": "baseline",
        "02 First": first_id,
        "03 Second": second_id,
    } == exported["runs"]
    rows = json.loads(Path(exported["results"]).read_text(encoding="utf-8"))
    assert {(row["label"]["tag"], row["label"]["prompt"]) for row in rows} == {
        (tag, prompt) for tag in exported["runs"] for prompt in ("default", "direct")
    }
    assert "Use the direct route." in Path(exported["html"]).read_text(encoding="utf-8")
    receipt = json.loads((output / second_id / "inputs.json").read_text(encoding="utf-8"))
    assert "03 Second" == receipt["tag"]


def test_mcp_refinement_is_opt_in(tmp_path: Path) -> None:
    """Expose refinement tools only when the host opts in."""
    pytest.importorskip("mcp")

    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.types import CallToolResult

    from clew.mcp_server import build_server

    _, _, config = make_study(tmp_path)
    default = build_server(AuthoringTools())
    enabled = build_server(AuthoringTools(), refinement=Refinement.from_config(config))

    async def run() -> None:
        assert "start_refinement" not in {tool.name for tool in await default.list_tools()}
        assert {
            "clewkit_tutor",
            "start_refinement",
            "refine_scenarios",
            "run_refinement",
            "compare_refinement",
        } <= {tool.name for tool in await enabled.list_tools()}
        start = await enabled.call_tool("start_refinement", {})
        assert "clewkit-tutor" in str(start)
        assert "# repeatable: false" in str(start)
        tutor = await enabled.call_tool("clewkit_tutor", {})
        assert "# repeatable: false" in str(tutor)
        invalid = await enabled.call_tool(
            "refine_scenarios",
            {"parent": "baseline", "edits": {"shot": ["invalid", LAYOUT]}},
        )
        assert "diagnostics" in str(invalid)
        evaluated = await enabled.call_tool(
            "refine_scenarios",
            {"parent": "baseline", "edits": {"shot": [FEATURE, LAYOUT]}},
        )
        assert isinstance(evaluated, CallToolResult) and evaluated.structured_content
        comparison = await enabled.call_tool(
            "compare_refinement",
            {
                "before": "baseline",
                "after": evaluated.structured_content["run_id"],
                "before_tag": "old",
                "after_tag": "new",
            },
        )
        assert isinstance(comparison, CallToolResult) and comparison.structured_content
        assert Path(comparison.structured_content["html"]).is_file()

    asyncio.run(run())
