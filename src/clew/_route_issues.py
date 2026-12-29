"""Present whole-request route failures without requiring the host to parse ranking traces."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from clew.binding import bind_text
from clew.model import Target

if TYPE_CHECKING:
    from clew.planning import Plan


def target_details(
    target: Target, bindings: Mapping[str, object] | None = None,
) -> dict[str, str]:
    """Describe the host control and its original authored source when available."""
    pairs = (bindings or {}).items()
    result = {"widget": bind_text(target.widget, pairs)}

    if target.element:
        result["element"] = bind_text(target.element, pairs)

    if target.source:
        result["source"] = target.source

    return result


def route_issues(plan: Plan) -> list[dict[str, object]]:
    """Preserve the exact blocked control. Unrelated pins are constraints, never evidence."""
    packet = plan.handoff

    if packet is None:
        return []

    reason = packet["reason"]
    issue: dict[str, object] = {"code": reason, "intent": packet["request"]}

    if reason == "blocked_by_pin":
        for key in ("pin", "target", "ref"):
            if key in packet:
                issue[key] = packet[key]

        issue["next"] = "ask_user"
        issue["guidance"] = (
            "Keep the pin. Ask the user to do the blocked action or unpin the control."
        )
    elif reason == "unverified_route":
        issue["next"] = "observe"
        issue["guidance"] = (
            "Check the current screen and prerequisites before trying another route. "
            "Do not run a partial or uncertain route."
        )
    elif reason == "no_match":
        issue["next"] = "host_fallback"
        issue["guidance"] = (
            "Check whether the host can handle the whole request while preserving its scope, "
            "pins and rejected steps. Ask the user if any part is unclear."
        )
    else:
        return []

    return [issue]
