"""Do not read: hidden holdout, owner only.

Hidden holdout of paraphrased requests for the intent matcher. Never tune on it, never open it
while building a
matcher. Same structure and label rules as step_gold_paraphrase.py (`accept` = acceptable steps,
() = REFUSE).
Rows may carry two or three intents; every intent is labelled on its own.
Wordings that could be read either way were left out on purpose.
"""

from __future__ import annotations

from .cases import Case
from .step_gold import (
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
    PLAY,
    SHOT_LIST,
    SIMFAIL,
    STATUS,
    SUBMIT,
    WRITE,
)
from .step_gold_builders import (
    NearRow,
    Part,
    StepGold,
    build_near,
    r,
    s,
)

PARA_HOLDOUT_GOLD: dict[str, StepGold] = {}

_SINGLE = [
    ("Hop over to the HALO project real quick", CHOOSE_PROJECT),
    ("Could you switch me over to project ORBIT", CHOOSE_PROJECT),
    ("Let's get into the NOVA project when you get a sec", CHOOSE_PROJECT),
    ("I want to work in project HALO", CHOOSE_PROJECT),
    ("Which shots do we have in here", SHOT_LIST),
    ("Gimme the shot list", SHOT_LIST),
    ("Could you fetch up the list of shots for me", SHOT_LIST),
    ("Scroll through the shots in this project", SHOT_LIST),
    ("whats in the shot list rn", SHOT_LIST),
    ("Show all the shots for this project, please", SHOT_LIST),
    ("Jump into sh0040 real quick", OPEN_SHOT),
    ("Take me to sh0030", OPEN_SHOT),
    ("Open up shot sh0020 for this project", OPEN_SHOT),
    ("Dive into shot sh0050", OPEN_SHOT),
    ("Can you load shot sh0040 when you get a sec", OPEN_SHOT),
    ("Navigate to sh0010", OPEN_SHOT),
    ("How many frames is this shot", FRAMES),
    ("What's the frame range on the current shot", FRAMES),
    ("Tell me how long the selected shot runs", FRAMES),
    ("Read me the shot description", FRAMES),
    ("Grab the newest version for me", LATEST),
    ("Load up the most recent version", LATEST),
    ("Open the newest take", LATEST),
    ("Take me to the latest take for this shot", LATEST),
    ("Is this version approved", STATUS),
    ("What's the status badge say on this version", STATUS),
    ("Where does this version stand in review", STATUS),
    ("Can you check the review state of the version", STATUS),
    ("Run the selected version", PLAY),
    ("Fire up playback", PLAY),
    ("Roll the selected version for me", PLAY),
    ("Please play this version real quick", PLAY),
    ("Let it play", PLAY),
    ("Any feedback on this version", NOTES),
    ("What did people say about this take", NOTES),
    ("Open the notes for this version", NOTES),
    ("Scan the notes on the selected version", NOTES),
    ("Add a note about the timing of the jump", WRITE),
    ("Log a review note about the shadows", WRITE),
    ("Drop a review note on the camera move", WRITE),
    ("Post a review note about the color grade when you get a sec", WRITE),
    ("Fire off a review job for this shot", SUBMIT),
    ("Start a review job real quick", SUBMIT),
    ("Queue up a review job", SUBMIT),
    ("Send this shot off for a review job", SUBMIT),
    ("Is the job done yet", MONITOR),
    ("How's the review job going", MONITOR),
    ("Did the review job finish", MONITOR),
    ("Peek at the job monitor", MONITOR),
    ("Has the review run passed", MONITOR),
    ("Fire off a review job that will fail on purpose", SIMFAIL),
    ("Start a fake failing review job", SIMFAIL),
    ("Kick off a review job rigged to crash", SIMFAIL),
    ("Why did the review job fail", FAILED),
    ("Show me what broke in the failed review job", FAILED),
    ("Dig into the failed review job real quick", FAILED),
    ("Go to the animation task for this shot", PICK_ANIM),
    ("Grab task ORBIT_sh0040_anim", PICK_ANIM),
    ("Hand the task over for review", PENDING),
    ("Set the task to pending review for me", PENDING),
    ("Flip the task status to pending review", PENDING),
    ("Send the task off to pending review when you get a sec", PENDING),
    ("Begin work on the task", INPROG),
    ("Set the task to in progress real quick", INPROG),
    ("Flip the task over to in progress", INPROG),
    ("Switch the task status to in progress please", INPROG),
]

# (sep, [(intent, accept)...]) rows with 2-3 intents
_MULTI: list[tuple[str, list[tuple[str, tuple[str, ...]]]]] = [
    (
        " and then ",
        [("Hop over to project HALO", CHOOSE_PROJECT), ("pull up the list of shots", SHOT_LIST)],
    ),
    (
        ", then ",
        [("go into the ORBIT project", CHOOSE_PROJECT), ("jump to shot sh0040", OPEN_SHOT)],
    ),
    (" and ", [("take me to sh0020", OPEN_SHOT), ("tell me its frame range", FRAMES)]),
    (", then ", [("dive into shot sh0050", OPEN_SHOT), ("grab the newest version", LATEST)]),
    (" and then ", [("load the latest take", LATEST), ("is it approved", STATUS)]),
    (", then ", [("open the newest version", LATEST), ("run it", PLAY)]),
    (" and ", [("play the selected version", PLAY), ("any feedback on it", NOTES)]),
    (
        ", then ",
        [
            ("check what people said about this take", NOTES),
            ("drop a review note about the framing", WRITE),
        ],
    ),
    (
        " and then ",
        [("log a review note about the lighting", WRITE), ("start a review job", SUBMIT)],
    ),
    (", then ", [("queue up a review job", SUBMIT), ("is it done yet", MONITOR)]),
    (" and ", [("fire off a failing review job", SIMFAIL), ("show me why it failed", FAILED)]),
    (", then ", [("peek at the job monitor", MONITOR), ("dig into the failed review job", FAILED)]),
    (" and then ", [("go to the animation task", PICK_ANIM), ("set it to in progress", INPROG)]),
    (", then ", [("grab task ORBIT_sh0040_anim", PICK_ANIM), ("hand it over for review", PENDING)]),
    (
        " and ",
        [
            ("switch to project NOVA", CHOOSE_PROJECT),
            ("which shots are in there", SHOT_LIST),
            ("take me to sh0030", OPEN_SHOT),
        ],
    ),
    (
        ", then ",
        [
            ("pull up sh0040", OPEN_SHOT),
            ("grab the newest take", LATEST),
            ("is this version approved", STATUS),
        ],
    ),
    (
        " and then ",
        [("open the latest version", LATEST), ("roll it", PLAY), ("read the notes on it", NOTES)],
    ),
    (
        ", then ",
        [
            ("start a review job", SUBMIT),
            ("how's the job going", MONITOR),
            ("show me the failed review job", FAILED),
        ],
    ),
]

_UNSUPPORTED = [
    ("Duplicate the shot", "duplicating is unsupported"),
    ("Email the notes to Dana", "emailing is unsupported"),
    ("Rename the version", "renaming is unsupported"),
    ("Export the shot list", "export is unsupported"),
    ("Mute playback", "no audio controls"),
    ("Pause the playback", "only play exists"),
    ("Loop the preview", "looping is unsupported"),
    ("Scrub to frame 12 of the version", "scrubbing is unsupported"),
    ("Compare the two latest versions", "comparing is unsupported"),
    ("Delete the shot", "deleting is unsupported"),
    ("Copy the frame range to my clipboard", "copying is unsupported"),
    ("Cancel the review job", "cancelling is unsupported"),
    ("Retry the failed review job", "retrying is unsupported"),
    ("Mark the task as done", "done is not a supported status"),
    ("Assign the task to Priya", "assigning is unsupported"),
    ("Tag the latest version as hero", "tagging is unsupported"),
    ("Favorite this version", "favoriting is unsupported"),
    ("Edit the last review note", "editing notes is unsupported"),
    ("Reply to the review note", "replying is unsupported"),
    ("Print the notes", "printing is unsupported"),
    ("Filter the shot list by status", "filtering is unsupported"),
    ("Search the shot list for lighting", "searching is unsupported"),
    ("Download the latest version", "downloading is unsupported"),
    ("Take a screenshot of the preview", "screenshots are unsupported"),
    ("Delete the project", "deleting projects is unsupported"),
    ("Rename the project ORBIT", "renaming is unsupported"),
    ("Lock the shot", "locking is unsupported"),
    ("Schedule the review job for midnight", "scheduling is unsupported"),
    ("Increase the playback speed", "speed control is unsupported"),
    ("Go fullscreen on the preview", "fullscreen is unsupported"),
    ("Subscribe me to the shot", "subscribing is unsupported"),
    ("Set a due date on the task", "due dates are unsupported"),
    ("Clear the job monitor", "clearing is unsupported"),
    ("Post the notes to Slack", "posting externally is unsupported"),
    ("Order a pizza", "off topic"),
]
# Left out on purpose as ambiguous: "Open the job monitor" style requests that only differ from the
# supported look by verb, "Reset the task" (could mean back to in progress), "Approve the task".

_MIXED: list[tuple[str, list[Part]]] = [
    (
        " and then ",
        [s("Take me to sh0040", OPEN_SHOT), r("duplicate the shot", "duplicating is unsupported")],
    ),
    (
        ", then ",
        [r("Rename the latest version", "renaming is unsupported"), s("play it real quick", PLAY)],
    ),
    (
        " and ",
        [
            s("pull up the notes for this take", NOTES),
            r("email them to Dana", "emailing is unsupported"),
        ],
    ),
    (
        ", then ",
        [
            s("fire off a review job", SUBMIT),
            r("cancel it after a minute", "cancelling is unsupported"),
        ],
    ),
    (
        " and then ",
        [
            s("show me the shot list", SHOT_LIST),
            r("export it as a spreadsheet", "export is unsupported"),
        ],
    ),
    (
        ", then ",
        [
            s("set the task to in progress", INPROG),
            r("assign it to Priya", "assigning is unsupported"),
        ],
    ),
]

_ROWS: list[NearRow] = [
    *((0, [s(t, a)]) for t, a in _SINGLE),
    *((0, [s(t, a) for t, a in parts], sep) for sep, parts in _MULTI),
    *((0, [r(t, n)]) for t, n in _UNSUPPORTED),
    *((0, parts, sep) for sep, parts in _MIXED),
]
PARA_HOLDOUT: list[Case] = build_near("ph", PARA_HOLDOUT_GOLD, _ROWS)
