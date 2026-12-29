"""Bind verified records, plan the whole request, and read replies from displayed values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from latency import UI, DataService

    from clew.model import ObservedState
    from clew.ranking import Library

    from .engine import Matcher

from ..fast_path.interpret import frame_answer
from ..fast_path.routes import BINDINGS, FRAMES, SHOT, SHOT_STEP, TASK, Goal, plan_clauses
from .catalog import resolve
from .engine import IDS, Decision


@dataclass(frozen=True)
class Route:
    """A chosen plan, its slot bindings and the question or reply field."""
    plan: tuple[float, tuple[str, ...], str | None, str | None]
    bindings: tuple[tuple[str, str], ...]
    field: str


def route(
    model: Matcher,
    text: str,
    lib: Library,
    state: ObservedState,
    data: DataService,
    banned: tuple[str, ...] = (),
) -> Route | None:
    """Match a request, bind the records it names and plan it, or return None."""
    d = model.match(text, data, state.selection)

    if not d.goals:
        return None

    bindings = dict(BINDINGS)
    selected = dict(state.selection)
    target_shot = None

    if model.features and IDS in model.features and not d.records:
        if len(d.goals) == 1 and d.goals[0].name == SHOT_STEP:
            record = resolve(data, selected, "shot", BINDINGS["shot"])

            if not record:
                return None

            if record.identifier != SHOT:
                d = Decision((Goal("pick-shot", 3, False, False),), (record,))

        scoped_task = any(
            g.name == "pick-task"
            or (g.name in ("start-task", "send-task-for-review") and g.specific)
            for g in d.goals
        )

        if scoped_task and not resolve(data, selected, "task", TASK):
            return None

    # One value per slot throughout this prototype's PlanTracker replay.
    if len({r.kind for r in d.records}) != len(d.records):
        return None

    for record in d.records:
        if resolve(data, selected, record.kind, record.key) != record:
            return None

        bindings["project"] = record.project
        bindings[record.kind] = record.key

        if record.kind == "project":
            selected = {"project": record.key}
        elif record.kind == "shot":
            target_shot = record.identifier
            selected = {"project": record.project, "shot": target_shot}

    if d.records:
        # A record lookup cannot make a step hard-wired to a different shot portable.
        for g in d.goals:
            if g.name in {"open-orbit-shot", "choose-project"}:
                return None

            if (
                g.name in {FRAMES, "choose-animation-task", "send-task-for-review", "start-task"}
                and selected.get("shot") != SHOT
            ):
                return None

        if any(g.name == "inspect-shot-list" for g in d.goals) and bindings["project"] != "ORBIT":
            return None

    # A "current" job must exist. A question never starts one as a prerequisite.
    names = [g.name for g in d.goals]
    checking = {"check-review", "inspect-failed-review"}.intersection(names)
    submitting = {"submit-review", "simulate-review-failure"}.intersection(names)

    if checking and (not selected.get("job") or submitting):
        return None

    if len([g for g in d.goals if g.name == FRAMES]) > 1:
        return None

    plans, _ = plan_clauses(
        lib,
        state,
        data,
        [[g] for g in d.goals],
        "fallback",
        banned,
        bindings=bindings,
        target_shot=target_shot,
    )

    if not plans:
        return None

    frame = next((g.answer for g in d.goals if g.name == FRAMES), "")

    return Route(plans[0], tuple(sorted(bindings.items())), d.question or frame)


def _selected_rows(ui: UI, *, version: bool, job: bool) -> list[dict[str, str]]:
    """List the rows that match what is selected in the widget that answers."""
    widget = "version_preview" if version else "job_monitor" if job else "shot_detail"
    key = ui.selection.get("version" if version else "job" if job else "shot")
    rows = [r for r in ui.rows(widget) if r["key"] == key]

    return rows


def _job_value(field: str, row: Mapping[str, str]) -> str | bool:
    """Read a job field from its monitor row."""
    status = row["detail"].partition(" · ")[0]
    job_values: dict[str, str | bool] = {
        "job": status,
        "done": status in ("passed", "failed"),
        "passed": status == "passed",
    }

    return job_values[field]


def reply(ui: UI, field: str) -> str | bool | list[str] | list[int] | int | None:
    """No case, expected answer or data service is available to this reader."""
    if not field:
        return None

    version = field in {"status", "approved", "review"}
    job = field in {"job", "done", "passed"}

    if field == "shots":
        return [row["key"] for row in ui.rows("shot_list")]

    rows = _selected_rows(ui, version=version, job=job)

    if len(rows) != 1:
        return None

    row = rows[0]

    if version:
        version_values: dict[str, str | bool] = {
            "status": row["label"],
            "approved": row["label"] == "approved",
            "review": row["label"] == "pending_review",
        }

        return version_values[field]

    if job:
        return _job_value(field, row)

    span = row["detail"].rpartition(" · ")[2].split("\u2013")

    if len(span) != 2 or not all(n.isdecimal() for n in span):
        return None

    return frame_answer(field, *map(int, span))
