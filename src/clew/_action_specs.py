"""Shared argument specifications for local dispatch and durable MCP discovery."""

from collections.abc import Mapping
from typing import get_args

from clew.config import DEFAULT_CATEGORIES, EXPERIMENTAL_CATEGORIES, Matching
from clew.session import PreviousStepAction, Session


def action_specs(
    session: Session | None,
) -> list[tuple[str, list[str], Mapping[str, object]]]:
    """Describe every possible book action without opening a private plan."""
    number = {"type": "integer"}
    text = {"type": "string"}
    boolean = {"type": "boolean"}

    def tool(
        name: str, required: list[str], props: Mapping[str, object]
    ) -> tuple[str, list[str], Mapping[str, object]]:
        return name, required, props

    ui_preferences = {
        "type": "array",
        "description": "Host-defined surface names in preference order, favorite first.",
        "items": {"type": "string", "minLength": 1},
        "uniqueItems": True,
    }
    modes = {
        "type": "string",
        "enum": list(get_args(Matching)),
        "description": (
            "classic keeps the original planner. batched asks once for uncertain matches. "
            "ai also checks confident matches in one batch."
        ),
    }
    override = {
        **modes,
        "description": "Override for this call only. " + str(modes["description"]),
    }
    definitions = [
        tool(
            "configure_auto_continue",
            ["auto_continue_after_wait"],
            {"auto_continue_after_wait": boolean},
        ),
        tool(
            "configure_run_on_approve",
            ["run_on_approve"],
            {"run_on_approve": boolean},
        ),
        tool(
            "configure_auto_run",
            ["auto_run_max_steps"],
            {"auto_run_max_steps": {**number, "minimum": 0}},
        ),
        tool(
            "configure_matching",
            ["default_matching"],
            {"default_matching": modes},
        ),
        tool(
            "configure_navigation",
            ["previous_step_action"],
            {
                "previous_step_action": {
                    "type": "string",
                    "enum": list(get_args(PreviousStepAction)),
                }
            },
        ),
        tool(
            "configure_ranking",
            ["categories"],
            {
                "categories": {
                    "type": "array",
                    "minItems": 1,
                    "uniqueItems": True,
                    "items": {
                        "type": "string",
                        "enum": [*DEFAULT_CATEGORIES, *EXPERIMENTAL_CATEGORIES],
                    },
                },
                "weights": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "number",
                        "minimum": 0,
                    },
                },
                "ui_costs": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "number",
                        "minimum": 0,
                    },
                },
            },
        ),
        tool(
            "propose_plan",
            ["request"],
            {
                "request": text,
                "bindings": {"type": "object"},
                "ui_preferences": ui_preferences,
                "matching": override,
            },
        ),
        tool(
            "revise_plan",
            ["rejected_steps"],
            {
                "rejected_steps": {"type": "array", "items": number},
                "note": text,
                "revised_intents": {"type": "array", "items": text},
                "denied_plan": {**number, "minimum": 1},
                "ui_preferences": ui_preferences,
                "matching": override,
            },
        ),
        tool("set_slots", ["values"], {"values": {"type": "object"}}),
        tool("approve_plan", [], {"run_through": boolean}),
        tool("advance_plan", [], {}),
        tool("continue_at_step", ["step"], {"step": number}),
        tool("plan_status", [], {}),
        tool("show_plan", [], {}),
        tool("discard_plan", [], {}),
        tool("deny_plan", [], {}),
        tool("reapprove_plan", ["denied_plan"], {"denied_plan": {**number, "minimum": 1}}),
        tool("answer_plan", ["yes"], {"yes": boolean, "question_id": text}),
        tool("recheck_plan", [], {}),
        tool("supply_gap_input", ["text"], {"text": text}),
    ]

    if session is None or session.views.supported:
        definitions.append(tool("restore_plan_view", ["step"], {"step": number}))

    if session is None or session.views.previews_supported:
        definitions.append(tool("view_plan_step", ["step"], {"step": number}))

        if session is None or session.views.supported:
            definitions.append(tool("restore_step_view", ["step"], {"step": number}))

    if session is None or session.layouts.supported:
        definitions += [
            tool("review_layout", [], {}),
            tool(
                "prefer_layout",
                [],
                {
                    "changes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["widget"],
                            "properties": {"widget": text, "step": {**number, "minimum": 1}},
                        },
                    }
                },
            ),
            tool("use_original_layout", ["step"], {"step": number}),
        ]

    if session is None or session.explanation_mode is not None:
        definitions.append(tool("set_explanation_mode", ["enabled"], {"enabled": boolean}))

    return definitions
