"""Configure a study from an already connected MCP harness."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from clew.authoring import AuthoringTools

FEATURE = """# __version__: 1.0.0
Feature: Open a shot
  Scenario: Open the selected shot
    # step: open
    When the user opens the shot
"""
LAYOUT = '__version__: "1.0.0"\nsteps:\n  open:\n    action: shot_list\n'


def test_inline_studies_are_discoverable_and_can_compare_tagged_runs(tmp_path: Path) -> None:
    """Discover inline studies and compare results across tagged runs."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.types import CallToolResult

    from clew.mcp_server import build_server

    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    (scenarios / "shot.feature").write_text(FEATURE, encoding="utf-8")
    (scenarios / "shot.layout.yaml").write_text(LAYOUT, encoding="utf-8")
    evaluator = tmp_path / "evaluate.py"
    evaluator.write_text(
        """
import json
import sys

request = json.load(sys.stdin)
print(json.dumps([
    {'case': 'open shot', 'expected': ['shot/open'], 'actual': ['shot/open'],
     'label': {'prompt': prompt, 'tag': request['tag']}}
    for prompt in ('original', 'literal')
]))
""",
        encoding="utf-8",
    )
    server = build_server(AuthoringTools(), allow_inline_refinement=True)
    embedded = build_server(AuthoringTools())
    config = {"scenarios": "scenarios", "evaluator": [sys.executable, str(evaluator)]}

    async def run() -> None:
        assert "configure_refinement" in {tool.name for tool in await server.list_tools()}
        assert "configure_refinement" not in {tool.name for tool in await embedded.list_tools()}
        first = await server.call_tool(
            "configure_refinement",
            {
                "directory": str(tmp_path),
                "config": {**config, "output": "first"},
            },
        )
        assert isinstance(first, CallToolResult) and first.structured_content
        assert "# repeatable: false" in first.structured_content["clewkit-tutor"]["instructions"]
        first_id = first.structured_content["refinement_id"]
        assert not (tmp_path / "first").exists()
        started = await server.call_tool("start_refinement", {"tag": "01 Baseline"})
        assert isinstance(started, CallToolResult) and started.structured_content
        assert "01 Baseline" == started.structured_content["tag"]
        second = await server.call_tool(
            "configure_refinement",
            {
                "directory": str(tmp_path),
                "config": {**config, "output": "second"},
            },
        )
        assert (
            isinstance(second, CallToolResult)
            and second.structured_content
            and second.structured_content["refinement_id"] != first_id
        )

        runs = [{"id": "baseline"}]

        for tag in ("02 First edit", "03 Second edit"):
            candidate = await server.call_tool(
                "refine_scenarios",
                {
                    "refinement_id": first_id,
                    "parent": "baseline",
                    "tag": tag,
                    "edits": {
                        "shot": [FEATURE.replace("    When", f"    # {tag}\n    When"), LAYOUT]
                    },
                },
            )
            assert isinstance(candidate, CallToolResult) and candidate.structured_content
            assert {"missing": [], "added": []} == candidate.structured_content["coverage"]
            runs.append({"id": candidate.structured_content["run_id"]})

        comparison = await server.call_tool(
            "compare_refinement",
            {
                "refinement_id": first_id,
                "runs": runs,
            },
        )
        assert isinstance(comparison, CallToolResult) and comparison.structured_content
        output = Path(comparison.structured_content["results"])
        assert output.is_relative_to(tmp_path / "first")
        assert not (tmp_path / "second").exists()
        rows = json.loads(output.read_text(encoding="utf-8"))
        assert {(row["label"]["tag"], row["label"]["prompt"]) for row in rows} == {
            (tag, prompt)
            for tag in ("01 Baseline", "02 First edit", "03 Second edit")
            for prompt in ("original", "literal")
        }

    asyncio.run(run())
