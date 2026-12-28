# Do not read this file while building a simplifier.
"""Simplification gold for the intents that occur only in the holdout cases."""

from __future__ import annotations

from .simplify_gold import Simple

HOLDOUT_GOLD: dict[str, Simple] = {}


def g(
    key: str, verb: str, obj: str = "", value: str = "", ids: tuple[str, ...] | list[str] = ()
) -> None:
    if key in HOLDOUT_GOLD:
        raise ValueError(f"Duplicate holdout gold label for {key!r}.")
    HOLDOUT_GOLD[key] = Simple(verb, obj, value, tuple(ids))


g("Display the shot list", "display", "shot list")
g("Check the notes for sh0100", "check", "notes for sh0100", ids=["sh0100"])
g("Choose the NOVA project", "choose", "NOVA project", ids=["NOVA"])
g("Start playback of the selected version", "start", "playback of the selected version")
g(
    "Mark the task ORBIT_sh0050_light as done",
    "mark",
    "task ORBIT_sh0050_light",
    "done",
    ids=["ORBIT_sh0050_light"],
)
g("Compare version v002 with v003", "compare", "version v002 with v003", ids=["v002", "v003"])
g("What's the frame range of sh0010", "what's", "frame range of sh0010", ids=["sh0010"])
g("open shot sh0010", "open", "shot sh0010", ids=["sh0010"])
g("Open shot sh0010", "open", "shot sh0010", ids=["sh0010"])
g("Open shot sh0100", "open", "shot sh0100", ids=["sh0100"])
g("Select task NOVA_sh0010_comp", "select", "task NOVA_sh0010_comp", ids=["NOVA_sh0010_comp"])
g("Export the notes", "export", "notes")
g("archive project NOVA", "archive", "project NOVA", ids=["NOVA"])
g("Choose project NOVA", "choose", "project NOVA", ids=["NOVA"])
g("Open shot sh0010 and sh0100", "open", "shot sh0010 and sh0100", ids=["sh0010", "sh0100"])
g("Look at the shot description", "look at", "shot description")
g("look at the frame range", "look at", "frame range")
g("choose project NOVA", "choose", "project NOVA", ids=["NOVA"])
g("open shot sh0100", "open", "shot sh0100", ids=["sh0100"])
g("sort the shots by frame range", "sort", "shots by frame range")
g("make a contact sheet from this version", "make", "contact sheet from this version")
g(
    "Open shot sh0010 and sh0100 and sh0200",
    "open",
    "shot sh0010 and sh0100 and sh0200",
    ids=["sh0010", "sh0100", "sh0200"],
)
g("compare sh0010 and sh0100", "compare", "sh0010 and sh0100", ids=["sh0010", "sh0100"])
g("Start the task NOVA_sh0010_comp", "start", "task NOVA_sh0010_comp", ids=["NOVA_sh0010_comp"])
g("choose the NOVA project", "choose", "NOVA project", ids=["NOVA"])
g("select task NOVA_sh0010_anim", "select", "task NOVA_sh0010_anim", ids=["NOVA_sh0010_anim"])
g("I actually want you to read the notes", "read", "notes")
g("PLAY THE SELECTED VERSION", "play", "selected version")
g("CHECK THE JOB MONITOR", "check", "job monitor")
g("Pause it", "pause", "it")
g(
    "Check the status and notes of the latest version",
    "check",
    "status and notes of the latest version",
)
g(
    "Compare sh0010 and sh0100 and sh0200",
    "compare",
    "sh0010 and sh0100 and sh0200",
    ids=["sh0010", "sh0100", "sh0200"],
)
g(
    "Set the status and priority of the task to approved",
    "set",
    "status and priority of the task",
    "approved",
)
g("open sh0010", "open", "sh0010", ids=["sh0010"])
g("Open sh0010", "open", "sh0010", ids=["sh0010"])
g("Select task NOVA_sh0010_anim", "select", "task NOVA_sh0010_anim", ids=["NOVA_sh0010_anim"])
