"""Hand-written simplification gold for the dev intents (see "Simplification contract" in
README.md).

GOLD maps every distinct expected intent string in cases.py to a Simple record. Intents that
occur only in the holdout are in simplify_gold_holdout.py (do not read that file while building).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict


class Simplified(TypedDict):
    verb: str
    object: str
    value: str
    ids: list[str]


@dataclass(frozen=True)
class Simple:
    verb: str
    object: str = ""
    value: str = ""
    ids: tuple[str, ...] = ()

    def as_dict(self) -> Simplified:
        return {
            "verb": self.verb,
            "object": self.object,
            "value": self.value,
            "ids": list(self.ids),
        }


def _g(
    table: dict[str, Simple],
    key: str,
    verb: str,
    obj: str = "",
    value: str = "",
    ids: tuple[str, ...] = (),
) -> None:
    if key in table:
        raise ValueError(f"Duplicate gold label for {key!r}.")
    table[key] = Simple(verb, obj, value, ids)


GOLD: dict[str, Simple] = {}


def g(
    key: str, verb: str, obj: str = "", value: str = "", ids: tuple[str, ...] | list[str] = ()
) -> None:
    _g(GOLD, key, verb, obj, value, tuple(ids))


g("Open shot sh0040", "open", "shot sh0040", ids=["sh0040"])
g("Play the selected version", "play", "selected version")
g("Choose project ORBIT", "choose", "project ORBIT", ids=["ORBIT"])
g("Read the notes for the selected version", "read", "notes for the selected version")
g("Add a review note about lighting", "add", "review note about lighting")
g("Submit a review job", "submit", "review job")
g("Check the job monitor", "check", "job monitor")
g("Select task ORBIT_sh0040_anim", "select", "task ORBIT_sh0040_anim", ids=["ORBIT_sh0040_anim"])
g("Set the task status to pending review", "set", "task status", "pending review")
g("Change the task status to in progress", "change", "task status", "in progress")
g("Look at the shot description and frame range", "look at", "shot description and frame range")
g("Print the shot list", "print", "shot list")
g("Set the status of the newest take to approved", "set", "status of the newest take", "approved")
g("Flag this version for review", "flag", "version for review")
g("Play the trailer", "play", "trailer")
g("Start the task ORBIT_sh0040_anim", "start", "task ORBIT_sh0040_anim", ids=["ORBIT_sh0040_anim"])
g(
    "Bring up the details for sh0040 from the shot list",
    "bring up",
    "details for sh0040 from the shot list",
    ids=["sh0040"],
)
g("Restore the previous version", "restore", "previous version")
g("Open the latest version", "open", "latest version")
g("Show me the list of shots", "show", "list of shots")
g("play it", "play", "it")
g("Export the notes as a PDF", "export", "notes as a PDF", ids=["PDF"])
g("Delete the last note", "delete", "last note")
g("Archive project ORBIT", "archive", "project ORBIT", ids=["ORBIT"])
g("Sort the shots by frame range", "sort", "shots by frame range")
g("open shot sh0040", "open", "shot sh0040", ids=["sh0040"])
g("play the selected version", "play", "selected version")
g("read its notes", "read", "notes")
g("Pick the ORBIT project", "pick", "ORBIT project", ids=["ORBIT"])
g("show me its list of shots", "show", "list of shots")
g("tell me its frame range", "tell", "frame range")
g("check the job monitor", "check", "job monitor")
g("Make a contact sheet from this version", "make", "contact sheet from this version")
g("play it in the preview", "play", "it in the preview")
g("set the task status to pending review", "set", "task status", "pending review")
g("Select the latest version", "select", "latest version")
g("Open sh0040", "open", "sh0040", ids=["sh0040"])
g("read the notes", "read", "notes")
g("add a review note about lighting", "add", "review note about lighting")
g("select task ORBIT_sh0040_anim", "select", "task ORBIT_sh0040_anim", ids=["ORBIT_sh0040_anim"])
g("set the task status to in progress", "set", "task status", "in progress")
g("open the latest version", "open", "latest version")
g("Open shot sh0040 and sh0050", "open", "shot sh0040 and sh0050", ids=["sh0040", "sh0050"])
g("play the trailer", "play", "trailer")
g("Submit a simulated failing review job", "submit", "simulated failing review job")
g("look at the failed review job", "look at", "failed review job")
g("Open the shot list", "open", "shot list")
g("pick sh0040", "pick", "sh0040", ids=["sh0040"])
g("Add a review note about lighting and framing", "add", "review note about lighting and framing")
g("submit a review job", "submit", "review job")
g("export the notes", "export", "notes")
g("open the first one", "open", "first one")
g("change the task status to in progress", "change", "task status", "in progress")
g('Choose project "ORBIT"', "choose", 'project "ORBIT"', ids=['"ORBIT"'])
g('open shot "sh0040"', "open", 'shot "sh0040"', ids=['"sh0040"'])
g("Read the notes", "read", "notes")
g("Set the task status to in progress", "set", "task status", "in progress")
g("Check the job monitor again", "check", "job monitor")
g("look at the shot description and frame range", "look at", "shot description and frame range")
g("choose project ORBIT", "choose", "project ORBIT", ids=["ORBIT"])
g("flag this version for review", "flag", "version for review")
g("approve the take", "approve", "take")
g("archive project ORBIT", "archive", "project ORBIT", ids=["ORBIT"])
g("delete the last note", "delete", "last note")
g(
    "read the notes and status of the selected version",
    "read",
    "notes and status of the selected version",
)
g("compare sh0040 and sh0050", "compare", "sh0040 and sh0050", ids=["sh0040", "sh0050"])
g("play it again", "play", "it")
g("start the task ORBIT_sh0040_anim", "start", "task ORBIT_sh0040_anim", ids=["ORBIT_sh0040_anim"])
g("Play it", "play", "it")
g("Look at the failed review job", "look at", "failed review job")
g("print the shot list", "print", "shot list")
g("restore the previous version", "restore", "previous version")
g("set the status of the newest take to approved", "set", "status of the newest take", "approved")
g("open the next shot", "open", "next shot")
g("OPEN SHOT sh0040", "open", "shot sh0040", ids=["sh0040"])
g("PLAY IT", "play", "it")
g("Play it for me in the preview", "play", "it in the preview")
g("open shot sh0050", "open", "shot sh0050", ids=["sh0050"])
g("Open shot sh0050", "open", "shot sh0050", ids=["sh0050"])
g("Select task ORBIT_sh0050_anim", "select", "task ORBIT_sh0050_anim", ids=["ORBIT_sh0050_anim"])
g("play the latest version", "play", "latest version")
g("submit a simulated failing review job", "submit", "simulated failing review job")
g("open sh0050", "open", "sh0050", ids=["sh0050"])
g("I actually want to play it", "play", "it")
g("Play the version that actually has the notes", "play", "version that actually has the notes")
g("Open sh0040 and sh0050", "open", "sh0040 and sh0050", ids=["sh0040", "sh0050"])
g(
    "Add a review note about lighting and animation",
    "add",
    "review note about lighting and animation",
)
g("Compare sh0040 and sh0050", "compare", "sh0040 and sh0050", ids=["sh0040", "sh0050"])
g(
    "Read the notes and status of the selected version",
    "read",
    "notes and status of the selected version",
)
g("open shot sh0040 and sh0050", "open", "shot sh0040 and sh0050", ids=["sh0040", "sh0050"])
g("Open the next shot", "open", "next shot")
g(
    "bring up the details for sh0040 from the shot list",
    "bring up",
    "details for sh0040 from the shot list",
    ids=["sh0040"],
)
