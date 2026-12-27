# Do not read this file while building a splitter.
"""Holdout cases: same contract as cases.py, different phrasing styles."""

from __future__ import annotations

from .cases import Case, CaseRow, build

_ROWS: list[CaseRow] = [
    # tier 0
    (0, "Display the shot list", ["Display the shot list"]),
    (0, "Select the latest version", ["Select the latest version"]),
    (0, "Check the notes for sh0100", ["Check the notes for sh0100"]),
    (0, "Choose the NOVA project", ["Choose the NOVA project"]),
    (0, "Start playback of the selected version", ["Start playback of the selected version"]),
    (0, "Mark the task ORBIT_sh0050_light as done", ["Mark the task ORBIT_sh0050_light as done"]),
    (0, "Compare version v002 with v003", ["Compare version v002 with v003"]),
    (0, "Set the task status to in progress", ["Set the task status to in progress"]),
    (0, "What's the frame range of sh0010?", ["What's the frame range of sh0010"]),
    # tier 1
    (
        1,
        "Choose the NOVA project; open shot sh0010",
        ["Choose the NOVA project", "open shot sh0010"],
    ),
    (
        1,
        "Open shot sh0010, also play the selected version",
        ["Open shot sh0010", "play the selected version"],
    ),
    (
        1,
        "Select the latest version. Next, read the notes.",
        ["Select the latest version", "read the notes"],
    ),
    (
        1,
        "Submit a review job; once that's done, check the job monitor",
        ["Submit a review job", "check the job monitor"],
    ),
    (
        1,
        "Open shot sh0100 and then look at the shot description and frame range",
        ["Open shot sh0100", "look at the shot description and frame range"],
    ),
    (
        1,
        "Play the selected version, when that's done add a review note about lighting",
        ["Play the selected version", "add a review note about lighting"],
    ),
    (
        1,
        "Select task NOVA_sh0010_comp, then set the task status to in progress",
        ["Select task NOVA_sh0010_comp", "set the task status to in progress"],
    ),
    (
        1,
        "Open shot sh0010 after that open the latest version after that play it",
        ["Open shot sh0010", "open the latest version", "play it"],
    ),
    (1, "Export the notes and archive project NOVA", ["Export the notes", "archive project NOVA"]),
    (
        1,
        "Delete the last note, then add a review note about lighting",
        ["Delete the last note", "add a review note about lighting"],
    ),
    (1, "Open the latest version\nPlay it", ["Open the latest version", "Play it"]),
    (
        1,
        "Choose project NOVA, open shot sh0010 and open the latest version",
        ["Choose project NOVA", "open shot sh0010", "open the latest version"],
    ),
    (1, "Restore the previous version also play it", ["Restore the previous version", "play it"]),
    (
        1,
        "Print the shot list then flag this version for review",
        ["Print the shot list", "flag this version for review"],
    ),
    (
        1,
        "Open shot sh0010 and sh0100; then play the selected version",
        ["Open shot sh0010 and sh0100", "play the selected version"],
    ),
    (
        1,
        "Look at the shot description. Then look at the frame range.",
        ["Look at the shot description", "look at the frame range"],
    ),
    # tier 2
    (
        2,
        "1) Choose project NOVA\n2) Open shot sh0010\n3) Open the latest "
        "version\n4) Play it\n5) Read the notes\n6) Submit a review job",
        [
            "Choose project NOVA",
            "Open shot sh0010",
            "Open the latest version",
            "Play it",
            "Read the notes",
            "Submit a review job",
        ],
    ),
    (
        2,
        "* choose project NOVA\n* open shot sh0100\n* look at the shot "
        "description and frame range\n* open the latest version\n* play it",
        [
            "choose project NOVA",
            "open shot sh0100",
            "look at the shot description and frame range",
            "open the latest version",
            "play it",
        ],
    ),
    (
        2,
        "Choose project NOVA; open shot sh0010; open the latest version; play it; "
        "read the notes; add a review note about lighting; check the job monitor",
        [
            "Choose project NOVA",
            "open shot sh0010",
            "open the latest version",
            "play it",
            "read the notes",
            "add a review note about lighting",
            "check the job monitor",
        ],
    ),
    (
        2,
        "Open shot sh0010. Look at the shot description and frame range. "
        "Select task NOVA_sh0010_comp. Set the task status to in progress. "
        "Submit a review job. Check the job monitor.",
        [
            "Open shot sh0010",
            "Look at the shot description and frame range",
            "Select task NOVA_sh0010_comp",
            "Set the task status to in progress",
            "Submit a review job",
            "Check the job monitor",
        ],
    ),
    (
        2,
        "open shot sh0010 and then play it and then read the notes "
        "and then delete the last note and then export the notes "
        "and then archive project NOVA and then restore the previous version",
        [
            "open shot sh0010",
            "play it",
            "read the notes",
            "delete the last note",
            "export the notes",
            "archive project NOVA",
            "restore the previous version",
        ],
    ),
    (
        2,
        "Choose project NOVA, next open shot sh0010, next open the latest version,"
        " next play it, also read the notes, also add a review note about lighting",
        [
            "Choose project NOVA",
            "open shot sh0010",
            "open the latest version",
            "play it",
            "read the notes",
            "add a review note about lighting",
        ],
    ),
    (
        2,
        "  - open shot sh0010\n  - play it\n  - read the notes\n  "
        "- add a review note about lighting\n  - submit a review job",
        [
            "open shot sh0010",
            "play it",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
        ],
        "indented bullets",
    ),
    (
        2,
        "Choose the NOVA project once that's done open shot sh0100 once "
        "that's done open the latest version when that's done play it",
        ["Choose the NOVA project", "open shot sh0100", "open the latest version", "play it"],
    ),
    (
        2,
        "1. Choose project NOVA and open shot sh0010\n2. Select task NOVA_sh0010_comp and set "
        "the task status to pending review\n3. Submit a review job and check the job monitor",
        [
            "Choose project NOVA",
            "open shot sh0010",
            "Select task NOVA_sh0010_comp",
            "set the task status to pending review",
            "Submit a review job",
            "check the job monitor",
        ],
    ),
    (
        2,
        "Open the latest version, then play it, then sort the shots by "
        "frame range, then print the shot list, then play the trailer, "
        "then make a contact sheet from this version, then "
        "check the job monitor, then submit a review job",
        [
            "Open the latest version",
            "play it",
            "sort the shots by frame range",
            "print the shot list",
            "play the trailer",
            "make a contact sheet from this version",
            "check the job monitor",
            "submit a review job",
        ],
    ),
    (
        2,
        "Open shot sh0010 and sh0100 and sh0200, compare sh0010 and sh0100,"
        " then look at the shot description and frame range, then play it",
        [
            "Open shot sh0010 and sh0100 and sh0200",
            "compare sh0010 and sh0100",
            "look at the shot description and frame range",
            "play it",
        ],
    ),
    (
        2,
        "open the latest version\nplay it\nread the notes\nadd a review note about "
        "lighting\nsubmit a review job\ncheck the job monitor\nlook at the failed review job",
        [
            "open the latest version",
            "play it",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
            "check the job monitor",
            "look at the failed review job",
        ],
    ),
    (
        2,
        "Select the latest version after that play it. Also read the notes. Next,"
        " add a review note about lighting; once that's done, submit a review job.",
        [
            "Select the latest version",
            "play it",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
        ],
    ),
    (
        2,
        "Start the task NOVA_sh0010_comp, set the task status to in progress, "
        "set the task status to pending review, flag this version for review, "
        "approve the take, submit a review job",
        [
            "Start the task NOVA_sh0010_comp",
            "set the task status to in progress",
            "set the task status to pending review",
            "flag this version for review",
            "approve the take",
            "submit a review job",
        ],
    ),
    # tier 3
    (3, "Go ahead and open shot sh0010 real quick", ["open shot sh0010"]),
    (3, "I'd like you to choose the NOVA project for me", ["choose the NOVA project"]),
    (
        3,
        "Let's check the job monitor and then let's look at the failed review job",
        ["check the job monitor", "look at the failed review job"],
    ),
    (3, "Would you open shot sh0010", ["open shot sh0010"]),
    (3, "uh um ok play the selected version", ["play the selected version"]),
    (3, "Open shot sh0010; sorry, I mean sh0100", ["Open shot sh0100"]),
    (
        3,
        "Select task NOVA_sh0010_comp; never mind that; select task NOVA_sh0010_anim",
        ["select task NOVA_sh0010_anim"],
    ),
    (3, "Open shot sh0010, play it, forget that", ["Open shot sh0010"]),
    (3, "Don't submit a review job, check the job monitor instead", ["check the job monitor"]),
    (3, "Open shot sh0010. Actually, open shot sh0100.", ["open shot sh0100"]),
    (
        3,
        "Set the task status to pending review; I mean in progress",
        ["Set the task status to in progress"],
    ),
    (3, "Choose project NOVA, then no wait, choose project ORBIT", ["choose project ORBIT"]),
    (
        3,
        "Read the notes. I mean add a review note about lighting.",
        ["add a review note about lighting"],
    ),
    (
        3,
        "Play it, and I actually want you to read the notes",
        ["Play it", "I actually want you to read the notes"],
        "emphasis",
    ),
    (3, "Open shot sh0010, never mind that", [], "everything retracted -> empty list"),
    (
        3,
        "PLAY THE SELECTED VERSION, THEN CHECK THE JOB MONITOR",
        ["PLAY THE SELECTED VERSION", "CHECK THE JOB MONITOR"],
    ),
    (
        3,
        "Open the latest version. Play it. Pause it.",
        ["Open the latest version", "Play it", "Pause it"],
    ),
    (
        3,
        "Check the status and notes of the latest version",
        ["Check the status and notes of the latest version"],
    ),
    (3, "Compare sh0010 and sh0100 and sh0200", ["Compare sh0010 and sh0100 and sh0200"]),
    (
        3,
        "Set the status and priority of the task to approved",
        ["Set the status and priority of the task to approved"],
    ),
    (
        3,
        "um, let's go ahead and open shot sh0010 and then, uh, play it",
        ["open shot sh0010", "play it"],
    ),
    (
        3,
        "Could you open the latest version and could you play it for me?",
        ["open the latest version", "play it"],
    ),
    (3, "real quick, open sh0010", ["open sh0010"]),
    (3, "Open sh0010 then open the next shot", ["Open sh0010", "open the next shot"]),
    (
        3,
        "Don't delete the last note, add a review note about lighting instead",
        ["add a review note about lighting"],
    ),
    (
        3,
        "Choose project NOVA, open shot sh0010, forget that, open "
        "shot sh0100, play it, scratch that, check the job monitor",
        ["Choose project NOVA", "open shot sh0100", "check the job monitor"],
    ),
    (
        3,
        "Select task NOVA_sh0010_comp, actually NOVA_sh0010_anim,"
        " then set the task status to in progress",
        ["Select task NOVA_sh0010_anim", "set the task status to in progress"],
    ),
    (
        3,
        "Play the selected version, I mean, read the notes,"
        " and then please add a review note about lighting",
        ["read the notes", "add a review note about lighting"],
    ),
    # tier 4
    (4, "Show me something useful", None),
    (4, "Open sh0010 or sh0100, either is fine", None),
    (4, "Play the thing", None),
    (4, "Redo the last one", None),
    (4, "Pick whichever", None),
    (4, "Maybe read the notes, maybe add one", None),
    (4, "Open shot sh0010 and don't open shot sh0010", None),
    (4, "Do what I did yesterday", None),
    (4, "It", None),
    (4, "   ", None, "whitespace only"),
    (4, "Open it or play it, I'm not sure which", None),
    (
        4,
        "Open shot sh0010, no wait, don't, no wait, do, no wait, don't",
        None,
        "contradicting corrections",
    ),
]

HOLDOUT: list[Case] = build("h", _ROWS)
