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
    assert plan(current) == ("play-preview",)
    assert plan(old) == ("open-latest", "play-preview")
    assert plan(other) == ("open-orbit-shot", "open-latest", "play-preview")
    assert plan(current) == ("play-preview",)
    assert not plan(other, banned=("open-orbit-shot",))
    assert not plan(old, banned=("open-latest",))
    assert not plan(replace(old, pins=frozenset({Pin(Target("version_list"))})))
    assert not plan(current, "Play this version and delete it")
    assert not plan(current, "Play the latest version of sh0001")
    assert not plan(current, "Submit a review job for this shot")
    assert not plan(current, 'Leave feedback "nice" and archive it')
    assert not plan(current, "Play every version")
    assert not plan(current, "Play its soundtrack")
    assert not plan(current, "Play this version, never mind")
    expanded = expand(entries, edits=True)
    assert all(expanded[key] == value for key, value in entries.items())

    def shared(request: str, state: ObservedState=current) -> list[RoutePlan]:
        choices, _ = routes(lib, state, data, request, expanded, "fallback", strict_notes=True)

        return choices

    assert shared("Can I see the notes for this version?")[0][1] == ("read-version-notes",)
    assert shared("Any comments on the latest version?", old)[0][1] == (
        "select-latest-version",
        "read-version-notes",
    )
    note_plan = shared('Leave a comment "Keep A AND B, then fade."')[0]
    assert note_plan[1:3] == (("write-note",), "Keep A AND B, then fade.")
    assert not shared("Leave feedback on this version")
    assert not shared("Post a review note on the selected version")
    assert not shared("Let me see every version")
    assert not shared("Go to sh9999")
    assert not shared("Preview the current version then delete it")
    assert not shared("Start a review run for this shot")
    assert not shared("Change the status of every task")
    assert not shared(
        "Hit play on this version",
        replace(current, pins=frozenset({Pin(Target("version_preview"))})),
    )

    def interpreted(
        state: ObservedState, request: str="Can I read the latest version's comments?",
        banned: Sequence[str]=()
    ) -> tuple[str, ...] | None:
        clauses, _ = interpret(request, expanded)
        choices, _ = plan_clauses(lib, state, data, clauses, "fallback", banned)

        return choices[0][1] if choices else None

    assert interpreted(current) == ("read-version-notes",)
    assert interpreted(old) == ("select-latest-version", "read-version-notes")
    assert interpreted(other) is None
    assert interpreted(current) == ("read-version-notes",)
    assert interpreted(old, banned=("select-latest-version",)) == (
        "open-latest",
        "read-version-notes",
    )
    assert not interpreted(old, banned=("select-latest-version", "open-latest"))
    assert not interpreted(old, banned=("read-version-notes",))
    assert not interpreted(replace(old, pins=frozenset({Pin(Target("version_list"))})))
    note = 'Post a note on the most recent take saying "Keep A then B."'
    assert interpreted(old, note) == ("open-latest", "write-note")
    assert not interpreted(old, note, banned=("open-latest",))
    assert not interpreted(old, note, banned=("write-note",))
    assert not interpreted(replace(old, pins=frozenset({Pin(Target("notes"))})), note)
    assert not interpreted(current, "Change this task to in progress")
    assert not interpreted(current, "Submit a review job on this shot")
    assert not interpreted(current, 'Leave a comment "OK", then delete it')
    assert not interpreted(current, "Show me the frame count for sh9999")
    assert not interpreted(current, "Open the newest take, no wait, the other one")
    assert not interpreted(current, "Show me the latest version's comments and email them")
    data.versions = lambda shot_id: [latest, latest]
    assert not interpreted(old)
    assert not plan(old)
    data.latest_shot_version = lambda shot: None
    assert not plan(old)
    # Make the project selector depend on the shot that requires this project.
    key = ("browse_project", "choose-project")
    lib.steps[key] = replace(
        lib.steps[key], requires=frozenset({Fact.of("selected", shot="sh0040")})
    )
    assert not plan(ObservedState(), "Select the ORBIT project")
    print("Safety and detour checks passed")


if __name__ == "__main__":
    main()
