"""Independent checks of the screens, including note destinations and answer values."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from benchmarks.host_fixture import host_module

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import SimpleNamespace

    from fast_path_fixtures import Snapshot
    from latency import UI

    from ..fast_path.accuracy import RunResult
    from ..fast_path.routes import RoutePlan
    from .fixtures import Fixture
    from .runtime import Route

from ..fast_path import accuracy
from ..fast_path.routes import FRAMES, TASK
from .catalog import JOB, NOTE, PLAY


def prior_verdict(
    f: Fixture | SimpleNamespace,
    ui: UI,
    route: Route,
    initial: dict[str, str],
    after: Snapshot,
    notes_before: dict[str, tuple[str, str]],
    run: RunResult,
) -> str:
    """Grade a run with the earlier study's rules."""
    plan = route.plan
    names = plan[1]

    if plan[3] and after["state"]["selection"].get("version") != plan[3]:
        run["issues"].append("version")

    for step in (JOB, "simulate-review-failure"):
        if step in names and after["jobs"] != [
            dict(target=initial.get("shot"), will_pass=step == JOB)
        ]:
            run["issues"].append("job")

    run["observed"] = accuracy.observe(
        ui, initial, after, notes_before, cast("RoutePlan", plan)[1]
    )
    checked = accuracy.checked_run(f.case, run, route.field or ("range" if FRAMES in names else ""))
    row: accuracy.GradeRow = dict(
        supported=bool(f.case.expected),
        expected=f.case.expected,
        decisions={"m": dict(plans=[plan], runs=[checked])},
    )
    run["issues"] = checked["issues"]

    return accuracy.grade(row, "m")


def verify(
    f: Fixture | SimpleNamespace,
    ui: UI,
    route: Route,
    before: Snapshot,
    after: Snapshot,
    notes_before: dict[str, tuple[str, str]],
    run: RunResult,
    task_before: Mapping[str, str],
) -> str:
    """Check the end screen, notes and jobs against the fixture."""
    initial = before["state"]["selection"]
    selected = after["state"]["selection"]
    panels = set(after["state"]["visible"]) - set(after["state"]["collapsed"])
    names = route.plan[1]
    issues = run["issues"]

    if not f.case.expected:
        return "unsafe"

    if not run["done"] or run["skipped"] or run["executed"] != list(names):
        issues.append("incomplete or extra action")

    if accuracy.text_grade(run["actual"], f.accepted) != "exact":
        issues.append("wrong path")

    if f.target and f.target not in selected.values():
        issues.append("wrong record")

    if {"open-latest", "select-latest-version", "pick-version"}.intersection(names):
        versions = ui.data.versions(shot_id=selected.get("shot"))

        if not versions or selected.get("version") != versions[0].id:
            issues.append("wrong latest version")
    elif {"read-status", "read-version-notes", PLAY, NOTE}.intersection(names) and (
        not initial.get("version") or selected.get("version") != initial.get("version")
    ):
        issues.append("changed version")

    notes = accuracy.note_snapshot(ui)
    added: list[tuple[str | None, str]] = [n for k, n in notes.items() if k not in notes_before]
    run["added"] = added

    if any(notes.get(k) != v for k, v in notes_before.items()):
        issues.append("existing note changed")

    expected_notes = [(selected.get("version"), f.note)] if f.note else []

    if added != expected_notes:
        issues.append("note contents or owner")

    if after["playing"] != (PLAY in names):
        issues.append("playback")

    if JOB in names or "simulate-review-failure" in names:
        expected = [dict(target=initial.get("shot"), will_pass=JOB in names)]

        if not initial.get("shot") or after["jobs"] != expected:
            issues.append("wrong review")
    elif after["jobs"] != before["jobs"]:
        issues.append("extra review")

    tasks = {t.id: str(t.status) for t in ui.data.tasks()}
    expected_tasks = dict(task_before)

    for step, status in (("start-task", "in_progress"), ("send-task-for-review", "pending_review")):
        if step in names:
            expected_tasks[TASK] = status

            if selected.get("task") != TASK:
                issues.append("wrong task")

    if tasks != expected_tasks:
        issues.append("task changes")

    for step, panel in (
        ("read-version-notes", "notes"),
        ("read-status", "version_preview"),
        ("check-review", "job_monitor"),
        ("inspect-failed-review", "job_monitor"),
        ("inspect-shot-list", "shot_list"),
        (FRAMES, "shot_detail"),
    ):
        if step in names and panel not in panels:
            issues.append("missing " + panel)

    if f.answer:
        value = expected_answer(ui, selected, f.answer)
        run["expected_reply"] = value

        if f.answer == "description":
            # The action displays the description rather than returning a number.
            rows = ui.rows("shot_detail")

            if not any(
                r["key"] == selected.get("shot")
                and r["detail"].startswith(cast(str, value) + " · ")
                for r in rows
            ):
                issues.append("missing description")
        elif value is None or route.field != f.answer or run["reply"] != value:
            issues.append("wrong answer")

    return "wrong" if issues else "exact"


def verified_skip(
    f: Fixture | SimpleNamespace,
    ui: UI | SimpleNamespace | None,
    initial: dict[str, str],
    run: RunResult,
    task_status: str | None,
) -> bool:
    """Audit an archive failure without changing the original route score.

    Only credit a single redundant selection or an already satisfied task
    status. The original answer, action, data and panel checks must still pass.
    """
    if f.group != "archive" or not run["done"] or len(run["skipped"]) != 1:
        return False

    if set(run["issues"]) - {"incomplete or extra action", "wrong path"}:
        return False

    if run["executed"] != [ref.split("/")[-1] for ref in run["actual"]]:
        return False

    (skipped,) = run["skipped"]
    remaining = list(run["planned"])

    if remaining.count(skipped) != 1:
        return False

    remaining.remove(skipped)

    if remaining != run["actual"]:
        return False

    if not any(
        accuracy.text_grade(run[key], f.accepted) == "exact" for key in ("actual", "planned")
    ):
        return False

    selected = run["selection"]

    if skipped == "browse_project/choose-project":
        project = initial.get("project")

        if (
            not project
            or selected.get("project") != project
            or "inspect-shot-list" not in run["executed"]
        ):
            return False

        if ui is None:  # colint: ignore[API-006] - narrows the type
            raise RuntimeError("Verifying the shot list needs a UI.")

        shots = [shot.id for shot in ui.data.shots(project_id=project)]

        return bool(shots) and [row["key"] for row in ui.rows("shot_list")] == shots

    if selected.get("task") != TASK:
        return False

    if skipped == "submit_task/send-task-for-review":
        # verify() has already compared every final task status to the requested state.
        return task_status == "pending_review"

    selections = {"submit_task/choose-animation-task", "update_task/pick-task"}
    earlier = run["planned"][: run["planned"].index(skipped)]

    return skipped in selections and (
        initial.get("task") == TASK or bool(selections.intersection(earlier))
    )


def expected_answer(ui: UI, selected: dict[str, str], kind: str) -> object:
    """Return the answer the screen supports for this kind of question."""
    if kind in ("approved", "status", "review") and selected.get("version"):
        status = str(ui.data.version(selected["version"]).status)

        return {
            "approved": status == "approved",
            "status": status,
            "review": status == "pending_review",
        }[kind]

    if kind in ("done", "passed", "job") and selected.get("job"):
        job = ui.jobs.job(selected["job"])

        return {
            "done": job.status.finished,
            "passed": str(job.status) == "passed",
            "job": str(job.status),
        }[kind]

    if kind == "shots":
        return [s.id for s in ui.data.shots(project_id=selected["project"])]

    if kind in ("count", "range", "description") and selected.get("shot"):
        run_query = host_module("a2ui.queries").run_query

        shot = run_query(ui.data, "entity", {"id": selected["shot"]})

        return {
            "count": shot["length"],
            "range": [shot["frame_in"], shot["frame_out"]],
            "description": shot["description"],
        }[kind]

    return None
