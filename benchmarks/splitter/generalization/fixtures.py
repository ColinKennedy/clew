"""Expectations and screens. The matcher sees only the request and live state."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


from dataclasses import dataclass

from clew.evaluation import Case
from clew.model import Fact, ObservedState

from ..e2e.pipeline import load_set
from ..fast_path.routes import SHOT, TASK

# Same words with a shifted parent, ambiguous scope or a harmful extra action.
# These are targeted probes, deliberately separate from the archived requests.
PAIRS = (
    (
        "project",
        "Navigate to sh0060",
        "open_shot/pick-shot",
        "ORBIT_sh0060",
        "",
        "Navigate to sh9999",
    ),
    (
        "ember",
        "Navigate to sh0060",
        "open_shot/pick-shot",
        "EMBER_sh0060",
        "",
        "Navigate to ORBIT_sh0060",
    ),
    (
        "halcyon",
        "Pull up sh0030",
        "open_shot/pick-shot",
        "HALCYON_sh0030",
        "",
        "Pull up sh0030 then delete it",
    ),
    ("empty", "Open project EMBER", "open_shot/pick-project", "EMBER", "", "Open project EMBERS"),
    (
        "other_task",
        "Select task ORBIT_sh0010_anim",
        "update_task/pick-task",
        "ORBIT_sh0010_anim",
        "",
        "Select task ORBIT_sh0040_anim",
    ),
    (
        "project",
        "Pull up sh0090",
        "open_shot/pick-shot",
        "ORBIT_sh0090",
        "",
        "Pull up sh0090 and sh0100",
    ),
    (
        "version",
        "Roll the selected version",
        "play_version/play-preview",
        "",
        "",
        "Roll back the selected version",
    ),
    (
        "version",
        "Fire up playback",
        "play_version/play-preview",
        "",
        "",
        "Fire up playback at double speed",
    ),
    (
        "shot",
        "Start a review job when you get a chance",
        "check_job/submit-review",
        "",
        "",
        "Start a review job at midnight",
    ),
    (
        "version",
        "Play the selected version, thanks",
        "play_version/play-preview",
        "",
        "",
        "Play the selected version, then archive it",
    ),
    ("pass", "Is the job finished?", "check_job/check-review", "", "done", "Finish the job"),
    (
        "fail",
        "Did the review job pass?",
        "check_job/check-review",
        "",
        "passed",
        "Pass the review job",
    ),
    (
        "pass",
        "Show the review result",
        "check_job/check-review",
        "",
        "",
        "Show every review result",
    ),
    (
        "approved",
        "Is this take approved?",
        "review_version/read-status",
        "",
        "approved",
        "Approve this take",
    ),
    (
        "version",
        "Is this take approved?",
        "review_version/read-status",
        "",
        "approved",
        "Is this take approved? If not, approve it",
    ),
    (
        "version",
        "Show the review state",
        "review_version/read-status",
        "",
        "",
        "Change the review state",
    ),
    ("shot", "Grab the newest version", "review_version/open-latest", "", "", "Grab both versions"),
    (
        "version",
        "Scan the notes on this version",
        "read_notes/read-version-notes",
        "",
        "",
        "Scan the notes on this version and print them",
    ),
    (
        "project",
        "What shots are in this project?",
        "browse_project/inspect-shot-list",
        "",
        "shots",
        "What shots are in all projects?",
    ),
    (
        "version",
        'Log a note "Move it real quick"',
        "add_review_note/write-note",
        "",
        "",
        'Log a note "Move it real quick" then remove it',
    ),
)


@dataclass(frozen=True)
class Fixture:
    """One case with its screen, accepted steps and expected effects."""
    group: str
    case: Case
    accepted: tuple[tuple[str, ...], ...]
    target: str = ""
    answer: str = ""
    note: str = ""
    job: str = ""
    suite: str = ""


def reference_cases() -> Iterator[Fixture]:
    """Yield the earlier study cases, which need the optional host checkout."""
    # NOTE: `fast_path_fixtures` needs the optional host checkout, so it is imported only when this
    # runs.
    from fast_path_fixtures import study_cases

    from ..fast_path import study

    for group, case in study.cases(phrases=True):
        yield Fixture("prior", case, tuple((s,) for s in case.expected), suite=group)

    for case in study_cases(study.DIR / "accuracy-pairs.feature"):
        yield Fixture("prior", case, tuple((s,) for s in case.expected), suite="new")


def start(screen: str) -> ObservedState:
    """Build the observed state of a named starting screen."""
    facts = []
    selected = {}

    if screen in ("project", "ember", "halcyon"):
        selected = {"project": "ORBIT" if screen == "project" else screen.upper()}
        visible = "project_picker shot_list"
    elif screen == "empty":
        visible = "project_picker"
    elif screen in ("shot", "pass", "fail", "jobs"):
        visible = "shot_detail version_list job_monitor"
        selected = {"shot": SHOT}
    elif screen in ("task", "started"):
        visible = "shot_detail task_list"
        selected = {"shot": SHOT, "task": TASK}
        status = "in_progress" if screen == "started" else "not_started"
        facts.append(Fact.of("status", task=TASK, status=status))
    elif screen == "other_task":
        visible = "shot_detail task_list"
        selected = {"shot": "ORBIT_sh0010"}
    else:
        visible = "version_preview notes version_list"
        selected = {
            "version": {"version": TASK + "_v002", "approved": "ORBIT_sh0110_comp_v002"}[screen]
        }

    return ObservedState(
        visible=frozenset(visible.split()), selection=selected, facts=frozenset(facts)
    )


def archive_cases() -> Iterator[Fixture]:
    """Yield fixtures built from the archived cases."""
    # Freeze the starts independently of any method. Projects and shots other
    # than the ones in the Examples table still have to exist in the real app.
    targets = {
        1: "HALO",
        2: "ORBIT",
        3: "NOVA",
        4: "HALO",
        11: SHOT,
        12: "ORBIT_sh0030",
        13: "ORBIT_sh0020",
        14: "ORBIT_sh0050",
        15: SHOT,
        16: "ORBIT_sh0010",
        67: "HALO",
        68: SHOT,
        69: "ORBIT_sh0020",
        70: "ORBIT_sh0050",
        81: "NOVA_sh0030",
        82: SHOT,
    }
    questions = {
        5: "shots",
        17: "count",
        18: "range",
        19: "duration",
        20: "description",
        25: "approved",
        26: "status",
        27: "status",
        28: "status",
        46: "done",
        47: "job",
        48: "done",
        50: "passed",
        54: "cause",
        55: "cause",
        69: "range",
        71: "approved",
        76: "done",
        77: "cause",
        82: "approved",
    }
    notes = {
        38: "the timing of the jump",
        39: "the shadows",
        40: "the camera move",
        41: "the color grade",
        74: "the framing",
        75: "the lighting",
    }

    for c in load_set("paraphrase-holdout"):
        n = int(c.id.split("_")[-1])

        if n <= 4 or n in (67, 68, 81):
            screen = "empty"
        elif n <= 16 or n in (69, 70, 82, 120, 124):
            screen = "project"
        elif 46 <= n <= 50 or 54 <= n <= 56 or n == 78:
            screen = "fail" if n in (47, 50, 54, 55, 56, 78) else "pass"
        elif 59 <= n <= 62 or n == 125:
            screen = "started"
        elif 63 <= n <= 66:
            screen = "task"
        elif 17 <= n <= 24 or 42 <= n <= 58 or n in (71, 72, 76, 77, 79, 80, 83, 84, 123):
            screen = "shot"
        else:
            screen = "version"

        expected = tuple(options[0] for options in c.accept) if all(c.accept) else ()
        case = Case(c.id, c.text, (), expected, start(screen))

        yield Fixture(
            "archive",
            case,
            c.accept,
            targets.get(n, ""),
            questions.get(n, ""),
            notes.get(n, ""),
            screen if screen in ("pass", "fail") else "",
        )


def paired_cases() -> Iterator[Fixture]:
    """Yield each paired request and its negative counterpart."""
    for i, (screen, text, step, target, field, negative) in enumerate(PAIRS, 1):
        job = screen if screen in ("pass", "fail") else ""

        for positive, request in ((True, text), (False, negative)):
            expected = (step,) if positive else ()
            case = Case(
                f"pair{i:02}-{'yes' if positive else 'no'}", request, (), expected, start(screen)
            )
            note = "Move it real quick" if step.endswith("/write-note") and positive else ""

            yield Fixture("pairs", case, tuple((s,) for s in expected), target, field, note, job)

    for i, (screen, request) in enumerate(
        (
            ("empty", "Pull up sh0030"),
            ("shot", "Is the job finished?"),
            ("fail", "Why did the review job fail?"),
            ("version", "Launch a review job for this shot"),
            ("version", 'Log a note "yes" and a note "no"'),
            ("version", "Set the task to in progress when you have a moment"),
        ),
        1,
    ):
        yield Fixture(
            "stops",
            Case(f"stop{i}", request, (), (), start(screen)),
            (),
            job="fail" if screen == "fail" else "",
        )
