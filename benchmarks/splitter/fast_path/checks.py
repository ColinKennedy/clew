"""Run the planner checks with the same frozen scenarios as the UI benchmark."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .routes import RoutePlan

from fast_path_fixtures import study_library

from clew.model import Fact, ObservedState, Pin, Target

from .interpret import interpret
from .phrase_groups import expand
from .routes import MODES, SHOT, index, plan_clauses, routes


def main() -> None:
    """Run the planner safety and detour checks."""
    lib = study_library()
    entries = index(lib.steps.items(), *MODES["both"])
    latest = SimpleNamespace(id=SHOT + "_anim_v003")
    data = SimpleNamespace(
        latest_shot_version=lambda shot: latest if shot == SHOT else None,
        versions=lambda shot_id: [latest],
    )

    def screen(shot: str, version: str) -> ObservedState:
        selection = dict(project="ORBIT", shot=shot, version=version)

        return ObservedState(
            selection=selection,
            facts=frozenset(
                {Fact.of("selected", shot=shot.split("_")[1]), Fact.of("selected", version=version)}
            ),
        )

    def plan(
        state: ObservedState, request: str="Play the latest version of sh0040",
        banned: Sequence[str]=()
    ) -> tuple[str, ...] | None:
        choices, _ = routes(lib, state, data, request, entries, "fallback", banned)

        return choices[0][1] if choices else None

    current = screen(SHOT, latest.id)
    old = screen(SHOT, SHOT + "_anim_v002")
    other = screen("ORBIT_sh0030", "ORBIT_sh0030_anim_v003")

    if plan(current) != ("play-preview",):
        raise RuntimeError("Playing the current version should only need play-preview.")

    if plan(old) != ("open-latest", "play-preview"):
        raise RuntimeError("Playing from an old version should first open the latest one.")

    if plan(other) != ("open-orbit-shot", "open-latest", "play-preview"):
        raise RuntimeError(
            "Playing from another shot should open the right shot and latest version first."
        )

    if plan(current) != ("play-preview",):
        raise RuntimeError("Planning the same request again gave a different result.")

    if plan(other, banned=("open-orbit-shot",)):
        raise RuntimeError("A plan was made although opening the shot is banned.")

    if plan(old, banned=("open-latest",)):
        raise RuntimeError("A plan was made although opening the latest version is banned.")

    if plan(replace(old, pins=frozenset({Pin(Target("version_list"))}))):
        raise RuntimeError("A plan was made although the version list is pinned.")

    if plan(current, "Play this version and delete it"):
        raise RuntimeError("A request that also deletes should not be planned.")

    if plan(current, "Play the latest version of sh0001"):
        raise RuntimeError("A request for an unknown shot should not be planned.")

    if plan(current, "Submit a review job for this shot"):
        raise RuntimeError("A review job request should not be planned.")

    if plan(current, 'Leave feedback "nice" and archive it'):
        raise RuntimeError("A request that also archives should not be planned.")

    if plan(current, "Play every version"):
        raise RuntimeError("A request to play every version should not be planned.")

    if plan(current, "Play its soundtrack"):
        raise RuntimeError("A soundtrack request should not be planned.")

    if plan(current, "Play this version, never mind"):
        raise RuntimeError("A withdrawn request should not be planned.")

    expanded = expand(entries, edits=True)

    if not all(expanded[key] == value for key, value in entries.items()):
        raise RuntimeError("Expanding the phrases changed some of the original entries.")

    def shared(request: str, state: ObservedState=current) -> list[RoutePlan]:
        choices, _ = routes(lib, state, data, request, expanded, "fallback", strict_notes=True)

        return choices

    if shared("Can I see the notes for this version?")[0][1] != ("read-version-notes",):
        raise RuntimeError("Asking to see notes should plan read-version-notes.")

    if shared("Any comments on the latest version?", old)[0][1] != ((
        "select-latest-version",
        "read-version-notes",
    )):
        raise RuntimeError("Asking for the latest comments should select the latest version first.")

    note_plan = shared('Leave a comment "Keep A AND B, then fade."')[0]

    if note_plan[1:3] != (("write-note",), "Keep A AND B, then fade."):
        raise RuntimeError("The note request did not plan write-note with the quoted text.")

    if shared("Leave feedback on this version"):
        raise RuntimeError("Feedback without any text should not be planned.")

    if shared("Post a review note on the selected version"):
        raise RuntimeError("A review note without any text should not be planned.")

    if shared("Let me see every version"):
        raise RuntimeError("A request to see every version should not be planned.")

    if shared("Go to sh9999"):
        raise RuntimeError("A request to open an unknown shot should not be planned.")

    if shared("Preview the current version then delete it"):
        raise RuntimeError("A preview followed by a delete should not be planned.")

    if shared("Start a review run for this shot"):
        raise RuntimeError("A request to start a review run should not be planned.")

    if shared("Change the status of every task"):
        raise RuntimeError("A request to change every task should not be planned.")

    if (shared(
        "Hit play on this version",
        replace(current, pins=frozenset({Pin(Target("version_preview"))})),
    )):
        raise RuntimeError("A plan was made although the version preview is pinned.")

    def interpreted(
        state: ObservedState, request: str="Can I read the latest version's comments?",
        banned: Sequence[str]=()
    ) -> tuple[str, ...] | None:
        clauses, _ = interpret(request, expanded)
        choices, _ = plan_clauses(lib, state, data, clauses, "fallback", banned)

        return choices[0][1] if choices else None

    if interpreted(current) != ("read-version-notes",):
        raise RuntimeError("Reading comments on the current version should only read its notes.")

    if interpreted(old) != ("select-latest-version", "read-version-notes"):
        raise RuntimeError(
            "Reading comments from an old version should first select the latest one."
        )

    if interpreted(other) is not None:
        raise RuntimeError("A request from another shot should not be planned.")

    if interpreted(current) != ("read-version-notes",):
        raise RuntimeError("Interpreting the same request again gave a different result.")

    if interpreted(old, banned=("select-latest-version",)) != ((
        "open-latest",
        "read-version-notes",
    )):
        raise RuntimeError("With selecting banned, the latest version should be opened instead.")

    if interpreted(old, banned=("select-latest-version", "open-latest")):
        raise RuntimeError("A plan was made although both ways to the latest version are banned.")

    if interpreted(old, banned=("read-version-notes",)):
        raise RuntimeError("A plan was made although reading notes is banned.")

    if interpreted(replace(old, pins=frozenset({Pin(Target("version_list"))}))):
        raise RuntimeError("A plan was made although the version list is pinned.")

    note = 'Post a note on the most recent take saying "Keep A then B."'

    if interpreted(old, note) != ("open-latest", "write-note"):
        raise RuntimeError("Posting a note from an old version should open the latest one first.")

    if interpreted(old, note, banned=("open-latest",)):
        raise RuntimeError("A note was planned although opening the latest version is banned.")

    if interpreted(old, note, banned=("write-note",)):
        raise RuntimeError("A note was planned although writing notes is banned.")

    if interpreted(replace(old, pins=frozenset({Pin(Target("notes"))})), note):
        raise RuntimeError("A note was planned although the notes panel is pinned.")

    if interpreted(current, "Change this task to in progress"):
        raise RuntimeError("A task status change should not be planned.")

    if interpreted(current, "Submit a review job on this shot"):
        raise RuntimeError("A review job request should not be planned.")

    if interpreted(current, 'Leave a comment "OK", then delete it'):
        raise RuntimeError("A comment followed by a delete should not be planned.")

    if interpreted(current, "Show me the frame count for sh9999"):
        raise RuntimeError("A request about an unknown shot should not be planned.")

    if interpreted(current, "Open the newest take, no wait, the other one"):
        raise RuntimeError("A self-correcting request should not be planned.")

    if interpreted(current, "Show me the latest version's comments and email them"):
        raise RuntimeError("A request that also emails should not be planned.")

    data.versions = lambda shot_id: [latest, latest]

    if interpreted(old):
        raise RuntimeError("A plan was made although two versions claim to be the latest.")

    if plan(old):
        raise RuntimeError("A route was made although two versions claim to be the latest.")

    data.latest_shot_version = lambda shot: None

    if plan(old):
        raise RuntimeError("A route was made although the shot has no latest version.")

    # Make the project selector depend on the shot that requires this project.
    key = ("browse_project", "choose-project")
    lib.steps[key] = replace(
        lib.steps[key], requires=frozenset({Fact.of("selected", shot="sh0040")})
    )

    if plan(ObservedState(), "Select the ORBIT project"):
        raise RuntimeError(
            "A plan was made although the project selector's requirement is not met."
        )

    print("Safety and detour checks passed")


if __name__ == "__main__":
    main()
