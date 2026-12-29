"""Run all supported archived rewrites on suitable, independently specified QML screens."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


from clew.evaluation import Case

from ..fast_path.routes import SHOT, TASK
from .fixtures import Fixture, start
from .reserved import cases

# Use a deliberately older selected version. A request for the latest must
# first select the new one. Keep sh0040 selected for every frame question,
# even when the user specifies a different shot.
SCREENS = {
    "version": (1, 3, 4, 11, 19, 22, 25, 33, 36, 39, 80, 87, 102, 174, 191),
    "empty": (2,),
    "shot": (5, 10, 15, 16, 23, 42, 48, 50, 69, 71, 91, 100, 108, 109, 168, 185),
    "fail": (6, 24, 64),
    "pass": (17, 70),
    "task": (7, 8, 20, 30, 89, 97, 98, 176),
    "project": (9, 21, 43, 49, 53, 77, 78, 79, 94, 139, 183),
}
FIELDS = {
    "job": (6, 17, 64, 70),
    "range": (10, 16, 48, 50, 69, 91, 100, 109, 168),
    "shots": (9,),
    "status": (11, 22),
    "description": (108,),
}
TARGETS = {
    2: "ORBIT",
    42: SHOT + "_lighting",
    185: TASK,
    **{i: TASK + "_v003" for i in (11, 15, 36, 71, 191)},
    **{i: "ORBIT_sh0010" for i in (48, 49, 77, 78, 79, 94)},
    **{i: "ORBIT_sh0050" for i in (21, 168)},
    **{i: "ORBIT_sh0100" for i in (43, 50)},
    53: "ORBIT_sh0200",
    139: "ORBIT_sh0140",
    183: "ORBIT_sh0020",
}
NOTES = {
    4: "lighting",
    25: "lighting and framing",
    39: "lighting and animation",
    102: "lkghting",
    174: "the comp",
}


def wording_checks() -> Iterator[Fixture]:
    """Yield fixtures that check reserved rewrites on assigned screens."""
    screens = {i: name for name, numbers in SCREENS.items() for i in numbers}
    fields = {i: name for name, numbers in FIELDS.items() for i in numbers}

    for request in cases():
        if not all(request.accept):
            continue

        number = int(request.id.split("-")[-1])
        screen = screens.pop(number)
        accepted = request.accept

        if number in (11, 36, 191):
            # The text score counts only the final action. A real run must
            # also select the newest version on the way there.
            latest = ("review_version/open-latest", "read_notes/select-latest-version")
            accepted = (latest, *accepted)

        expected = tuple(group[0] for group in accepted)
        case = Case(request.id, request.text, (), expected, start(screen))

        yield Fixture(
            "archive", case, accepted, target=TARGETS.get(number, ""),
            answer=fields.get(number, ""), note=NOTES.get(number, ""),
            job=screen if screen in ("pass", "fail") else "",
        )

    if screens:
        raise ValueError(f"Unused screen assignments: {screens}")
