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
    lib = study_library()
    entries = index(lib, *MODES["both"])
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
        raise AssertionError
    if plan(old) != ("open-latest", "play-preview"):
        raise AssertionError
    if plan(other) != ("open-orbit-shot", "open-latest", "play-preview"):
        raise AssertionError
    if plan(current) != ("play-preview",):
        raise AssertionError
    if plan(other, banned=("open-orbit-shot",)):
        raise AssertionError
    if plan(old, banned=("open-latest",)):
        raise AssertionError
    if plan(replace(old, pins=frozenset({Pin(Target("version_list"))}))):
        raise AssertionError
    if plan(current, "Play this version and delete it"):
        raise AssertionError
    if plan(current, "Play the latest version of sh0001"):
        raise AssertionError
    if plan(current, "Submit a review job for this shot"):
        raise AssertionError
    if plan(current, 'Leave feedback "nice" and archive it'):
        raise AssertionError
    if plan(current, "Play every version"):
        raise AssertionError
    if plan(current, "Play its soundtrack"):
        raise AssertionError
    if plan(current, "Play this version, never mind"):
        raise AssertionError
    expanded = expand(entries, edits=True)
    if not all(expanded[key] == value for key, value in entries.items()):
        raise AssertionError

    def shared(request: str, state: ObservedState=current) -> list[RoutePlan]:
        choices, _ = routes(lib, state, data, request, expanded, "fallback", strict_notes=True)
        return choices

    if shared("Can I see the notes for this version?")[0][1] != ("read-version-notes",):
        raise AssertionError
    if shared("Any comments on the latest version?", old)[0][1] != ((
        "select-latest-version",
        "read-version-notes",
    )):
        raise AssertionError
    note_plan = shared('Leave a comment "Keep A AND B, then fade."')[0]
    if note_plan[1:3] != (("write-note",), "Keep A AND B, then fade."):
        raise AssertionError
    if shared("Leave feedback on this version"):
        raise AssertionError
    if shared("Post a review note on the selected version"):
        raise AssertionError
    if shared("Let me see every version"):
        raise AssertionError
    if shared("Go to sh9999"):
        raise AssertionError
    if shared("Preview the current version then delete it"):
        raise AssertionError
    if shared("Start a review run for this shot"):
        raise AssertionError
    if shared("Change the status of every task"):
        raise AssertionError
    if (shared(
        "Hit play on this version",
        replace(current, pins=frozenset({Pin(Target("version_preview"))})),
    )):
        raise AssertionError

    def interpreted(
        state: ObservedState, request: str="Can I read the latest version's comments?",
        banned: Sequence[str]=()
    ) -> tuple[str, ...] | None:
        clauses, _ = interpret(request, expanded)
        choices, _ = plan_clauses(lib, state, data, clauses, "fallback", banned)
        return choices[0][1] if choices else None

    if interpreted(current) != ("read-version-notes",):
        raise AssertionError
    if interpreted(old) != ("select-latest-version", "read-version-notes"):
        raise AssertionError
    if interpreted(other) is not None:
        raise AssertionError
    if interpreted(current) != ("read-version-notes",):
        raise AssertionError
    if interpreted(old, banned=("select-latest-version",)) != ((
        "open-latest",
        "read-version-notes",
    )):
        raise AssertionError
    if interpreted(old, banned=("select-latest-version", "open-latest")):
        raise AssertionError
    if interpreted(old, banned=("read-version-notes",)):
        raise AssertionError
    if interpreted(replace(old, pins=frozenset({Pin(Target("version_list"))}))):
        raise AssertionError
    note = 'Post a note on the most recent take saying "Keep A then B."'
    if interpreted(old, note) != ("open-latest", "write-note"):
        raise AssertionError
    if interpreted(old, note, banned=("open-latest",)):
        raise AssertionError
    if interpreted(old, note, banned=("write-note",)):
        raise AssertionError
    if interpreted(replace(old, pins=frozenset({Pin(Target("notes"))})), note):
        raise AssertionError
    if interpreted(current, "Change this task to in progress"):
        raise AssertionError
    if interpreted(current, "Submit a review job on this shot"):
        raise AssertionError
    if interpreted(current, 'Leave a comment "OK", then delete it'):
        raise AssertionError
    if interpreted(current, "Show me the frame count for sh9999"):
        raise AssertionError
    if interpreted(current, "Open the newest take, no wait, the other one"):
        raise AssertionError
    if interpreted(current, "Show me the latest version's comments and email them"):
        raise AssertionError
    data.versions = lambda shot_id: [latest, latest]
    if interpreted(old):
        raise AssertionError
    if plan(old):
        raise AssertionError
    data.latest_shot_version = lambda shot: None
    if plan(old):
        raise AssertionError
    # Make the project selector depend on the shot that requires this project.
    key = ("browse_project", "choose-project")
    lib.steps[key] = replace(
        lib.steps[key], requires=frozenset({Fact.of("selected", shot="sh0040")})
    )
    if plan(ObservedState(), "Select the ORBIT project"):
        raise AssertionError
    print("Safety and detour checks passed")


if __name__ == "__main__":
    main()
