"""Hand-written step gold for the dev intents: which scenario step carries out each intent.

GOLD maps every distinct expected intent string in cases.py (and in NEAR_MISS below) to a StepGold.
`accept` lists "scenario_key/step_id" strings, each an acceptable best match; the empty tuple means
REFUSE (no step in the host scenario library does what the user asked). Intents that occur only
in the holdout cases are in step_gold_holdout.py (do not read that file while building a matcher).

Rules used:
- Be strict about the action: "print the shot list" is REFUSE although a step shows the shot list.
- Synonyms of a supported action are supported (choose/select/pick project; bring up shot = open).
- A pronoun intent maps to what the verb does alone ("play it" -> the play step).
- An intent that needs several steps (or names several objects) maps to the first step it names.
- Several accepted steps only where two steps really do the same thing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .cases import Case, build


@dataclass(frozen=True)
class StepGold:
    accept: tuple[str, ...]
    note: str = ""

    @property
    def refuse(self) -> bool:
        return not self.accept


R: tuple[str, ...] = ()
CHOOSE_PROJECT = ("browse_project/choose-project", "open_shot/pick-project")
SHOT_LIST = ("browse_project/inspect-shot-list",)
OPEN_SHOT = ("inspect_shot/open-orbit-shot", "open_shot/pick-shot")
FRAMES = ("inspect_shot/read-shot-frames",)
LATEST = (
    "review_version/open-latest",
    "open_shot/pick-version",
    "read_notes/select-latest-version",
)
STATUS = ("review_version/read-status", "open_shot/check-status")
PLAY = ("play_version/play-preview",)
NOTES = ("read_notes/read-version-notes",)
WRITE = ("add_review_note/write-note",)
SUBMIT = ("check_job/submit-review",)
MONITOR = ("check_job/check-review",)
SIMFAIL = ("inspect_failed_job/simulate-review-failure",)
FAILED = ("inspect_failed_job/inspect-failed-review",)
PICK_TASK = ("update_task/pick-task",)
PICK_ANIM = ("update_task/pick-task", "submit_task/choose-animation-task")
PENDING = ("submit_task/send-task-for-review",)
INPROG = ("update_task/start-task",)


def label(table: dict[str, StepGold], key: str, accept: tuple[str, ...], note: str = "") -> None:
    new = StepGold(tuple(accept), note)
    if key in table:
        if table[key].accept != new.accept:
            raise AssertionError(f"conflicting labels for {key!r}")
        return
    table[key] = new


GOLD: dict[str, StepGold] = {}


def g(key: str, accept: tuple[str, ...], note: str = "") -> None:
    label(GOLD, key, accept, note)


# --------------------------------------------------------------------- near-miss builder
Part = tuple[str, tuple[str, ...], str]
NearRow = (
    tuple[int, list[Part]]
    | tuple[int, list[Part], str]
    | tuple[int, list[Part], str, str]
    | tuple[int, list[Part], str, str, str]
)


def r(intent: str, note: str) -> Part:
    """An intent no step carries out (REFUSE); the note says why."""
    return (intent, R, note)


def s(intent: str, steps: tuple[str, ...], note: str = "") -> Part:
    """An intent a step carries out."""
    return (intent, steps, note)


def build_near(prefix: str, table: dict[str, StepGold], rows: Sequence[NearRow]) -> list[Case]:
    """rows: (tier, parts[, sep[, pre[, post]]]). Text = pre + intents joined by sep + post;
    the expected split is the intents as typed. Labels are registered in `table`."""
    built = []
    for row in rows:
        tier, parts = row[0], row[1]
        sep = row[2] if len(row) > 2 else " and then "
        pre = row[3] if len(row) > 3 else ""
        post = row[4] if len(row) > 4 else ""
        intents = [p[0] for p in parts]
        for intent, steps, note in parts:
            label(table, intent, steps, note)
        built.append((tier, pre + sep.join(intents) + post, intents))
    return build(prefix, built)


# ------------------------------------------------------------------ existing dev intents
g("Open shot sh0040", OPEN_SHOT)
g("Play the selected version", PLAY)
g("Choose project ORBIT", CHOOSE_PROJECT)
g("Read the notes for the selected version", NOTES)
g("Add a review note about lighting", WRITE)
g("Submit a review job", SUBMIT)
g("Check the job monitor", MONITOR)
g(
    "Select task ORBIT_sh0040_anim",
    PICK_ANIM,
    "the animation task: pick-task or the animation-specific select step",
)
g("Set the task status to pending review", PENDING)
g("Change the task status to in progress", INPROG)
g("Look at the shot description and frame range", FRAMES)
g("Print the shot list", R, "print is unsupported; the shot-list step only looks at the list")
g(
    "Set the status of the newest take to approved",
    R,
    (
        "no step sets a version's status or approves; only task status can be "
        "set (pending review, in progress)"
    ),
)
g(
    "Flag this version for review",
    R,
    (
        "flagging a version is not a step; the review-status step is for tasks "
        "and needs 'set the task status'"
    ),
)
g("Play the trailer", R, "no trailer; play-preview plays only the selected version")
g(
    "Start the task ORBIT_sh0040_anim",
    INPROG,
    (
        "start the task = change its status to in progress; selecting the task "
        "comes first but the verb names the start"
    ),
)
g(
    "Bring up the details for sh0040 from the shot list",
    OPEN_SHOT,
    "bring up details of a shot = open that shot",
)
g("Restore the previous version", R, "no restore or previous-version step; only open-latest")
g("Open the latest version", LATEST, "open/select/click the latest version are the same action")
g("Show me the list of shots", SHOT_LIST)
g("play it", PLAY, "pronoun: play on its own is the play step")
g("Export the notes as a PDF", R, "export is unsupported; notes can only be read")
g("Delete the last note", R, "delete is unsupported; notes can only be added or read")
g("Archive project ORBIT", R, "archive is unsupported; the project step only chooses a project")
g(
    "Sort the shots by frame range",
    R,
    "sorting is unsupported; shot steps only look at the list or open a shot",
)
g("open shot sh0040", OPEN_SHOT)
g("play the selected version", PLAY)
g("read its notes", NOTES)
g("Pick the ORBIT project", CHOOSE_PROJECT, "pick = choose")
g("show me its list of shots", SHOT_LIST)
g("tell me its frame range", FRAMES, "frame range question = look at shot frame range")
g("check the job monitor", MONITOR)
g("Make a contact sheet from this version", R, "contact sheet is unsupported")
g("play it in the preview", PLAY)
g("set the task status to pending review", PENDING)
g("Select the latest version", LATEST, "select/open the latest version are the same action")
g("Open sh0040", OPEN_SHOT, "shot id without the word shot: open that shot")
g("read the notes", NOTES)
g("add a review note about lighting", WRITE)
g(
    "select task ORBIT_sh0040_anim",
    PICK_ANIM,
    "the animation task: pick-task or the animation-specific select step",
)
g("set the task status to in progress", INPROG)
g("open the latest version", LATEST, "open/select/click the latest version are the same action")
g("Open shot sh0040 and sh0050", OPEN_SHOT, "two shots joined by and; first step is open shot")
g("play the trailer", R, "no trailer; play-preview plays only the selected version")
g(
    "Submit a simulated failing review job",
    SIMFAIL,
    "the simulated failing job step, not the plain submit",
)
g("look at the failed review job", FAILED)
g("Open the shot list", SHOT_LIST, "open a list panel = look at it")
g("pick sh0040", OPEN_SHOT, "pick a shot id = open that shot")
g("Add a review note about lighting and framing", WRITE)
g("submit a review job", SUBMIT)
g("export the notes", R, "export is unsupported; notes can only be read")
g("open the first one", R, "no step for an unnamed or positional object; too vague to match")
g("change the task status to in progress", INPROG)
g('Choose project "ORBIT"', CHOOSE_PROJECT, "quoted project name")
g('open shot "sh0040"', OPEN_SHOT)
g("Read the notes", NOTES)
g("Set the task status to in progress", INPROG)
g("Check the job monitor again", MONITOR)
g("look at the shot description and frame range", FRAMES)
g("choose project ORBIT", CHOOSE_PROJECT)
g(
    "flag this version for review",
    R,
    (
        "flagging a version is not a step; the review-status step is for tasks "
        "and needs 'set the task status'"
    ),
)
g("approve the take", R, "approve is unsupported; no step approves a version")
g("archive project ORBIT", R, "archive is unsupported; the project step only chooses a project")
g("delete the last note", R, "delete is unsupported; notes can only be added or read")
g(
    "read the notes and status of the selected version",
    NOTES,
    "compound object: first step named is the notes",
)
g("compare sh0040 and sh0050", R, "compare is unsupported")
g("play it again", PLAY)
g(
    "start the task ORBIT_sh0040_anim",
    INPROG,
    (
        "start the task = change its status to in progress; selecting the task "
        "comes first but the verb names the start"
    ),
)
g("Play it", PLAY, "pronoun: play on its own is the play step")
g("Look at the failed review job", FAILED)
g("print the shot list", R, "print is unsupported; the shot-list step only looks at the list")
g("restore the previous version", R, "no restore or previous-version step; only open-latest")
g(
    "set the status of the newest take to approved",
    R,
    (
        "no step sets a version's status or approves; only task status can be "
        "set (pending review, in progress)"
    ),
)
g(
    "open the next shot",
    R,
    "relative navigation (next shot) is not a step; pick-shot needs a named shot",
)
g("OPEN SHOT sh0040", OPEN_SHOT)
g("PLAY IT", PLAY, "pronoun: play on its own is the play step")
g("Play it for me in the preview", PLAY)
g("open shot sh0050", OPEN_SHOT)
g("Open shot sh0050", OPEN_SHOT)
g(
    "Select task ORBIT_sh0050_anim",
    PICK_ANIM,
    "the animation task: pick-task or the animation-specific select step",
)
g(
    "play the latest version",
    PLAY,
    "plays a version; once the latest is selected this is the play step",
)
g(
    "submit a simulated failing review job",
    SIMFAIL,
    "the simulated failing job step, not the plain submit",
)
g("open sh0050", OPEN_SHOT, "shot id without the word shot: open that shot")
g("I actually want to play it", PLAY)
g(
    "Play the version that actually has the notes",
    R,
    "picking a version by its contents has no step; play-preview plays the selected version",
)
g("Open sh0040 and sh0050", OPEN_SHOT, "two shots joined by and; first step is open shot")
g("Add a review note about lighting and animation", WRITE)
g("Compare sh0040 and sh0050", R, "compare is unsupported")
g(
    "Read the notes and status of the selected version",
    NOTES,
    "compound object: first step named is the notes",
)
g("open shot sh0040 and sh0050", OPEN_SHOT, "two shots joined by and; first step is open shot")
g(
    "Open the next shot",
    R,
    "relative navigation (next shot) is not a step; pick-shot needs a named shot",
)
g(
    "bring up the details for sh0040 from the shot list",
    OPEN_SHOT,
    "bring up details of a shot = open that shot",
)

# ------------------------------------------------------------------ dev near-miss cases
# Familiar noun with an unsupported action, or a supported action on an unsupported object,
# and mixed requests. Ids are n<tier>_<nnn>.
_NEAR_ROWS: list[NearRow] = [
    # ---------------------------------------------------------------- tier 0
    (0, [r("Delete the shot list", "delete is unsupported; the shot list step only looks at it")]),
    (0, [r("Rename shot sh0040", "no step renames a shot; open-shot only opens it")]),
    (0, [r("Export the version notes", "export is unsupported; notes can only be read")]),
    (0, [r("Close project ORBIT", "no step closes a project; choose-project selects one")]),
    (
        0,
        [
            r(
                "Duplicate the animation task",
                "no duplicate step; task steps only select and set status",
            )
        ],
    ),
    (
        0,
        [
            r(
                "Email the job monitor",
                "email is unsupported; check-review only looks at the monitor",
            )
        ],
    ),
    (0, [r("Approve version v002", "no step approves a version")]),
    (0, [r("Lock the shot detail panel", "locking a panel is not a scenario step")]),
    (0, [r("cancel the review job", "jobs can only be submitted or looked at, not cancelled")]),
    (
        0,
        [r("retry the failed review job", "no retry; inspect-failed-review only looks at the job")],
        "",
        "Can you ",
    ),
    (0, [r("delete the failed review job", "delete is unsupported")], "", "Please "),
    (
        0,
        [
            r(
                "reassign the animation task to Maya",
                "no assignment step; only select and set status",
            )
        ],
    ),
    (
        0,
        [r("filter the shot list by status", "filtering is unsupported; the list is only viewed")],
        "",
        "",
        " please",
    ),
    (
        0,
        [
            r(
                "search the shot list for sh0040",
                "searching is unsupported; open-shot opens a named shot",
            )
        ],
        "",
        "Could you ",
    ),
    (0, [r("sort the versions by date", "sorting is unsupported")], "", "um "),
    (
        0,
        [
            r(
                "download the latest version",
                "download is unsupported; opening the latest version is not downloading",
            )
        ],
    ),
    (
        0,
        [r("render the selected version", "render is unsupported; only play exists")],
        "",
        "I'd like you to ",
    ),
    (0, [r("loop the selected version", "looping is unsupported; play-preview just plays")]),
    (0, [r("mute the preview", "audio control is unsupported")], "", "", " for me"),
    (
        0,
        [
            r(
                "scrub to frame 12 of the selected version",
                "seeking is unsupported; only play exists",
            )
        ],
    ),
    (0, [r("slow down the playback", "playback speed is unsupported")], "", "Can you "),
    (0, [r("stop the preview", "stop is unsupported; only play exists")]),
    (0, [r("tag shot sh0040 as final", "tagging is unsupported")]),
    (0, [r("rename project ORBIT", "no step renames a project; choose-project only selects it")]),
    (
        0,
        [
            r(
                "create project NOVA",
                "creating a project is unsupported; choose-project selects an existing one",
            )
        ],
    ),
    (0, [r("edit the last review note", "notes can only be added or read, not edited")]),
    (
        0,
        [
            r(
                "resolve the review notes",
                "resolving notes is unsupported; read-version-notes only looks",
            )
        ],
    ),
    (
        0,
        [
            r(
                "delete task ORBIT_sh0040_anim",
                "delete is unsupported; task steps only select and set status",
            )
        ],
    ),
    (
        0,
        [r("mark the task ORBIT_sh0040_anim as blocked", "blocked is not a supported task status")],
    ),
    (
        0,
        [
            r(
                "set the task status to on hold",
                "on hold is not a supported status; only pending review and in progress",
            )
        ],
    ),
    (0, [r("submit a render job", "only review jobs can be submitted")]),
    (
        0,
        [
            r(
                "add a task to shot sh0040",
                "creating tasks is unsupported; add-note is only for review notes",
            )
        ],
    ),
    (
        0,
        [
            r(
                "add an attachment to the review note",
                "attachments are unsupported; write-note adds text only",
            )
        ],
    ),
    (0, [r("check the render farm queue", "the job monitor is not the render farm queue")]),
    (
        0,
        [
            r(
                "check the resolution of the selected version",
                "only frame range and description are shown for a shot; no resolution view",
            )
        ],
    ),
    (0, [r("open the previous version", "only the latest version can be opened")]),
    (0, [r("open the oldest version", "only the latest version can be opened")]),
    (0, [r("open the latest version in RV", "opening in an external player is unsupported")]),
    (0, [r("compare the latest version with the previous one", "compare is unsupported")]),
    (
        0,
        [
            r(
                "show me the list of tasks",
                "no step shows a task list on its own; only the shot list is a look step",
            )
        ],
    ),
    (
        0,
        [
            r(
                "show me the version history",
                "no version-history view; only the latest version is opened",
            )
        ],
    ),
    (0, [r("tell me who made the latest version", "authorship is not shown by any step")]),
    (
        0,
        [
            r(
                "tell me the frame rate of sh0040",
                "frame rate is not frame range; the step shows description and frame range",
            )
        ],
    ),
    (
        0,
        [
            r(
                "play the failed review job",
                "a job cannot be played; play-preview plays the selected version",
            )
        ],
    ),
    (
        0,
        [
            r(
                "play the animation task",
                "a task cannot be played; play-preview plays the selected version",
            )
        ],
    ),
    (0, [r("read the artist schedule for sh0040", "no schedule view")]),
    (
        0,
        [r("Zoom into the frame", "zooming is unsupported; play-preview only plays")],
        "",
        "",
        " please",
    ),
    # ---------------------------------------------------------------- tier 1
    (1, [s("Open shot sh0040", OPEN_SHOT), r("export the version notes", "export is unsupported")]),
    (
        1,
        [
            r("Rename shot sh0040", "no step renames a shot"),
            s(
                "open the latest version",
                LATEST,
                "open/select the latest version are the same action",
            ),
        ],
        ", then ",
    ),
    (
        1,
        [
            s("Choose project ORBIT", CHOOSE_PROJECT),
            r("archive the project", "archive is unsupported; choose-project only selects"),
        ],
        " and ",
    ),
    (
        1,
        [
            s("play the selected version", PLAY),
            r("mute the preview", "audio control is unsupported"),
        ],
        ", ",
    ),
    (
        1,
        [s("Read the notes", NOTES), r("email them to the director", "email is unsupported")],
        " and then ",
    ),
    (
        1,
        [
            r("Delete the last review note", "delete is unsupported"),
            s("add a review note about lighting", WRITE),
        ],
        "; ",
    ),
    (
        1,
        [
            s("Submit a review job", SUBMIT),
            r("cancel the review job", "jobs cannot be cancelled"),
            s("check the job monitor", MONITOR),
        ],
        ", then ",
    ),
    (
        1,
        [
            s("check the job monitor", MONITOR),
            r("restart the job monitor", "restarting a monitor is not a step"),
        ],
        " and then ",
        "Please ",
    ),
    (
        1,
        [
            s("choose project NOVA", CHOOSE_PROJECT),
            s("show me the list of shots", SHOT_LIST),
            r("sort them by frame range", "sorting is unsupported"),
        ],
        ", then ",
        "Can you ",
    ),
    (
        1,
        [
            s("Open shot sh0050", OPEN_SHOT),
            s("look at the shot description and frame range", FRAMES),
            r("shift the frame range ten frames later", "editing the frame range is unsupported"),
        ],
        ", ",
    ),
    (
        1,
        [
            r("Approve version v003", "no step approves a version"),
            s("play it", PLAY, "pronoun: play on its own"),
        ],
        " then ",
    ),
    (
        1,
        [
            s(
                "Select task ORBIT_sh0040_anim",
                PICK_ANIM,
                "the animation task: pick-task or the animation-specific select step",
            ),
            r("assign it to Sam", "assignment is unsupported"),
        ],
        " and ",
    ),
    (
        1,
        [
            s("set the task status to in progress", INPROG),
            r("block the task", "blocking a task is unsupported"),
        ],
        ", then ",
    ),
    (
        1,
        [
            r("Print the version notes", "print is unsupported"),
            s("play the selected version", PLAY),
        ],
        ". ",
    ),
    (
        1,
        [
            s(
                "Open the latest version",
                LATEST,
                "open/select the latest version are the same action",
            ),
            r("compare it with the previous version", "compare is unsupported"),
        ],
        ", then ",
    ),
    (
        1,
        [
            s(
                "submit a simulated failing review job",
                SIMFAIL,
                "the simulated failing job step, not the plain submit",
            ),
            r("retry the failed job", "retry is unsupported"),
        ],
        " and then ",
        "um ",
    ),
    (
        1,
        [
            s("look at the failed review job", FAILED),
            r("delete the failed review job", "delete is unsupported"),
        ],
        "; ",
    ),
    (
        1,
        [
            r("Lock the shot detail panel", "locking a panel is not a scenario step"),
            s("check the job monitor", MONITOR),
        ],
        " and ",
    ),
    (
        1,
        [
            s("read the notes", NOTES),
            r("translate them into French", "translation is unsupported"),
            s("add a review note about the comp", WRITE),
        ],
        ", then ",
        "ok ",
    ),
    (
        1,
        [
            s("Open sh0040", OPEN_SHOT, "shot id without the word shot: open that shot"),
            r("tag the shot as final", "tagging is unsupported"),
        ],
        " and then ",
    ),
    (
        1,
        [
            r("Duplicate the animation task", "no duplicate step"),
            s("set the task status to pending review", PENDING),
        ],
        ", ",
    ),
    (
        1,
        [
            s("play it", PLAY, "pronoun: play on its own"),
            r("loop it", "looping is unsupported"),
            s("read its notes", NOTES, ""),
        ],
        ", then ",
    ),
    (
        1,
        [
            s("open shot sh0040", OPEN_SHOT),
            s(
                "open the latest version",
                LATEST,
                "open/select the latest version are the same action",
            ),
            r("download it", "download is unsupported"),
        ],
        ", then ",
        "Could you ",
    ),
    (
        1,
        [
            r("Create a new shot", "creating a shot is unsupported"),
            s("open shot sh0100", OPEN_SHOT),
        ],
        " and then ",
    ),
    (
        1,
        [s("choose the NOVA project", CHOOSE_PROJECT), r("rename it", "rename is unsupported")],
        " and ",
    ),
    (
        1,
        [
            s("show me the list of shots", SHOT_LIST),
            r("filter it by status", "filtering is unsupported"),
        ],
        ", then ",
        "",
        " for me",
    ),
    (
        1,
        [
            r("Export the notes as a PDF", "export is unsupported"),
            r("email the PDF to Priya", "email is unsupported"),
        ],
        " and then ",
    ),
    (
        1,
        [
            s("submit a review job", SUBMIT),
            s("check the job monitor", MONITOR),
            r("email me when it finishes", "notifications are unsupported"),
        ],
        ", then ",
        "I'd like you to ",
    ),
    (
        1,
        [
            s(
                "Select the latest version",
                LATEST,
                "open/select the latest version are the same action",
            ),
            r("approve it", "no step approves a version"),
        ],
        ", then ",
    ),
    (
        1,
        [
            r("Make the preview full screen", "full screen is unsupported"),
            s("play the selected version", PLAY),
        ],
        " and then ",
    ),
    (
        1,
        [
            s("Open shot sh0020", OPEN_SHOT),
            r("show me the version history", "no version-history view"),
        ],
        "; ",
    ),
    (
        1,
        [
            s("pick the ORBIT project", CHOOSE_PROJECT, "pick = choose"),
            r("close it", "closing a project is unsupported"),
        ],
        " and then ",
        "go ahead and ",
    ),
    (
        1,
        [
            r("Reopen the animation task", "reopening is unsupported"),
            s("set the task status to in progress", INPROG),
        ],
        ", then ",
    ),
]
NEAR_MISS = build_near("n", GOLD, _NEAR_ROWS)
