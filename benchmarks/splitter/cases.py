"""Dev cases for the intent splitter experiment.

Contract (see README.md): split(text) -> list[str] | None.
Tiers: 0 one action, 1 two or three, 2 long chains, 3 humanisms, 4 should be None.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

CaseRow = tuple[int, str, list[str] | None] | tuple[int, str, list[str] | None, str]

_ROWS: list[CaseRow] = [
    # ---------------------------------------------------------------- tier 0
    (0, "Open shot sh0040", ["Open shot sh0040"]),
    (0, "Play the selected version", ["Play the selected version"]),
    (0, "Choose project ORBIT", ["Choose project ORBIT"]),
    (0, "Read the notes for the selected version", ["Read the notes for the selected version"]),
    (0, "Add a review note about lighting", ["Add a review note about lighting"]),
    (0, "Submit a review job", ["Submit a review job"]),
    (0, "Check the job monitor", ["Check the job monitor"]),
    (0, "Select task ORBIT_sh0040_anim", ["Select task ORBIT_sh0040_anim"]),
    (0, "Set the task status to pending review", ["Set the task status to pending review"]),
    (0, "Change the task status to in progress", ["Change the task status to in progress"]),
    (
        0,
        "Look at the shot description and frame range",
        ["Look at the shot description and frame range"],
        "'and' joins two objects of one verb",
    ),
    (
        0,
        "Print the shot list",
        ["Print the shot list"],
        "stats plan: was reworded to 'read shot list'",
    ),
    (
        0,
        "Set the status of the newest take to approved",
        ["Set the status of the newest take to approved"],
        "stats plan: was reworded to 'read version status'",
    ),
    (0, "Flag this version for review", ["Flag this version for review"], "stats plan"),
    (0, "Play the trailer", ["Play the trailer"], "stats plan"),
    (0, "Start the task ORBIT_sh0040_anim", ["Start the task ORBIT_sh0040_anim"], "stats plan"),
    (
        0,
        "Bring up the details for sh0040 from the shot list",
        ["Bring up the details for sh0040 from the shot list"],
        "stats plan",
    ),
    (0, "Restore the previous version", ["Restore the previous version"], "stats plan"),
    (0, "Open the latest version", ["Open the latest version"]),
    (0, "Show me the list of shots", ["Show me the list of shots"]),
    (0, "Open the latest version.", ["Open the latest version"], "trailing period trimmed"),
    (0, "play it", ["play it"], "pronoun stays"),
    (0, "Export the notes as a PDF", ["Export the notes as a PDF"]),
    (0, "Delete the last note", ["Delete the last note"]),
    (0, "Archive project ORBIT", ["Archive project ORBIT"]),
    (0, "Sort the shots by frame range", ["Sort the shots by frame range"]),
    # ---------------------------------------------------------------- tier 1
    (1, "Choose project ORBIT and open shot sh0040", ["Choose project ORBIT", "open shot sh0040"]),
    (
        1,
        "Open shot sh0040, then play the selected version",
        ["Open shot sh0040", "play the selected version"],
    ),
    (
        1,
        "Open the latest version and read its notes",
        ["Open the latest version", "read its notes"],
    ),
    (
        1,
        "Pick the ORBIT project and show me its list of shots",
        ["Pick the ORBIT project", "show me its list of shots"],
    ),
    (
        1,
        "Open shot sh0040 and tell me its frame range",
        ["Open shot sh0040", "tell me its frame range"],
    ),
    (
        1,
        "Submit a review job and then check the job monitor",
        ["Submit a review job", "check the job monitor"],
    ),
    (
        1,
        "Make a contact sheet from this version, then play it in the preview",
        ["Make a contact sheet from this version", "play it in the preview"],
        "stats plan",
    ),
    (
        1,
        "Select task ORBIT_sh0040_anim and set the task status to pending review",
        ["Select task ORBIT_sh0040_anim", "set the task status to pending review"],
    ),
    (1, "Select the latest version and play it", ["Select the latest version", "play it"]),
    (
        1,
        "Open sh0040 then read the notes then add a review note about lighting",
        ["Open sh0040", "read the notes", "add a review note about lighting"],
    ),
    (
        1,
        "Open shot sh0040 after that play the selected version",
        ["Open shot sh0040", "play the selected version"],
    ),
    (
        1,
        "Open the latest version also read its notes",
        ["Open the latest version", "read its notes"],
    ),
    (1, "Choose project ORBIT; open shot sh0040", ["Choose project ORBIT", "open shot sh0040"]),
    (1, "Choose project ORBIT. Open shot sh0040.", ["Choose project ORBIT", "Open shot sh0040"]),
    (
        1,
        "Play the selected version, next check the job monitor",
        ["Play the selected version", "check the job monitor"],
    ),
    (
        1,
        "Submit a review job once that's done check the job monitor",
        ["Submit a review job", "check the job monitor"],
    ),
    (
        1,
        "Open sh0040 when that's done play the selected version",
        ["Open sh0040", "play the selected version"],
    ),
    (
        1,
        "Open shot sh0040 and then select task ORBIT_sh0040_anim "
        "and then set the task status to in progress",
        ["Open shot sh0040", "select task ORBIT_sh0040_anim", "set the task status to in progress"],
    ),
    (
        1,
        "Look at the shot description and frame range, then open the latest version",
        ["Look at the shot description and frame range", "open the latest version"],
    ),
    (
        1,
        "Open shot sh0040 and sh0050 then play the selected version",
        ["Open shot sh0040 and sh0050", "play the selected version"],
        "'and sh0050' joins objects",
    ),
    (1, "Print the shot list and play the trailer", ["Print the shot list", "play the trailer"]),
    (1, "Restore the previous version, then play it", ["Restore the previous version", "play it"]),
    (
        1,
        "Flag this version for review and add a review note about lighting",
        ["Flag this version for review", "add a review note about lighting"],
    ),
    (
        1,
        "Start the task ORBIT_sh0040_anim, then set the task status to pending review",
        ["Start the task ORBIT_sh0040_anim", "set the task status to pending review"],
    ),
    (
        1,
        "Bring up the details for sh0040 from the shot list and read the notes",
        ["Bring up the details for sh0040 from the shot list", "read the notes"],
    ),
    (
        1,
        "Set the status of the newest take to approved and then play it",
        ["Set the status of the newest take to approved", "play it"],
    ),
    (
        1,
        "Submit a simulated failing review job and look at the failed review job",
        ["Submit a simulated failing review job", "look at the failed review job"],
    ),
    (
        1,
        "Choose project ORBIT, open shot sh0040, open the latest version",
        ["Choose project ORBIT", "open shot sh0040", "open the latest version"],
    ),
    (1, "Open the shot list then pick sh0040", ["Open the shot list", "pick sh0040"]),
    (
        1,
        "Add a review note about lighting and framing then submit a review job",
        ["Add a review note about lighting and framing", "submit a review job"],
    ),
    (
        1,
        "Play the selected version and read the notes",
        ["Play the selected version", "read the notes"],
    ),
    (
        1,
        "Archive project ORBIT and export the notes",
        ["Archive project ORBIT", "export the notes"],
    ),
    (
        1,
        "Sort the shots by frame range and then open the first one",
        ["Sort the shots by frame range", "open the first one"],
    ),
    (
        1,
        "Select task ORBIT_sh0040_anim then change the task "
        "status to in progress then check the job monitor",
        [
            "Select task ORBIT_sh0040_anim",
            "change the task status to in progress",
            "check the job monitor",
        ],
    ),
    (
        1,
        "Open the latest version\nplay it",
        ["Open the latest version", "play it"],
        "newline separates",
    ),
    (
        1,
        "Check the job monitor and look at the failed review job",
        ["Check the job monitor", "look at the failed review job"],
    ),
    (
        1,
        'Choose project "ORBIT" and open shot "sh0040"',
        ['Choose project "ORBIT"', 'open shot "sh0040"'],
        "balanced quotes at an edge are kept",
    ),
    # ---------------------------------------------------------------- tier 2
    (
        2,
        "Choose project ORBIT, open shot sh0040, open the latest "
        "version, play the selected version, read the notes, "
        "add a review note about lighting, submit a review job, check the job monitor",
        [
            "Choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
            "check the job monitor",
        ],
    ),
    (
        2,
        "1. Choose project ORBIT\n2. Open shot sh0040\n3. Open the "
        "latest version\n4. Play the selected version\n5. Read the notes",
        [
            "Choose project ORBIT",
            "Open shot sh0040",
            "Open the latest version",
            "Play the selected version",
            "Read the notes",
        ],
    ),
    (
        2,
        "- Select task ORBIT_sh0040_anim\n- Set the task status to in progress\n- "
        "Check the job monitor\n- Submit a review job\n- Check the job monitor again",
        [
            "Select task ORBIT_sh0040_anim",
            "Set the task status to in progress",
            "Check the job monitor",
            "Submit a review job",
            "Check the job monitor again",
        ],
    ),
    (
        2,
        "* open shot sh0040 and look at the shot description and frame range\n* play "
        "the selected version\n* read the notes and add a review note about lighting",
        [
            "open shot sh0040",
            "look at the shot description and frame range",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
        ],
    ),
    (
        2,
        "choose project ORBIT and then open shot sh0040 and then "
        "open the latest version and then play the selected version "
        "and then read the notes and then add a review "
        "note about lighting and then submit a review job",
        [
            "choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
        ],
    ),
    (
        2,
        "1) choose project ORBIT 2) open shot sh0040 3) open the latest version 4) play it",
        ["choose project ORBIT", "open shot sh0040", "open the latest version", "play it"],
        "inline list markers",
    ),
    (
        2,
        "Choose project ORBIT, then open shot sh0040; after that "
        "open the latest version. Next, play the selected version "
        "and read the notes, also add a review note about lighting",
        [
            "Choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
        ],
    ),
    (
        2,
        "Pick the ORBIT project and show me its list of shots,"
        " then open shot sh0040 and tell me its frame range, "
        "then open the latest version and play it",
        [
            "Pick the ORBIT project",
            "show me its list of shots",
            "open shot sh0040",
            "tell me its frame range",
            "open the latest version",
            "play it",
        ],
    ),
    (
        2,
        "Select task ORBIT_sh0040_anim, set the task status to "
        "in progress, then set the task status to pending review, "
        "then submit a review job, then check the job monitor, then look at the failed review job",
        [
            "Select task ORBIT_sh0040_anim",
            "set the task status to in progress",
            "set the task status to pending review",
            "submit a review job",
            "check the job monitor",
            "look at the failed review job",
        ],
    ),
    (
        2,
        "open shot sh0040 and play the selected version and "
        "read the notes and add a review note about lighting "
        "and submit a review job and check the job monitor",
        [
            "open shot sh0040",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
            "check the job monitor",
        ],
    ),
    (
        2,
        "Print the shot list, flag this version for review, approve the "
        "take, export the notes, archive project ORBIT, delete the last note",
        [
            "Print the shot list",
            "flag this version for review",
            "approve the take",
            "export the notes",
            "archive project ORBIT",
            "delete the last note",
        ],
        "unsupported actions kept verbatim",
    ),
    (
        2,
        "choose project ORBIT\nopen shot sh0040\nopen the latest version\nplay it\nread the notes",
        [
            "choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play it",
            "read the notes",
        ],
    ),
    (
        2,
        "Open shot sh0040\n\n  Play the selected version\n\nRead the notes",
        ["Open shot sh0040", "Play the selected version", "Read the notes"],
        "blank lines and indentation",
    ),
    (
        2,
        "Open shot sh0040 and sh0050, look at the shot description and frame "
        "range, then read the notes and status of the selected version, "
        "then compare sh0040 and sh0050, then check the job monitor",
        [
            "Open shot sh0040 and sh0050",
            "look at the shot description and frame range",
            "read the notes and status of the selected version",
            "compare sh0040 and sh0050",
            "check the job monitor",
        ],
    ),
    (
        2,
        "Choose project ORBIT once that's done open shot sh0040 when that's "
        "done open the latest version and then play it after that read the notes",
        [
            "Choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play it",
            "read the notes",
        ],
    ),
    (
        2,
        "1. Open shot sh0040.\n2. Play the selected version.\n3. Read the notes.\n4. Add "
        "a review note about lighting.\n5. Submit a review job.\n6. Check the job monitor.",
        [
            "Open shot sh0040",
            "Play the selected version",
            "Read the notes",
            "Add a review note about lighting",
            "Submit a review job",
            "Check the job monitor",
        ],
    ),
    (
        2,
        "Choose project ORBIT, open shot sh0040, look at the shot "
        "description and frame range, open the latest version, "
        "play the selected version, read the notes, add a review "
        "note about lighting, select task ORBIT_sh0040_anim, "
        "set the task status to pending review, submit a review "
        "job, check the job monitor, look at the failed review job",
        [
            "Choose project ORBIT",
            "open shot sh0040",
            "look at the shot description and frame range",
            "open the latest version",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
            "select task ORBIT_sh0040_anim",
            "set the task status to pending review",
            "submit a review job",
            "check the job monitor",
            "look at the failed review job",
        ],
        "12 intents",
    ),
    (
        2,
        "Open the latest version, play it, read its notes,"
        " add a review note about lighting, play it again",
        [
            "Open the latest version",
            "play it",
            "read its notes",
            "add a review note about lighting",
            "play it again",
        ],
    ),
    (
        2,
        "Select the latest version and then play it, then read the notes "
        "and then add a review note about lighting, then submit a review job.",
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
        "- choose project ORBIT and open shot sh0040\n- "
        "play it and read the notes\n- check the job monitor",
        [
            "choose project ORBIT",
            "open shot sh0040",
            "play it",
            "read the notes",
            "check the job monitor",
        ],
    ),
    (
        2,
        "choose project ORBIT and open shot sh0040 and open "
        "the latest version and play it and read the notes "
        "and add a review note about lighting",
        [
            "choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play it",
            "read the notes",
            "add a review note about lighting",
        ],
    ),
    (
        2,
        "Select task ORBIT_sh0040_anim, then start the task "
        "ORBIT_sh0040_anim, then set the task status to pending review, "
        "then submit a review job, then check the job "
        "monitor, then read the notes, then play the trailer",
        [
            "Select task ORBIT_sh0040_anim",
            "start the task ORBIT_sh0040_anim",
            "set the task status to pending review",
            "submit a review job",
            "check the job monitor",
            "read the notes",
            "play the trailer",
        ],
    ),
    (
        2,
        "open shot sh0040; open the latest version; play the selected "
        "version; read the notes; add a review note about lighting; "
        "submit a review job; check the job monitor",
        [
            "open shot sh0040",
            "open the latest version",
            "play the selected version",
            "read the notes",
            "add a review note about lighting",
            "submit a review job",
            "check the job monitor",
        ],
    ),
    (
        2,
        "Choose project ORBIT. Open shot sh0040. Open the latest version. "
        "Play it. Read the notes. Add a review note about lighting. "
        "Submit a review job. Check the job monitor. Look at the failed review job.",
        [
            "Choose project ORBIT",
            "Open shot sh0040",
            "Open the latest version",
            "Play it",
            "Read the notes",
            "Add a review note about lighting",
            "Submit a review job",
            "Check the job monitor",
            "Look at the failed review job",
        ],
    ),
    (
        2,
        "1. choose project ORBIT, open shot sh0040\n2. open the latest version "
        "and play it\n3. read the notes, add a review note about lighting",
        [
            "choose project ORBIT",
            "open shot sh0040",
            "open the latest version",
            "play it",
            "read the notes",
            "add a review note about lighting",
        ],
    ),
    (
        2,
        "Make a contact sheet from this version, then play it in the preview, "
        "then print the shot list, then restore the previous version, then play it",
        [
            "Make a contact sheet from this version",
            "play it in the preview",
            "print the shot list",
            "restore the previous version",
            "play it",
        ],
    ),
    (
        2,
        "Bring up the details for sh0040 from the shot list, open the "
        "latest version, set the status of the newest take to approved, "
        "flag this version for review, add a review note about lighting",
        [
            "Bring up the details for sh0040 from the shot list",
            "open the latest version",
            "set the status of the newest take to approved",
            "flag this version for review",
            "add a review note about lighting",
        ],
    ),
    (
        2,
        "Open sh0040 next play it also read the notes next "
        "submit a review job also check the job monitor",
        [
            "Open sh0040",
            "play it",
            "read the notes",
            "submit a review job",
            "check the job monitor",
        ],
    ),
    (
        2,
        "choose project ORBIT and open shot sh0040 and open "
        "the latest version and play it and read the notes "
        "and add a review note about lighting and submit a review job "
        "and check the job monitor and look at the failed review job",
        [
            "choose project ORBIT",
            "open shot sh0040",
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
        "Open shot sh0040, then open the next shot, then play it, then "
        "read the notes, then open the next shot, then check the job monitor",
        [
            "Open shot sh0040",
            "open the next shot",
            "play it",
            "read the notes",
            "open the next shot",
            "check the job monitor",
        ],
        "'next' inside an intent stays",
    ),
    # ---------------------------------------------------------------- tier 3
    (3, "Please open shot sh0040", ["open shot sh0040"]),
    (3, "Can you open shot sh0040?", ["open shot sh0040"]),
    (3, "Could you play the selected version", ["play the selected version"]),
    (3, "Would you read the notes for me", ["read the notes"]),
    (3, "um open shot sh0040", ["open shot sh0040"]),
    (
        3,
        "uh, choose project ORBIT, um, open shot sh0040",
        ["choose project ORBIT", "open shot sh0040"],
    ),
    (3, "ok so open the latest version and play it", ["open the latest version", "play it"]),
    (
        3,
        "I want you to submit a review job and then check the job monitor",
        ["submit a review job", "check the job monitor"],
    ),
    (
        3,
        "I'd like you to open shot sh0040 and read the notes",
        ["open shot sh0040", "read the notes"],
    ),
    (
        3,
        "I'd like to look at the shot description and frame range",
        ["look at the shot description and frame range"],
    ),
    (3, "Go ahead and play the selected version", ["play the selected version"]),
    (3, "Let's open shot sh0040 and play it", ["open shot sh0040", "play it"]),
    (3, "Open shot sh0040 real quick", ["Open shot sh0040"]),
    (3, "Play it for me", ["Play it"]),
    (
        3,
        "Could you please open the latest version for me and then read its notes?",
        ["open the latest version", "read its notes"],
    ),
    (
        3,
        "Please, can you choose project ORBIT, and then could "
        "you open shot sh0040, and then could you play it",
        ["choose project ORBIT", "open shot sh0040", "play it"],
    ),
    (
        3,
        "um ok so go ahead and select task ORBIT_sh0040_anim real quick",
        ["select task ORBIT_sh0040_anim"],
        "stacked filler",
    ),
    (
        3,
        "OPEN SHOT sh0040 AND PLAY IT",
        ["OPEN SHOT sh0040", "PLAY IT"],
        "casing preserved; joiners match case-insensitively",
    ),
    (
        3,
        "Open shot sh0040 please, then play the selected version please",
        ["Open shot sh0040", "play the selected version"],
    ),
    (
        3,
        "Would you please add a review note about lighting for me",
        ["add a review note about lighting"],
    ),
    (
        3,
        "so, um, check the job monitor, uh, and then look at the failed review job",
        ["check the job monitor", "look at the failed review job"],
    ),
    (
        3,
        "Play it for me in the preview real quick",
        ["Play it for me in the preview"],
        "filler in the middle stays",
    ),
    (3, "can you open shot sh0040 and could you play it", ["open shot sh0040", "play it"]),
    (3, "I'd like you to go ahead and open the latest version", ["open the latest version"]),
    (
        3,
        "ok let's choose project ORBIT then let's open shot sh0040",
        ["choose project ORBIT", "open shot sh0040"],
    ),
    (
        3,
        "Open shot sh0040, actually open shot sh0050",
        ["open shot sh0050"],
        "retraction: replacement has a verb",
    ),
    (
        3,
        "Open shot sh0040, actually sh0050",
        ["Open shot sh0050"],
        "verbless correction swaps the identifier",
    ),
    (3, "Don't open shot sh0040, open shot sh0050 instead", ["open shot sh0050"]),
    (3, "Don't play it, check the job monitor instead", ["check the job monitor"]),
    (3, "Open shot sh0040, no wait, open shot sh0050", ["open shot sh0050"]),
    (
        3,
        "Select task ORBIT_sh0040_anim, sorry, I mean ORBIT_sh0050_anim",
        ["Select task ORBIT_sh0050_anim"],
    ),
    (
        3,
        "Set the task status to in progress, no wait, pending review",
        ["Set the task status to pending review"],
        "verbless correction swaps the status",
    ),
    (3, "Open the latest version, I mean play the latest version", ["play the latest version"]),
    (
        3,
        "Add a review note about lighting, forget that, submit a review job",
        ["submit a review job"],
    ),
    (
        3,
        "Open shot sh0040 and play it, never mind that",
        ["Open shot sh0040"],
        "only the previous intent is dropped",
    ),
    (
        3,
        "Choose project ORBIT, open shot sh0040, scratch that, open shot sh0050",
        ["Choose project ORBIT", "open shot sh0050"],
    ),
    (
        3,
        "Open shot sh0040, play it, scratch that, check the job monitor",
        ["Open shot sh0040", "check the job monitor"],
    ),
    (
        3,
        "Choose project ORBIT, open shot sh0040, no wait, sh0050, then play the selected version",
        ["Choose project ORBIT", "open shot sh0050", "play the selected version"],
    ),
    (
        3,
        "Submit a review job, actually submit a simulated "
        "failing review job, then check the job monitor",
        ["submit a simulated failing review job", "check the job monitor"],
    ),
    (3, "Please open shot sh0040, actually could you open sh0050", ["open sh0050"]),
    (
        3,
        "Open shot sh0040 and play it, no wait, read the notes",
        ["Open shot sh0040", "read the notes"],
    ),
    (
        3,
        "Play the selected version, scratch that",
        [],
        "everything retracted -> empty list, not None",
    ),
    (
        3,
        "Read the notes, I mean, add a review note about lighting",
        ["add a review note about lighting"],
    ),
    (
        3,
        "Open sh0040 and I actually want to play it",
        ["Open sh0040", "I actually want to play it"],
        "'actually' as emphasis is not a retraction",
    ),
    (
        3,
        "Play the version that actually has the notes",
        ["Play the version that actually has the notes"],
        "emphasis",
    ),
    (
        3,
        "Please look at the shot description and frame range",
        ["look at the shot description and frame range"],
    ),
    (3, "Open sh0040 and sh0050", ["Open sh0040 and sh0050"], "'and' joins objects"),
    (
        3,
        "Add a review note about lighting and animation",
        ["Add a review note about lighting and animation"],
    ),
    (
        3,
        "Compare sh0040 and sh0050 and then play the selected version",
        ["Compare sh0040 and sh0050", "play the selected version"],
    ),
    (
        3,
        "Read the notes and status of the selected version, then play it",
        ["Read the notes and status of the selected version", "play it"],
    ),
    (
        3,
        "Please open shot sh0040 and sh0050 and then play it",
        ["open shot sh0040 and sh0050", "play it"],
    ),
    (3, "Open the next shot then play it", ["Open the next shot", "play it"]),
    (3, "Play it, then play it again", ["Play it", "play it again"]),
    (
        3,
        "Can you set the status of the newest take to approved real quick?",
        ["set the status of the newest take to approved"],
    ),
    (
        3,
        "Don't print the shot list, bring up the details for sh0040 from the shot list instead",
        ["bring up the details for sh0040 from the shot list"],
    ),
    # ---------------------------------------------------------------- tier 4
    (4, "Open the shot or maybe the version, not sure", None),
    (4, "Do the thing from before", None),
    (4, "Same as last time", None),
    (4, "Do the usual", None),
    (4, "Open that one", None),
    (4, "Either play it or read the notes, whichever", None),
    (
        4,
        "Open shot sh0040, actually don't, actually do, actually don't",
        None,
        "contradicting corrections",
    ),
    (4, "Open shot sh0040 but also not sh0040", None),
    (4, "", None, "nothing to split"),
    (4, "um uh ok so", None, "filler only"),
    (4, "Make it better", None),
    (4, "Fix it", None),
    (4, "Maybe open sh0040 or sh0050, whichever is better", None),
    (4, "Open the thing, you know, the one with the lighting", None),
    (4, "Do it again but different", None),
    (4, "Open shot sh0040 or play the selected version, I can't decide", None),
    (4, "Scratch that, no don't scratch that, no scratch that, actually keep it", None),
    (4, "Something with the notes, maybe", None),
    (4, "Pick one of the shots at random or maybe not", None),
    (4, "Whatever you think is best", None),
]


@dataclass(frozen=True)
class Case:
    """One splitter request and the intents expected from it."""
    id: str
    tier: int
    text: str
    expected: list[str] | None
    note: str = ""


def build(prefix: str, rows: Sequence[CaseRow]) -> list[Case]:
    """rows: (tier, text, expected[, note]); ids are prefix + tier + running number."""
    counts: dict[int, int] = {}
    out: list[Case] = []

    for row in rows:
        tier, text, expected = row[0], row[1], row[2]
        note = row[3] if len(row) > 3 else ""
        counts[tier] = counts.get(tier, 0) + 1
        out.append(Case(f"{prefix}{tier}_{counts[tier]:03d}", tier, text, expected, note))

    return out


# Stays here because it needs Case and build at import.
CASES = build("d", _ROWS)  # colint: ignore[STY-004]
