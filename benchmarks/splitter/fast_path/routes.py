"""Local comparison for the ORBIT fixture. No case labels or model calls."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from latency import Version

    from clew.model import ObservedState, Step

from dataclasses import dataclass
from pathlib import Path

from clew.binding import bind_step
from clew.config import RankingConfig
from clew.model import Screen
from clew.ranking import Library, missing_facts, observed_facts, pin_violations, screen_changes

TASK = "ORBIT_sh0040_anim"
SHOT = "ORBIT_sh0040"
BINDINGS = dict(task=TASK, shot="sh0040", project="ORBIT")
OPEN = "open-latest"
NOTES = "read-version-notes"
FRAMES = "read-shot-frames"
SHOT_STEP = "open-orbit-shot"
TASK_STEP = "choose-animation-task"
BASE = {
    "play-preview": "play version",
    "submit-review": "submit review job",
    "simulate-review-failure": "submit failing review job",
    "write-note": "add review note <body>",
    OPEN: "open latest version",
    NOTES: "read version notes",
    FRAMES: "read frame range",
    SHOT_STEP: "open shot sh0040",
    "choose-project": "select orbit project",
    TASK_STEP: "select animation task",
    "read-status": "read version status",
}
MODES = {
    "zero": (0, 0),
    "one": (1, 0),
    "examples": (100, 0),
    "declared": (0, 1),
    "outcomes": (0, 2),
    "both": (100, 2),
}

RoutePlan = tuple[float, tuple[str, ...], str, str | None]


class LatestSource(Protocol):
    """The version lookups needed to resolve "latest"."""

    def latest_shot_version(self, shot_id: str) -> Version | None:
        """Return the latest version of a shot, or None."""

    def versions(self, *, shot_id: str | None = None) -> list[Version]:
        """List versions, optionally only those of one shot."""


@dataclass(frozen=True)
class Goal:
    """A step that a clause asks for, with how strongly and what it needs."""

    name: str
    strength: int
    latest: bool
    specific: bool
    body: str = ""
    answer: str = ""
    needs_task: bool = False


def normalize(text: str) -> str:
    """Lowercase the text, unify "latest" wordings and drop filler words."""
    text = re.sub(r"\b(?:most recent|newest)\b", "latest", text.lower())
    text = re.sub(r"\b(?:selected|current|this)\s+(?=version|shot)", "", text)

    return " ".join(w for w in text.split() if w not in ("a", "the", "its", "me"))


def index(
    steps: Iterable[tuple[tuple[str, str], Step]], count: int, outcomes: int
) -> dict[str, dict[str, int]]:
    """Map normalized phrases to the steps they name, with weights."""
    entries: dict[str, dict[str, int]] = {}

    def add(phrase: str, step: str, weight: int) -> None:
        entries.setdefault(normalize(phrase), {})[step] = weight

    # wanna-split: ignore[WS208]  # two lines that fill the table through the local `add`
    for (
        step_name,
        phrase,
    ) in BASE.items():
        add(phrase, step_name, 3)

    if outcomes:
        for (_, name), step in steps:
            if name in ("pick-project", "pick-shot", "pick-version", "check-status"):
                continue

            if step.look and not step.action:
                target = step.look.split("looks at ")[-1].split(" for ")[0]

                for verb in ("read", "show", "check"):
                    add(verb + " " + target, name, 2)

            for fact in step.results_in:
                if fact.name == "selected":
                    kind, value = fact.args[0]

                    if value not in ("*", "<task>"):
                        add("select " + kind + " " + value, name, 2)

                if fact.name == "status" and name == "send-task-for-review":
                    add(
                        "set " + TASK + " to " + dict(fact.args)["status"].replace("_", " "),
                        name,
                        2,
                    )

    used = 0

    for line in Path(__file__).with_name("wording.feature").read_text().splitlines():
        tag, _, value = line.strip().partition(": ")

        if tag == "# step":
            name = value
            used = 0
        elif tag == "# example" and used < count:
            add(value.split(" => ")[0], name, 4)
            used += 1
        elif tag == "# outcome" and outcomes == 2:
            add(value, name, 2)

    return entries


def split(request: str) -> list[tuple[str, str]]:
    """Split a request into (part, quoted body) clauses, or none if unclear."""
    quotes = re.findall(r'"([^"]*)"', request)

    if request.count('"') != 2 * len(quotes) or len(quotes) > 1 or "<" in request:
        return []

    text = re.sub(r'"[^"]*"', "<body>", request).strip().rstrip(".?!")
    text = re.sub(r"^(?:please |could you )| please$", "", text, flags=re.I)
    parts = re.split(r",?\s+(?:and then|and|then)\s+", text, flags=re.I)

    return [(p, quotes[0] if quotes else "") for p in parts]


def _goals_for(body: str, entries: dict[str, dict[str, int]], part: str) -> list[Goal]:
    """Look the clause up in `entries`, ignoring the demo shot where it adds nothing."""
    phrase = normalize(part)
    # wanna-split: ignore[WS201]  # the helper is already this lookup
    specific = "sh0040" in phrase
    latest = "latest" in phrase

    if phrase.startswith(("read ", "show ", "check ", "tell ", "what ", "play ", "open ")):
        if "notes" in phrase or "status" in phrase:
            phrase = re.sub(r" (?:of|for|on) (?:latest )?version(?: of sh0040)?$", "", phrase)

        phrase = re.sub(r" (?:of|for) (?:shot )?sh0040$", "", phrase)

    if phrase.startswith(("submit ", "kick off ", "start ", "run ")):
        phrase = re.sub(" for shot$", "", phrase)

    if phrase == "play latest version":
        phrase = "play version"

    goals = []

    for name, weight in entries.get(phrase, {}).items():
        if specific and name not in (
            OPEN,
            NOTES,
            FRAMES,
            SHOT_STEP,
            "play-preview",
            "start-task",
            "send-task-for-review",
        ):
            continue

        if name == "write-note" and not body:
            continue

        goals.append(Goal(name, weight, latest, specific, body))

    return goals


def match(
    part: str, quote: str, entries: dict[str, dict[str, int]], *, strict_notes: bool = False
) -> list[Goal]:
    """Return the goals one clause could mean."""
    body = ""

    if re.search(r"\b(?:actually|instead|cancel|never mind|except|but|every|all)\b", part, re.I):
        return []

    if part.endswith("<body>"):
        body = quote
    elif (
        m := re.search(r" (?:about|on) ((?:the )?[\w-]+(?: [\w-]+){0,3})$", part, re.I)
    ) and re.search(r"\b(note|comment|feedback)\b", part, re.I):
        if strict_notes and m[0].lower().startswith(" on "):
            # "On this version" can specify a destination without providing a body.
            return []

        body = m[1]
        part = part[: m.start()] + " <body>"

    if "<body>" in part and (
        not body.strip() or any(c in body for c in "[]<>") or body.strip() != body
    ):
        return []

    return _goals_for(body, entries, part)


def latest_id(data: LatestSource, shot: str | None) -> str | None:
    """Return the ID of the shot's latest version if it is unambiguous."""
    if not shot:
        return None

    value = data.latest_shot_version(shot)

    if value is None or sum(v.id == value.id for v in data.versions(shot_id=shot)) != 1:
        return None

    return value.id


def clauses_for(
    request: str, entries: dict[str, dict[str, int]], *, strict_notes: bool = False
) -> tuple[list[list[Goal]], str]:
    """Split a request and match every clause, returning the stage reached."""
    parts = split(request)

    if not parts:
        return [], "split"

    clauses = [match(*pair, entries, strict_notes=strict_notes) for pair in parts]

    if not all(clauses):
        return [], "match"

    return clauses, "matched"


def routes(
    lib: Library,
    state: ObservedState,
    data: LatestSource,
    request: str,
    entries: dict[str, dict[str, int]],
    mode: str,
    banned: Sequence[str] = (),
    *,
    strict_notes: bool = False,
) -> tuple[list[RoutePlan], str]:
    """Plan a request from its wording alone."""
    clauses, stage = clauses_for(request, entries, strict_notes=strict_notes)

    if not clauses:
        return [], stage

    return plan_clauses(lib, state, data, clauses, mode, banned)


def plan_clauses(
    lib: Library,
    state: ObservedState,
    data: LatestSource,
    clauses: Sequence[Sequence[Goal]],
    mode: str,
    banned: Sequence[str] = (),
    *,
    bindings: Mapping[str, str] = BINDINGS,
    target_shot: str | None = None,
) -> tuple[list[RoutePlan], str]:
    """Use the same plan search and constraints for every wording experiment."""
    if not clauses or not all(clauses):
        return [], "match"

    keys = {name: key for key in lib.steps for name in [key[1]]}
    facts = observed_facts(state)
    selected = state.selection
    screen = Screen(state.visible, state.collapsed)
    config = RankingConfig()

    # This fixture has one authored shot and task. Never bind unknown IDs by example.
    # After changing shot, use the destination scenario to restore its own panels.
    def search(reverse: bool) -> list[RoutePlan]:
        path: list[str] = []
        score = 0.0
        have = facts
        view = screen
        shot = selected.get("shot")
        version = selected.get("version")
        body = ""

        def push(name: str, stack: tuple[str, ...] = ()) -> bool:
            nonlocal have, view, shot, version, score

            if name in stack or len(stack) > 3 or name in banned:
                return False

            key = keys[name]
            step = bind_step(lib.steps[key], bindings)

            for need in missing_facts(step.requires, have):
                producers = [
                    k
                    for k in lib.producers.get(need.name, ())
                    if not missing_facts([need], bind_step(lib.steps[k], bindings).results_in)
                ]

                # An unspecified selection cannot authorize choosing an arbitrary record.
                if "*" in dict(need.args).values() or not producers:
                    return False

                preferred = min(
                    producers, key=lambda k: (k[0] != key[0], bool(lib.steps[k].slots), k)
                )

                if not reverse and preferred[0] != key[0]:
                    return False

                if not push(preferred[1], (*stack, name)):
                    return False

            if missing_facts(step.requires, have):
                return False

            changes = screen_changes(view, step, lib.targets[key])

            if pin_violations(
                step, changes, state.pins, lib.content_widgets, config.pin_content_facts
            ):
                return False

            if name in (OPEN, "select-latest-version"):
                version = latest_id(data, shot)

                if not version:
                    return False

            if name == SHOT_STEP:
                shot = SHOT
                version = None

            if name == "pick-shot":
                if target_shot is None:
                    return False

                shot, version = target_shot, None

            for result in step.results_in:
                if result.name == "selected":
                    kind = dict(result.args).keys()
                    clear = set(kind)

                    if "project" in kind:
                        clear.update(["shot", "version", "task"])
                        shot = version = None

                    if "shot" in kind:
                        clear.update(["version", "task"])

                    have = frozenset(
                        f
                        for f in have
                        if f.name != "selected" or not clear.intersection(dict(f.args))
                    )

                have = have | {result}

            view = view.apply(changes)
            score -= 0.02 * len(changes) + 0.5
            path.append(name)

            return True

        for i, choices in enumerate(clauses):
            goal = max(choices, key=lambda g: g.strength)
            name = goal.name

            if (
                goal.specific
                and shot != SHOT
                and name != SHOT_STEP
                and (selected.get("project") != "ORBIT" or not reverse or not push(SHOT_STEP))
            ):
                return []

            if goal.latest or name == OPEN:
                latest = latest_id(data, shot)

                if not latest:
                    return []

                if version != latest and name != OPEN:
                    if not reverse and name != NOTES:
                        return []

                    if not push(
                        "select-latest-version"
                        if name == NOTES and (not reverse or SHOT_STEP in path)
                        else OPEN
                    ):
                        return []

            if name in ("play-preview", NOTES, "read-status", "write-note") and not version:
                return []

            # QML submits against the selected version before considering the shot.
            if name in ("submit-review", "simulate-review-failure") and version:
                return []

            if name == "start-task" and shot != SHOT:
                return []

            if goal.needs_task and not (
                selected.get("task") == TASK or {TASK_STEP, "pick-task"}.intersection(path)
            ):
                return []

            if (
                name in (TASK_STEP, SHOT_STEP)
                and selected.get("project") != "ORBIT"
                and "choose-project" not in path
            ):
                return []

            if name == FRAMES and not goal.specific and shot != SHOT:
                return []

            if (
                name == "send-task-for-review"
                and not goal.specific
                and TASK_STEP not in path
                and selected.get("task") != TASK
            ):
                return []

            if (
                name == OPEN
                and reverse
                and i + 1 < len(clauses)
                and clauses[i + 1][0].name == NOTES
            ):
                alternatives = [
                    k for k in lib.producers["selected"] if k[1] in (OPEN, "select-latest-version")
                ]
                following = clauses[i + 1][0].name if i + 1 < len(clauses) else None
                name = min(
                    alternatives,
                    key=lambda k: (
                        following is not None and k[0] != keys[following][0],
                        len(screen_changes(view, lib.steps[k], lib.targets[k])),
                        k[1] != OPEN,
                    ),
                )[1]

            if goal.body and body:
                return []

            if name == NOTES and path and path[-1] == "select-latest-version":
                score += 0.05

            if not push(name):
                return []

            if goal.latest and version != latest:
                return []

            score += (
                goal.strength
                + 1
                + bool(lib.steps[keys[name]].results_in or lib.steps[keys[name]].look)
            )
            body = goal.body or body

        return [(round(score, 3), tuple(path), body, version)]

    forward = search(False) if mode != "backward" else []

    if mode == "forward" or (mode == "fallback" and forward):
        plans = forward
    else:
        backward = search(True)
        plans = backward if mode == "backward" else forward + backward

        if mode == "verify":
            plans = [p for p in forward if p in backward]

    return sorted(set(plans), reverse=True), "planned" if plans else "planning"
