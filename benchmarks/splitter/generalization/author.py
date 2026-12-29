"""One small authoring experiment. Print suggestions for people, never apply them."""
from __future__ import annotations

from pathlib import Path

from .phrases import examples, replace_beginning, unique

DIR = Path(__file__).parent
OLD = DIR.parent / "fast_path"

# This dictionary is only a source of suggestions. Some are intentionally broad.
# A human must decide which have the same meaning for the app.
ALTERNATIVES = (
    (("play", "watch"), ("view", "screen", "roll")),
    (("select", "choose"), ("pick", "grab", "switch to")),
    (("open", "pull up"), ("load", "fetch", "jump into")),
    (("display", "show me", "show"), ("bring up", "let me see", "list")),
    (("read", "check"), ("review", "inspect", "scan")),
    (("add", "leave", "write"), ("record", "log", "drop")),
    (("kick off", "run"), ("launch", "schedule")),
)
NOUNS = {
    "the status badge": ("the approval status", "the review state"),
    "the review notes": ("the feedback", "the review comments"),
    "the job monitor": ("the review job status", "the queue"),
    "the selected version": ("this take", "the current cut"),
    "the preview": ("the video", "the clip"),
    "the latest take": ("the newest version", "the final cut"),
    "the animation task": ("the animation assignment",),
}


def source() -> list[tuple[str, str]]:
    """Return the hand-authored (step, phrase) examples without duplicates."""
    return list(
        dict.fromkeys(
            entry
            for file in (OLD / "wording.feature", DIR / "examples.feature")
            for entry in examples(file.read_text(encoding="utf-8"))
        )
    )


def _proposals(authored: list[tuple[str, str]]) -> set[tuple[str, str]]:
    """Vary each authored phrase's opening and noun, skipping phrases that already exist."""
    proposed = set()
    existing = {p for _, p in authored}

    for step, phrase in authored:
        for starts, choices in ALTERNATIVES:
            for option in choices:
                alternate = replace_beginning(phrase, option, starts)

                if alternate and alternate not in existing:
                    proposed.add((step, alternate))

        for noun, forms in NOUNS.items():
            if phrase.endswith(" " + noun):
                for form in forms:
                    alternate = phrase.removesuffix(noun) + form

                    if alternate not in existing:
                        proposed.add((step, alternate))

    return proposed


def suggestions(authored: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Propose new unambiguous phrases by varying the authored ones."""
    proposed = _proposals(authored)

    return sorted((step, p) for p, step in unique(proposed).items())


def approved(authored: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Return the reviewed phrases, checking each came from a suggestion."""
    pairs = list(examples((DIR / "reviewed.feature").read_text(encoding="utf-8")))

    if not set(pairs).issubset(suggestions(authored)):
        raise ValueError("An accepted phrase needs a matching source suggestion")

    return pairs


if __name__ == "__main__":
    previous = ""

    for step, phrase in suggestions(source()):
        if step != previous:
            print(f"    # step: {step}")
            previous = step

        print(f"    # example: {phrase}")
