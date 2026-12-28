"""Publish wire schemas without changing the SDK's result serialization."""

from __future__ import annotations

from typing import get_args

from mcp.server import MethodHandler, MethodMiddleware, ServerRequestContext
from mcp_types import ListToolsResult, PaginatedRequestParams, Tool

from clew import _plan_response as wire
from clew._action_specs import action_specs

_TEXT = {"type": "string"}
_ID = {"type": ["string", "null"]}
_OBJECT = {"type": "object"}
_STEP = {
    "type": "object",
    "properties": {
        "number": {"type": "integer"},
        "ref": _TEXT,
        "progress": _TEXT,
        "id": _TEXT,
        "key": {"type": "integer"},
        "kind": _TEXT,
        "text": _TEXT,
        "action": _ID,
        "look": _ID,
        "slots": {"type": "array", "items": _TEXT},
    },
}
_STEPS = {"type": "array", "items": _STEP}


def _output(name: str, version: int) -> dict[str, object]:
    if version == 1:
        return {
            "type": "object",
            "properties": {
                "steps": _STEPS,
                "question_id": _ID,
                "bindings": _OBJECT,
                "unbound": _OBJECT,
                "issues": {"type": "array"},
            },
        }

    fields: dict[str, object] = {
        "id": _TEXT,
        "phase": _TEXT,
        "status": _ID,
        "revision": {"type": ["integer", "null"]},
        "coverage": _ID,
        "current_step": {"type": ["integer", "null"]},
        "question": {
            "type": ["object", "null"],
            "properties": {
                "id": _ID,
                "kind": _ID,
                "text": _ID,
                "step": {"type": ["integer", "null"]},
            },
        },
    }

    if name == "plan_status":
        fields.update(step_count={"type": "integer"}, step={"anyOf": [_STEP, {"type": "null"}]})
    else:
        fields.update(
            steps=_STEPS,
            bindings=_OBJECT,
            inputs={"type": "object", "properties": {"unbound": _OBJECT}},
        )

    return {
        "type": "object",
        "required": ["outcome", "plan", "issues", "events", "result"],
        "properties": {
            "outcome": {"enum": list(get_args(wire.Outcome))},
            "plan": {
                "type": ["object", "null"],
                "properties": fields,
                "required": [
                    "id",
                    "phase",
                    "status",
                    "revision",
                    "coverage",
                    "question",
                    "step_count" if name == "plan_status" else "steps",
                ],
            },
            "issues": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["code", "next", "guidance", "details"],
                    "properties": {
                        "code": _TEXT,
                        "next": _TEXT,
                        "guidance": _TEXT,
                        "details": _OBJECT,
                    },
                },
            },
            "events": {"type": "array", "items": _OBJECT},
            "result": {
                "type": "object",
                "properties": {
                    "denied_plan": {"type": ["integer", "null"]},
                    "reapproved_plan": {"type": ["integer", "null"]},
                    "restored": {},
                },
            },
        },
    }


def _commands(tool: Tool) -> Tool:
    """Optional actions depend on the selected card, checked again at dispatch."""
    schema = tool.input_schema.copy()
    properties = schema["properties"].copy()
    actions = []
    branches = []

    for name, required, props in action_specs(None):
        if name == "propose_plan":
            continue

        actions.append(name)
        args = {
            "type": "object",
            "properties": {
                key: value if key in required else {"anyOf": [value, {"type": "null"}]}
                for key, value in props.items()
            },
            "required": required,
            "additionalProperties": False,
        }
        then: dict[str, object] = {
            "properties": {"arguments": args if required else {"anyOf": [args, {"type": "null"}]}}
        }

        if required:
            then["required"] = ["arguments"]

        branches.append({"if": {"properties": {"action": {"const": name}}}, "then": then})

    properties["action"] = {**properties["action"], "enum": actions}
    schema.update(properties=properties, allOf=branches)

    return tool.model_copy(update={"input_schema": schema})


class Discovery(MethodMiddleware):
    """A book and a planning session can share one server."""

    def __init__(self, version: int | None = None) -> None:
        self.version = version

    def _describe(self, tool: Tool) -> Tool:
        if self.version is None:
            return _commands(tool) if tool.name == "plan_command" else tool

        if tool.name in wire.COMMANDS:
            return tool.model_copy(update={"output_schema": _output(tool.name, self.version)})

        return tool

    async def on_list_tools(  # type: ignore[explicit-any]  # noqa: DC04
        self,
        ctx: ServerRequestContext,
        params: PaginatedRequestParams,
        call_next: MethodHandler[PaginatedRequestParams, ListToolsResult],
    ) -> ListToolsResult:
        result = await call_next(ctx, params)

        return result.model_copy(update={"tools": [self._describe(t) for t in result.tools]})
