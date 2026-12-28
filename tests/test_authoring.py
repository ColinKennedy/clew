"""Authoring tools: one behaviour, reached from Python, plain definitions, or the MCP server."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from checks import records
from clew import ObservedState, Recorder
from clew.authoring import AuthoringTools, ToolFailure, folder_sink
from clew.lint import Catalog
from clew.loader import load_scenario

START = {"visible": ["project_picker", "chat"], "facts": ["logged_in()"]}
AFTER_1 = {
    "visible": ["project_picker", "chat", "shot_list"],
    "facts": ["logged_in()", "selected(project=ORBIT)"],
}
AFTER_2 = {
    "visible": ["project_picker", "chat", "shot_list", "shot_detail"],
    "facts": ["logged_in()", "selected(project=ORBIT)", "selected(shot=sh0040)"],
}


def _tools(tmp_path: Path) -> AuthoringTools:
    return AuthoringTools(sink=folder_sink(tmp_path / "mine"))


def _record_two(tools: AuthoringTools) -> None:
    tools.start_recording(START)
    tools.record_action("project_picker/item[ORBIT]", state=AFTER_1)
    tools.record_action("shot_list/row[sh0040]", state=AFTER_2)


def test_record_draft_edit_preview_save(tmp_path: Path) -> None:
    """Carry recorded edits through preview into the saved scenario."""
    tools = _tools(tmp_path)
    _record_two(tools)
    assert 2 == len(records(tools.list_records()["records"]))
    drafted = tools.draft_scenario("Open a shot")
    draft_id = str(drafted["draft_id"])
    edited = tools.edit_step(draft_id, "shot-list-row-sh0040", {"action": "the user opens a shot"})
    assert "opens a shot" in str(edited["preview"])
    assert not (tmp_path / "mine").exists()  # nothing written before save
    saved = tools.save_scenario(draft_id)
    assert saved["saved"] is True
    assert "Open a shot" == load_scenario(Path(str(saved["location"]))).name


def _record_from_both_sources(tools: AuthoringTools) -> list[dict[str, Any]]:  # type: ignore[explicit-any]
    """Report one action from the host and from the chatbot, then list the records."""
    tools.start_recording(START)
    tools.record_action("project_picker/item[ORBIT]", state=AFTER_1, source="host")
    tools.record_action("project_picker/item[ORBIT]", state=AFTER_1, source="chatbot")
    rows = records(tools.list_records()["records"])

    return rows


def test_host_and_chatbot_reports_share_one_recorder(tmp_path: Path) -> None:
    """Keep host and chatbot action reports in one recording."""
    recorder = Recorder()
    tools = AuthoringTools(recorder, sink=folder_sink(tmp_path))
    rows = _record_from_both_sources(tools)
    assert ["host", "chatbot"] == [r["source"] for r in rows]
    assert 1 == len(recorder.draft().steps)


def test_failures_say_what_to_do(tmp_path: Path) -> None:
    """Give authors a recovery action when a tool fails."""
    tools = AuthoringTools()

    with pytest.raises(ToolFailure, match="draft_scenario"):
        tools.preview_scenario("nope")

    with pytest.raises(ToolFailure, match=r"starting point|before"):
        tools.record_action("a/x", state=AFTER_1)

    _record_two(tools)
    draft_id = str(tools.draft_scenario()["draft_id"])

    with pytest.raises(ToolFailure, match="did not provide a place"):
        tools.save_scenario(draft_id)

    with pytest.raises(ToolFailure, match="can't change"):
        tools.edit_step(draft_id, "x", {"nonsense": 1})

    with pytest.raises(ToolFailure, match="unknown state keys"):
        tools.start_recording({"bogus": 1})


def test_a_problem_draft_is_not_saved(tmp_path: Path) -> None:
    """Prevent invalid drafts from reaching the save destination."""
    tools = _tools(tmp_path)
    _record_two(tools)
    draft_id = str(tools.draft_scenario()["draft_id"])
    tools.edit_step(draft_id, "shot-list-row-sh0040", {"id": "bad id"})

    with pytest.raises(ToolFailure, match="not saved"):
        tools.save_scenario(draft_id)


def test_definitions_cover_every_tool_and_dispatch(tmp_path: Path) -> None:
    """Keep published authoring tools aligned with their handlers."""
    tools = _tools(tmp_path)
    names = [d.name for d in tools.definitions()]
    assert [
        "start_recording", "record_action", "describe_ui", "list_records", "draft_scenario",
        "edit_step",
        "drop_step", "generalize", "rename_draft", "preview_scenario", "save_scenario",
    ] == names  # fmt: skip

    for definition in tools.definitions():
        # wanna-split: ignore[WS204]  # these assertions are the test
        assert "object" == definition.schema["type"]
        assert definition.description

        if definition.name in {"draft_scenario", "preview_scenario", "save_scenario"}:
            assert "# repeatable: false" in definition.description

    tools.call("start_recording", {"state": START})
    tools.call("record_action", {"target": "project_picker/item[ORBIT]", "state": AFTER_1})

    with pytest.raises(ToolFailure, match="no tool"):
        tools.call("nope")


def test_folder_sink_never_replaces(tmp_path: Path) -> None:
    """Protect existing scenario files from accidental replacement."""
    sink = folder_sink(tmp_path)
    sink("Same", "Feature: x\n", "version: 1\n")

    with pytest.raises(ToolFailure, match="already exists"):
        sink("Same", "Feature: x\n", "version: 1\n")


def test_mcp_server_serves_the_same_tools(tmp_path: Path) -> None:
    """Expose the same authoring operations to MCP clients."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server

    tools = _tools(tmp_path)
    server = build_server(tools)

    async def run() -> tuple[set[str], object]:
        assert "# repeatable: false" in str(server.instructions)
        descriptions = {tool.name: tool.description for tool in await server.list_tools()}

        for definition in tools.definitions():
            if definition.name in {"draft_scenario", "preview_scenario", "save_scenario"}:
                assert descriptions[definition.name] == definition.description

        listed = set(descriptions)
        await server.call_tool("start_recording", {"state": START})
        result = await server.call_tool(
            "record_action", {"target": "project_picker/item[ORBIT]", "state": AFTER_1}
        )

        return listed, result

    listed, result = asyncio.run(run())
    assert listed == {d.name for d in tools.definitions()}
    assert "project_picker" in str(result)
    assert 1 == len(tools.recorder.records())


def test_describe_ui_asks_the_host(tmp_path: Path) -> None:
    """Get the current UI description from the host."""
    seen = ObservedState(visible=frozenset({"chat", "shot_list"}))
    tools = AuthoringTools(observe=lambda: seen)
    assert ["chat", "shot_list"] == tools.describe_ui()["visible"]

    with pytest.raises(ToolFailure, match="did not provide a way"):
        AuthoringTools().describe_ui()


def test_a_catalog_rejects_widgets_the_app_does_not_have(tmp_path: Path) -> None:
    """Reject targets absent from the host widget catalog."""
    catalog = Catalog.from_data({"widgets": {"project_picker": {"elements": ["item"]}, "chat": {}}})
    tools = AuthoringTools(sink=folder_sink(tmp_path), catalog=catalog)
    _record_two(tools)  # shot_list is not in this catalog
    draft_id = str(tools.draft_scenario("Open a shot")["draft_id"])
    preview = tools.preview_scenario(draft_id)["preview"]
    assert not preview["ok"]  # type: ignore[index]
    assert any("unknown widget 'shot_list'" in p for p in preview["problems"])  # type: ignore[index]

    with pytest.raises(ToolFailure, match="not saved"):
        tools.save_scenario(draft_id)
