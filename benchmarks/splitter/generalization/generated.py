"""One diagnostic pair for every inferred or approved phrase, separate from real coverage."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


from clew.evaluation import Case

from ..fast_path.routes import SHOT, TASK
from .catalog import INFERABLE
from .engine import sources
from .fixtures import Fixture, start
from .phrases import infer

# The display starts on v002 when v003 is available. The phrases must refer
# to the older one unless they specifically request the latest version.
SELECTED = TASK + "_v002"
LATEST = TASK + "_v003"
BODY = "Keep A AND B, then pause real quick."
STEPS = {
    "check-review": ("pass", "check_job", ""),
    "inspect-failed-review": ("fail", "inspect_failed_job", ""),
    "choose-animation-task": ("shot", "submit_task", TASK),
    "inspect-shot-list": ("project", "browse_project", "ORBIT"),
    "open-latest": ("shot", "review_version", LATEST),
    "open-orbit-shot": ("project", "inspect_shot", SHOT),
    "pick-project": ("empty", "open_shot", "EMBER"),
    "pick-shot": ("project", "open_shot", "ORBIT_sh0090"),
    "pick-task": ("other_task", "update_task", "ORBIT_sh0010_anim"),
    "play-preview": ("version", "play_version", SELECTED),
    "read-shot-frames": ("shot", "inspect_shot", SHOT),
    "read-status": ("version", "review_version", SELECTED),
    "read-version-notes": ("version", "read_notes", SELECTED),
    "submit-review": ("shot", "check_job", SHOT),
    "write-note": ("version", "add_review_note", SELECTED),
}


def cases() -> Iterator[Fixture]:
    """Yield fixtures for combined and reviewed phrase suggestions."""
    authored, approved = sources()
    combined = [(e.step, e.result) for e in infer(authored, INFERABLE)]

    for group, pairs in (("combine", combined), ("suggestions", approved)):
        for i, (step, phrase) in enumerate(pairs, 1):
            screen, scenario, target = STEPS[step]
            text = (
                phrase.replace("<project>", "EMBER")
                .replace("<shot>", "sh0090")
                .replace("<task>", "ORBIT_sh0010_anim")
                .replace("<body>", f'"{BODY}"')
            )

            if "<" in text:
                raise ValueError(f"A placeholder was left unfilled: {text!r}")

            expected: list[tuple[str, ...]] = [(f"{scenario}/{step}",)]

            if step in ("play-preview", "read-version-notes") and any(
                word in text for word in ("latest", "newest", "most recent")
            ):
                target = LATEST
                expected.insert(
                    0, ("review_version/open-latest", "read_notes/select-latest-version")
                )

            for ok, request in ((True, text), (False, text + " then delete it")):
                name = f"{group}-{i:02}-{'yes' if ok else 'no'}"
                path = tuple(a[0] for a in expected) if ok else ()

                yield Fixture(
                    group,
                    Case(name, request, (), path, start(screen)),
                    tuple(expected) if ok else (),
                    target,
                    "range" if step == "read-shot-frames" else "",
                    BODY if step == "write-note" else "",
                    screen if screen in ("pass", "fail") else "",
                )
