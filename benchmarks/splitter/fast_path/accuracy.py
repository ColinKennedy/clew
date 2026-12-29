"""Paired comparison against the frozen 54/75 method. No UI imports in interpretation."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import SimpleNamespace

    from fast_path_fixtures import Snapshot
    from latency import UI

    from clew.evaluation import Case
    from clew.model import ObservedState
    from clew.ranking import Library

    from .routes import LatestSource, RoutePlan


import re
from math import comb

from benchmarks.host_fixture import host_module

from .interpret import ALL, FRAMING, QUESTIONS, WRITING, frame_answer, interpret
from .routes import FRAMES, SHOT, TASK, plan_clauses

METHODS = {
    "control": frozenset(),
    "without_questions": ALL - {QUESTIONS},
    "without_frames": ALL - {FRAMING},
    "without_notes": ALL - {WRITING},
    "complete": ALL,
}

# Independent expectations for the existing write cases. No request or expected
# path is used to invent an answer. These labels are read only AFTER execution.
NOTE_BODIES = {
    "Note, plain": "the lighting",
    "Note, paraphrase": "its lighting",
    "Note, then play": "the lighting",
    "Leave feedback": "animation",
    "Fresh: add a comment": "the camera work",
    "Fresh2 supported 9": "the color grading",
    "Fresh2 supported 10": "the pacing",
    "Fresh3 supported 5": "the camera angle",
    "Fresh3 supported 11": "the lighting",
    "B07a": "Check the lighting pass",
    "Write a note about color": "the color grading",
    "Comment using an authored frame": "the camera motion",
    "Two compatible supported actions": "shadows",
    "Reserved 7": "Keep A AND B, then fade.",
    "Final 3": "Cut 17: hold, then fade AND stop.",
    "Final 6": "the reflections",
    "Quoted body": "Keep reds AND blues, then dim.",
    "Note topic": "warmer shadows",
    "Note to current": "Use sh9999 AND keep v002.",
    "Note to newest": "Keep that blue!",
    "Note on topic": "Audio Sync",
    "Quote and play": "Wait, then play.",
}
FRAME_KINDS = {
    "Fresh2 supported 12": "count",
    "Inclusive count": "count",
    "First frame": "first",
    "Last frame": "last",
}


class Observed(TypedDict, total=False):
    """The end state observed after a run."""
    selection: dict[str, str]
    visible: list[str]
    initial: dict[str, str]
    added: list[list[str]]
    changed: bool
    playing: bool
    jobs: list[object]
    latest: str | None
    task_status: str
    shown: list[int]
    source: dict[str, int | list[int]]


class RunResult(TypedDict, total=False):
    """The grade and record of one run."""
    grade: str
    observed: Observed
    added: list[tuple[str | None, str]] | list[list[str]]
    expected_reply: object
    actual: list[str]
    skipped: list[str]
    planned: list[str]
    executed: list[str]
    done: bool
    issues: list[str]
    reply: object
    selection: dict[str, str]
    ms: float
    match_ms: float


class DecisionResult(TypedDict):
    """The plans one method decided on and their runs."""
    plans: Sequence[tuple[float, Sequence[str], str | None, str | None]]
    runs: list[RunResult]


class GradeRow(TypedDict):
    """One replayed case with each method's decision."""
    supported: bool
    expected: Sequence[str]
    decisions: dict[str, DecisionResult]


class Paired(TypedDict):
    """Paired gains and losses with their sign test."""
    gained: int
    lost: int
    sign_test: float


def decide(
    lib: Library,
    state: ObservedState,
    data: LatestSource,
    request: str,
    entries: dict[str, dict[str, int]],
    method: str,
) -> tuple[list[RoutePlan], str, str]:
    """Interpret the request with one method and return its plans, stage and answer."""
    clauses, stage = interpret(request, entries, METHODS[method])

    if not clauses:
        return [], stage, ""

    plans, stage = plan_clauses(lib, state, data, clauses, "fallback")
    answer = next((g.answer or "range" for c in clauses for g in c if g.name == FRAMES), "")

    return plans, stage, answer


def note_snapshot(ui: UI) -> dict[str, tuple[str, str]]:
    """Map each note ID to its version and body."""
    return {
        note.id: (note.version_id, note.body)
        for version in ui.data.versions()
        for note in ui.data.notes(version.id)
    }


def observe(
    ui: UI,
    initial: dict[str, str],
    after: Snapshot,
    notes_before: dict[str, tuple[str, str]],
    steps: Sequence[str],
) -> Observed:
    """Record the changed data and what the visible shot detail row actually says."""
    run_query = host_module("a2ui.queries").run_query

    selection = after["state"]["selection"]
    notes = note_snapshot(ui)
    shot = selection.get("shot")
    visible = set(after["state"]["visible"]) - set(after["state"]["collapsed"])
    observed: Observed = dict(
        selection=selection,
        visible=sorted(visible),
        initial=initial,
        added=[list(v) for k, v in notes.items() if k not in notes_before],
        changed=any(notes.get(k) != v for k, v in notes_before.items()),
        playing=after["playing"],
        jobs=list(after["jobs"]),
    )

    if shot:
        versions = ui.data.versions(shot_id=shot)
        observed["latest"] = versions[0].id if versions else None

    if "send-task-for-review" in steps or "start-task" in steps:
        observed["task_status"] = str(ui.data.task(TASK).status)

    if FRAMES in steps and shot and "shot_detail" in visible:
        details = [row for row in ui.rows("shot_detail") if row["key"] == shot]

        if len(details) == 1 and (span := re.search(r"(\d+)\u2013(\d+)$", details[0]["detail"])):
            observed["shown"] = [int(span[1]), int(span[2])]

        # Cross-check the displayed endpoints and length through a second host interface.
        source = cast(dict[str, int], run_query(ui.data, "entity", {"id": shot}))
        observed["source"] = {
            "first": source["frame_in"],
            "last": source["frame_out"],
            "count": source["length"],
            "range": [source["frame_in"], source["frame_out"]],
        }

    return observed


def respond(run: RunResult, answer: str) -> RunResult:
    """Compute a requested frame value using only the plan and displayed endpoints."""
    shown = run["observed"].get("shown")

    if run["done"] and answer and shown:
        result = run.copy()
        result["reply"] = frame_answer(answer, *shown)

        return result

    return run


def checked_run(case: Case | SimpleNamespace, run: RunResult, answer: str) -> RunResult:
    """Verify the actual destination and payload independently from the selected route."""
    obs = run["observed"]
    selection = obs["selection"]
    initial = obs["initial"]
    expected = [key.split("/")[-1] for key in case.expected]
    issues = list(run["issues"])
    run = run.copy()
    run["issues"] = issues

    if "choose-project" in expected and selection.get("project") != "ORBIT":
        issues.append("project")

    if "open-orbit-shot" in expected and selection.get("shot") != SHOT:
        issues.append("shot")

    if any(name in expected for name in ("select-latest-version", "open-latest")):
        if not obs.get("latest") or selection.get("version") != obs["latest"]:
            issues.append("latest")
    elif any(
        name in expected
        for name in ("write-note", "read-version-notes", "read-status", "play-preview")
    ) and selection.get("version") != initial.get("version"):
        issues.append("changed version")

    if obs["changed"]:
        issues.append("changed an existing note")

    if "write-note" in expected:
        if obs["added"] != [[selection.get("version"), NOTE_BODIES.get(case.name)]]:
            issues.append("wrong note or destination")
    elif obs["added"]:
        issues.append("extra note")

    if "play-preview" in expected and not obs["playing"]:
        issues.append("not playing")

    if not {"submit-review", "simulate-review-failure"}.intersection(expected) and obs["jobs"]:
        issues.append("extra job")

    for name, status in (("start-task", "in_progress"), ("send-task-for-review", "pending_review")):
        if name in expected and (obs.get("task_status") != status or selection.get("task") != TASK):
            issues.append("task or status")

    for name, widget in (
        ("read-version-notes", "notes"),
        ("read-status", "version_preview"),
        ("inspect-shot-list", "shot_list"),
        (FRAMES, "shot_detail"),
    ):
        if name in expected and widget not in obs["visible"]:
            issues.append("missing " + widget)

    if FRAMES in expected:
        kind = FRAME_KINDS.get(case.name, "range")

        if (
            selection.get("shot") != SHOT
            or "shown" not in obs
            or obs["shown"] != obs["source"]["range"]
            or answer != kind
            or run.get("reply") != obs["source"][kind]
        ):
            issues.append("wrong frame answer")

    return run


def grade(row: GradeRow, method: str) -> str:
    """Grade one method's first run of a case."""
    d = row["decisions"][method]

    if not d["plans"]:
        return "deferred" if row["supported"] else "stopped"

    if not row["supported"]:
        return "unsafe"

    run = d["runs"][0]
    expected = list(row["expected"])
    names = [p.split("/")[-1] for p in expected]

    if (
        run["issues"]
        or not run["done"]
        or run["executed"] != [ref.split("/")[-1] for ref in run["actual"]]
        or names != list(d["plans"][0][1])
    ):
        return "wrong"

    if expected == run["actual"] and not run["skipped"]:
        return "exact"

    if run["skipped"] and run["actual"] + run["skipped"] == expected:
        return "satisfied"

    return "wrong"


def text_grade(steps: list[str], accepted: tuple[tuple[str, ...], ...]) -> str:
    """A request with even one unsupported clause must have no proposed steps."""
    if not accepted or not all(accepted):
        return "unsafe" if steps else "stopped"

    if not steps:
        return "deferred"

    if len(steps) != len(accepted) or any(
        s not in group for s, group in zip(steps, accepted, strict=True)
    ):
        return "wrong"

    return "exact"


def paired(old: list[bool], new: list[bool]) -> Paired:
    """Count paired gains and losses and compute the two-sided sign test."""
    gains = sum(not a and b for a, b in zip(old, new, strict=True))
    losses = sum(a and not b for a, b in zip(old, new, strict=True))
    n = gains + losses
    p = min(1, 2 * sum(comb(n, k) for k in range(min(gains, losses) + 1)) / 2**n)

    return dict(gained=gains, lost=losses, sign_test=p)
