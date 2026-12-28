"""The demo's plain English vocabulary and its existing record lookup interface."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from types import SimpleNamespace

    from latency import DataService

    from clew.ranking import Library


from dataclasses import dataclass
from itertools import product

from ..fast_path.routes import FRAMES, NOTES, OPEN, SHOT_STEP, TASK_STEP
from .phrases import PARTICLES, replace_beginning

# The same beginning can mean different things with different objects. Require
# the WHOLE rewritten request to match a step in its own family.
NAV = (OPEN, SHOT_STEP, "choose-project", "pick-project", "pick-shot", "pick-task", TASK_STEP)
READ = (NOTES, "read-status", "check-review", "inspect-failed-review", FRAMES, "inspect-shot-list")
PLAY = "play-preview"
NOTE = "write-note"
JOB = "submit-review"
INFERABLE = frozenset((*NAV, *READ, PLAY))

FAMILIES = (
    (
        (
            "navigate to",
            "jump into",
            "hop over to",
            "hop to",
            "dive into",
            "go into",
            "get into",
            "switch me over to",
            "move to",
            "open up",
            "load up",
            "switch over to",
            "take me into",
            "bring me to",
            "grab",
            "fetch",
            "access",
            "pull up",
            "browse to",
            "select",
            "go to",
            "take me to",
            "switch to",
            "choose",
            "load",
            "find",
            "pick",
        ),
        "open",
        NAV,
    ),
    (
        (
            "peek at",
            "look over",
            "take a peek at",
            "inspect",
            "scan",
            "fetch up",
            "gimme",
            "pull up",
            "bring up",
            "show me",
            "list",
            "go through",
            "view",
            "look at",
            "check",
            "show",
            "read",
            "see",
            "get me",
            "give me",
        ),
        "show",
        READ,
    ),
    (("roll", "run", "start playing", "put on", "play back", "let me watch"), "play", (PLAY,)),
    (("fire up", "begin", "start up", "kick off", "launch"), "start", (PLAY,)),
    (
        (
            "fire off",
            "launch",
            "initiate",
            "queue up",
            "send off",
            "start up",
            "kick off",
            "run",
            "start",
        ),
        "submit",
        (JOB,),
    ),
    (("log", "jot down", "record", "write down", "make"), "add", (NOTE,)),
    (
        ("flip", "move", "switch", "change", "put", "update"),
        "set",
        ("send-task-for-review", "start-task"),
    ),
)


@dataclass(frozen=True)
class Record:
    kind: str
    key: str
    identifier: str
    project: str
    shot: str = ""


# Pairs specific to one action. Never reinterpret an approval or a status
# question as a request to change a status.
def alternatives(text: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    low = text.casefold()

    for prefixes, verb, steps in FAMILIES:
        rewritten = replace_beginning(low, verb, prefixes)

        if rewritten is None:
            continue

        # Preserve user bytes outside the leading words, including note contents.
        suffix = text[len(low) - len(rewritten) + len(verb) :]

        # Do not splice a new verb onto an unrecognized phrasal verb.
        # "roll back" must never become "play back".
        if len(text) != len(low) or suffix.strip().partition(" ")[0].lower() in PARTICLES:
            continue

        candidate = verb + suffix

        if verb == "set":
            candidate = candidate.replace(" over to ", " to ", 1)

        if verb == "submit" and "review" not in low.split():
            continue

        yield candidate, steps


def resolve(
    data: DataService | SimpleNamespace, selected: Mapping[str, str], kind: str, key: str
) -> Record | None:
    """Consult the current parent every time. A slot example is never evidence."""
    project = selected.get("project")
    shot = selected.get("shot")

    if kind == "project":
        projects = [p for p in data.projects() if p.id == key]

        if len(projects) != 1:
            return None

        row = projects[0]

        return Record(kind, row.id, row.id, row.id)

    if kind == "shot" and project:
        shots = [s for s in data.shots(project_id=project) if s.code == key or s.id == key]

        if len(shots) != 1:
            return None

        shot_row = shots[0]

        if shot_row.project_id != project:
            return None

        return Record(kind, shot_row.code, shot_row.id, project, shot_row.id)

    if kind == "task" and shot and project:
        tasks = [t for t in data.tasks(shot_id=shot) if t.id == key]

        if len(tasks) != 1:
            return None

        task = tasks[0]

        if task.shot_id == shot and any(s.id == shot for s in data.shots(project_id=project)):
            return Record(kind, task.id, task.id, project, shot)

    return None


# API-002: the helper hides this lookup from callers.
def record_templates(  # colint: ignore[API-002]
    entries: dict[str, str]
) -> dict[tuple[str, str], tuple[str, str]]:
    """Match a variable record as one token in a literal surrounding phrase."""
    templates = {}

    for phrase, step in entries.items():
        if step not in {"pick-shot", "pick-task", "pick-project"}:
            continue

        kind = step.removeprefix("pick-")
        before, marker, after = phrase.partition(f"<{kind}>")

        if marker:
            templates[before, after] = (kind, step)

    return templates


def reference(  # colint: ignore[API-002] - the helper hides this lookup from callers
    text: str,
    templates: dict[tuple[str, str], tuple[str, str]],
    data: DataService | SimpleNamespace,
    selection: Mapping[str, str],
) -> tuple[str, Record] | None:
    found = set()

    for (before, after), (kind, step) in templates.items():
        if not text.lower().startswith(before) or not text.lower().endswith(after):
            continue

        value = text[len(before) : len(text) - len(after)]

        if (
            value
            and all(c.isalnum() or c in "_-" for c in value)
            and (record := resolve(data, selection, kind, value))
        ):
            found.add((step, record))

    return next(iter(found)) if len(found) == 1 else None


# API-002: the helper hides this lookup from callers.
def question_index(  # colint: ignore[API-002]
    lib: Library | SimpleNamespace
) -> dict[str, tuple[str, str]]:
    """Invert observations to questions. Only read-only steps with actual evidence qualify."""
    available = {step.id: step for step in lib.steps.values() if step.look and not step.action}
    result: dict[str, tuple[str, str] | None] = {}

    def add(name: str, field: str, *groups: tuple[str, ...]) -> None:
        for parts in product(*groups):
            key = " ".join(parts)
            previous = result.setdefault(key, (name, field))

            if previous != (name, field):
                result[key] = None

    reads = ("read", "show", "show me", "check", "tell me", "what is", "what's")
    versions = (
        "the version",
        "the selected version",
        "this version",
        "the current version",
        "this take",
        "the latest version",
        "the newest version",
        "it",
    )
    step = available.get("read-status")

    if (
        step
        and "status" in (step.look or "")
        and step.explanation_target
        and step.explanation_target.element == "status_badge"
    ):
        add(step.id, "approved", ("is",), versions, ("approved", "approved yet"))
        add(step.id, "review", ("is",), versions, ("pending review", "in review"))
        add(step.id, "status", ("where does",), versions, ("stand in review", "stand"))
        add(
            step.id,
            "status",
            reads,
            ("the review state", "the approval status", "the review status", "the status badge"),
            ("of", "on", "for"),
            versions,
        )
        add(
            step.id,
            "status",
            ("what does", "what's"),
            ("the status badge",),
            ("say on", "show for"),
            versions,
        )

    step = available.get("check-review")

    if (
        step
        and "job monitor" in (step.look or "")
        and step.explanation_target
        and "passed" in (step.explanation_tip or "")
    ):
        jobs = ("the job", "this job", "the review job", "the review run", "it")
        add(step.id, "done", ("is",), jobs, ("done", "done yet", "finished", "complete"))
        add(step.id, "done", ("did",), jobs, ("finish", "complete"))
        add(step.id, "done", ("has",), jobs, ("finished", "completed"))
        add(step.id, "passed", ("has",), jobs, ("passed", "succeeded"))
        add(step.id, "passed", ("did",), jobs, ("pass", "succeed"))
        add(step.id, "job", ("how is", "how's"), jobs, ("going", "doing"))
        add(step.id, "job", ("how is", "how's"), jobs)
        add(step.id, "job", ("what happened to", "what happened with"), jobs)
        add(step.id, "job", reads, ("the status of", "the result of"), jobs)

    step = available.get("inspect-shot-list")

    if step and "list of shots" in (step.look or ""):
        add(
            step.id,
            "shots",
            ("which shots", "what shots"),
            (
                "are there",
                "are in here",
                "are in there",
                "do we have",
                "do we have in here",
                "are in this project",
                "are in the project",
            ),
        )
        add(step.id, "shots", ("what's", "what is", "whats"), ("in the shot list",))

    # The monitor shows status, not a reason for a failure. No "why" answer.
    return {k: v for k, v in result.items() if v is not None}
