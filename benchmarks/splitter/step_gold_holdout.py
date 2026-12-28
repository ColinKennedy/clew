# Do not read this file while building a matcher.
"""Step gold for the intents that occur only in the holdout cases, plus the holdout near-miss
cases."""

from __future__ import annotations

from .cases import Case
from .step_gold import (  # noqa: F401
    CHOOSE_PROJECT,
    FAILED,
    FRAMES,
    INPROG,
    LATEST,
    MONITOR,
    NOTES,
    OPEN_SHOT,
    PENDING,
    PICK_ANIM,
    PICK_TASK,
    PLAY,
    SHOT_LIST,
    SIMFAIL,
    STATUS,
    SUBMIT,
    WRITE,
    NearRow,
    R,
    StepGold,
    build_near,
    label,
    r,
    s,
)
from .step_gold import GOLD as _DEV_GOLD

GOLD: dict[str, StepGold] = {}


def g(key: str, accept: tuple[str, ...], note: str = "") -> None:
    label(GOLD, key, accept, note)


# ------------------------------------------------------------------ holdout-only intents
g("Display the shot list", SHOT_LIST, "display = show/look at")
g("Check the notes for sh0100", NOTES, "check the notes = read the notes (not write-note)")
g("Choose the NOVA project", CHOOSE_PROJECT)
g("Start playback of the selected version", PLAY, "start playback = play")
g(
    "Mark the task ORBIT_sh0050_light as done",
    R,
    "done is not a supported task status; only pending review and in progress",
)
g("Compare version v002 with v003", R, "compare is unsupported")
g("What's the frame range of sh0010", FRAMES, "frame range question = look at shot frame range")
g("open shot sh0010", OPEN_SHOT)
g("Open shot sh0010", OPEN_SHOT)
g("Open shot sh0100", OPEN_SHOT)
g("Select task NOVA_sh0010_comp", PICK_TASK, "comp task: pick-task only")
g("Export the notes", R, "export is unsupported; notes can only be read")
g("archive project NOVA", R, "archive is unsupported; the project step only chooses a project")
g("Choose project NOVA", CHOOSE_PROJECT)
g("Open shot sh0010 and sh0100", OPEN_SHOT, "two shots joined by and; first step is open shot")
g("Look at the shot description", FRAMES, "the step looks at description and frame range together")
g("look at the frame range", FRAMES, "the step looks at description and frame range together")
g("choose project NOVA", CHOOSE_PROJECT)
g("open shot sh0100", OPEN_SHOT)
g(
    "sort the shots by frame range",
    R,
    "sorting is unsupported; shot steps only look at the list or open a shot",
)
g("make a contact sheet from this version", R, "contact sheet is unsupported")
g(
    "Open shot sh0010 and sh0100 and sh0200",
    OPEN_SHOT,
    "several shots joined by and; first step is open shot",
)
g("compare sh0010 and sh0100", R, "compare is unsupported")
g("Start the task NOVA_sh0010_comp", INPROG, "start the task = change its status to in progress")
g("choose the NOVA project", CHOOSE_PROJECT)
g(
    "select task NOVA_sh0010_anim",
    PICK_ANIM,
    "the animation task: pick-task or the animation-specific select step",
)
g("I actually want you to read the notes", NOTES)
g("PLAY THE SELECTED VERSION", PLAY)
g("CHECK THE JOB MONITOR", MONITOR)
g("Pause it", R, "pause is unsupported; only play exists")
g(
    "Check the status and notes of the latest version",
    STATUS,
    "compound object: first named is the status; notes follow",
)
g("Compare sh0010 and sh0100 and sh0200", R, "compare is unsupported")
g(
    "Set the status and priority of the task to approved",
    R,
    "priority and approved are not supported task fields or statuses",
)
g("open sh0010", OPEN_SHOT, "shot id without the word shot: open that shot")
g("Open sh0010", OPEN_SHOT, "shot id without the word shot: open that shot")
g(
    "Select task NOVA_sh0010_anim",
    PICK_ANIM,
    "the animation task: pick-task or the animation-specific select step",
)

# ------------------------------------------------------------------ holdout near-miss cases
# Ids are nh<tier>_<nnn>. Intents already labelled in step_gold.GOLD are not repeated in GOLD above.
_NEAR_HOLDOUT_ROWS: list[NearRow] = [
    # ---------------------------------------------------------------- tier 0
    (
        0,
        [
            r(
                "Throw away the shot list",
                "discarding a list is unsupported; the step only looks at it",
            )
        ],
    ),
    (0, [r("Trash the selected version", "delete-like action is unsupported")]),
    (0, [r("Bookmark shot sh0100", "bookmarking is unsupported; open-shot only opens a shot")]),
    (
        0,
        [r("send the notes to Priya", "sending is unsupported; notes can only be read")],
        "",
        "Can you ",
    ),
    (0, [r("print the job monitor", "print is unsupported; check-review only looks")]),
    (0, [r("group the shots by status", "grouping is unsupported; the shot list is only viewed")]),
    (
        0,
        [r("hide the notes panel", "hiding a panel is not a scenario step; read-notes only looks")],
        "",
        "Please ",
    ),
    (0, [r("pin the version preview", "pinning is not a scenario step")]),
    (0, [r("log out", "no logout step")]),
    (0, [r("flip the preview horizontally", "image transforms are unsupported")]),
    (0, [r("undo the last review note", "undo is unsupported; notes can only be added or read")]),
    (0, [r("ship the version to the client", "delivery is unsupported")], "", "I want you to "),
    (
        0,
        [
            r(
                "change the task status to approved",
                "approved is not a supported task status; only pending review and in progress",
            )
        ],
    ),
    (0, [r("set the shot status to in progress", "only task status can be set, not shot status")]),
    (0, [r("submit a lighting task", "only review jobs can be submitted; no step creates a task")]),
    (
        0,
        [
            r(
                "read the frame range of the selected version",
                "frame range belongs to a shot; no step reads it for a version",
            )
        ],
    ),
    (
        0,
        [
            r(
                "start the review job again",
                "jobs can only be submitted; there is no start or restart step for an existing job",
            )
        ],
        "",
        "",
        " please",
    ),
    (
        0,
        [
            r(
                "select the latest review note",
                "notes cannot be selected; only the latest version can be",
            )
        ],
    ),
    (0, [r("choose a different theme for the panels", "themes are unsupported")]),
    (0, [r("open the notes in a new window", "no new windows")]),
    (
        0,
        [r("expand the shot detail panel", "expanding a panel is not a scenario step")],
        "",
        "Could you ",
    ),
    (0, [r("add a version to the shot", "creating versions is unsupported")]),
    (
        0,
        [
            r(
                "watch the failed review job",
                "no such step; inspect-failed-review looks at the job, which is not watching it",
            )
        ],
        "",
        "um ",
    ),
    (
        0,
        [
            r(
                "play the shot list",
                "a list cannot be played; play-preview plays the selected version",
            )
        ],
    ),
    # ---------------------------------------------------------------- tier 1
    (
        1,
        [
            s("Switch to project NOVA", CHOOSE_PROJECT, "switch to a project = choose it"),
            r("rename it", "rename is unsupported"),
        ],
        " and then ",
    ),
    (
        1,
        [s("open shot sh0200", OPEN_SHOT), r("bookmark it", "bookmarking is unsupported")],
        ", then ",
    ),
    (
        1,
        [
            r("Throw away the latest version", "discarding a version is unsupported"),
            s("play the selected version", PLAY),
        ],
        " and ",
    ),
    (
        1,
        [s("check the job monitor", MONITOR), r("print it", "print is unsupported")],
        ", then ",
        "Please ",
    ),
    (
        1,
        [
            s("show me the list of shots", SHOT_LIST),
            s("open shot sh0100", OPEN_SHOT),
            r("sort the versions by date", "sorting is unsupported"),
        ],
        ", then ",
    ),
    (
        1,
        [
            r("Send the notes to Priya", "sending is unsupported"),
            s("add a review note about the comp", WRITE),
        ],
        "; ",
    ),
    (
        1,
        [
            s(
                "Open the latest version",
                LATEST,
                "open/select the latest version are the same action",
            ),
            s("read its notes", NOTES),
            r("resolve them", "resolving notes is unsupported"),
        ],
        ", then ",
    ),
    (
        1,
        [
            r("Mute the preview", "audio control is unsupported"),
            s("play it", PLAY, "pronoun: play on its own"),
        ],
        " and then ",
    ),
    (
        1,
        [
            s("pick the NOVA project", CHOOSE_PROJECT, "pick = choose"),
            r("close it when you are done", "closing a project is unsupported"),
        ],
        " and ",
    ),
    (
        1,
        [
            s(
                "start the task NOVA_sh0010_anim",
                INPROG,
                "start the task = change its status to in progress",
            ),
            r("assign it to Sam", "assignment is unsupported"),
        ],
        ", then ",
        "ok ",
    ),
    (
        1,
        [
            r("Cancel the failed review job", "jobs cannot be cancelled"),
            s("submit a review job", SUBMIT),
        ],
        ". ",
    ),
    (
        1,
        [
            s("select task NOVA_sh0100_comp", PICK_TASK, "comp task: pick-task only"),
            r("rename it", "rename is unsupported"),
            s("set the task status to pending review", PENDING),
        ],
        ", then ",
    ),
    (
        1,
        [
            s("Look at the failed review job", FAILED),
            r("email the logs to Maya", "email is unsupported"),
        ],
        " and then ",
    ),
    (
        1,
        [
            r("Approve version v004", "no step approves a version"),
            r("lock the shot", "locking a shot is unsupported"),
        ],
        " and ",
    ),
    (
        1,
        [
            s("open shot sh0010", OPEN_SHOT),
            s(
                "look at the frame range",
                FRAMES,
                "the step looks at description and frame range together",
            ),
            r("export it to a spreadsheet", "export is unsupported"),
        ],
        ", then ",
        "Can you ",
    ),
    (
        1,
        [
            s("read the notes", NOTES),
            r("compare them with the last round", "compare is unsupported"),
        ],
        " and then ",
        "",
        " for me",
    ),
]
NEAR_MISS_HOLDOUT: list[Case] = build_near("nh", GOLD, _NEAR_HOLDOUT_ROWS)

# Labels that duplicate dev labels are dropped so each intent is labelled once overall.
for _k in [k for k in GOLD if k in _DEV_GOLD]:
    if GOLD[_k].accept != _DEV_GOLD[_k].accept:
        raise ValueError(f"The holdout and dev labels conflict for {_k!r}.")
    del GOLD[_k]
