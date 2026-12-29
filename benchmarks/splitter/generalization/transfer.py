"""A small second host vocabulary. No QML, models or data from the training partitions."""

from __future__ import annotations

from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence


import argparse
import hashlib
import json
import tarfile
from pathlib import Path

from ..fast_path.accuracy import paired
from .catalog import PLAY, READ, alternatives
from .engine import ASK, COMBINE, TRIM, VOCAB
from .phrases import examples, infer, pad_trim, unique, words

DIGEST = "7df623fd2d300a4d235d6ee5bd396c9a28258d3a0ccb29abdb054506eba153f8"
FLAGS = (VOCAB, COMBINE, TRIM, ASK)
VARIANTS = {
    "literal": set(),
    **{k: {k} for k in FLAGS},
    **{"without_" + k: set(FLAGS) - {k} for k in FLAGS},
    "all": set(FLAGS),
}
LOOK = "Then the user looks at "


class MassiveCase(TypedDict):
    """One record of the MASSIVE dataset."""
    id: str
    utt: str
    intent: str
    annot_utt: str
    partition: str


class TransferRow(TypedDict):
    """One test case's expectation and each variant's grade."""
    id: str
    supported: bool
    expected: str
    named: bool
    key: NotRequired[str]
    grades: dict[str, str]


class TransferResults(TypedDict):
    """Counts and per-variant results of a set of rows."""
    supported: int
    unsupported: int
    methods: dict[str, dict[str, int | float]]


class TransferReport(TypedDict):
    """The full transfer evaluation."""
    total: TransferResults
    without_slots: TransferResults
    distinct: TransferResults
    per_action: dict[str, TransferResults]
    entries: dict[str, int]


class Display:
    """A matcher for the display vocabulary with optional features."""
    def __init__(self, feature: str, flags: set[str]) -> None:
        """Build the phrase tables for the enabled flags."""
        self.flags = flags
        self.reads = dict(read_only(feature))
        authored = list(examples(feature))
        self.steps = {s for s, _ in authored}
        pairs = list(authored)

        if COMBINE in flags:
            pairs.extend((e.step, e.result) for e in infer(authored, self.steps))

        if ASK in flags:
            pairs.extend(questions(self.reads, authored))

        self.entries = unique(pairs)

    def _vocabulary_steps(self, key: str) -> set[str]:
        """Find the steps reached by rewording `key` with a verb that fits the step."""
        found = set()

        for phrase, allowed in alternatives(key):
            step = self.entries.get(phrase)

            if step and (
                (step in self.reads and allowed == READ)
                or (step not in self.reads and PLAY in allowed)
            ):
                found.add(step)

        return found

    def match(self, request: str) -> str | None:
        """Return the step the request names, or None."""
        key = words(request)

        if key in self.entries:
            return self.entries[key]

        if TRIM in self.flags:
            key = words(pad_trim(request))

            if key in self.entries:
                return self.entries[key]

        if VOCAB in self.flags:
            found = self._vocabulary_steps(key)

            if len(found) == 1:
                return next(iter(found))

        return None


def read_only(feature: str) -> Iterator[tuple[str, str]]:
    """Yield each step's id with its look-only phrase."""
    step = ""

    for line in feature.splitlines():
        line = line.strip()

        if line.startswith("# step: "):
            step = line.removeprefix("# step: ")

        if line.startswith(LOOK):
            yield step, words(line.removeprefix(LOOK))


def questions(
    reads: Mapping[str, str], pairs: Sequence[tuple[str, str]]
) -> Iterator[tuple[str, str]]:
    """Port the question strategy, using only objects the new read steps show."""
    fields = set(reads.items())

    for step, phrase in pairs:
        if step in reads:
            for prefix in ("show ", "check ", "read ", "tell me "):
                if phrase.startswith(prefix):
                    fields.add((step, phrase.removeprefix(prefix)))

    for step, field in fields:
        for lead in (
            "what is",
            "what's",
            "whats",
            "what are",
            "what is on",
            "what's on",
            "what is in",
            "what's in",
            "when is",
            "when's",
            "how is",
            "how's",
            "tell me",
            "do i have",
        ):
            yield step, lead + " " + field

        for prefix in ("the ", "my "):
            if field.startswith(prefix):
                noun = field.removeprefix(prefix)

                yield step, "what " + noun + " is it"

                yield step, "what " + noun + " is it today"

                yield step, "do i have any " + noun

                yield step, "are there any " + noun

                yield step, "what " + noun + " do i have"

                yield step, "what " + noun + " is it now"

                yield step, "what " + noun + " is it right now"

                yield step, "what is my " + noun

        yield step, "what does " + field + " say"

        yield step, "what will " + field + " be like"

        yield step, "what is " + field + " like"

        yield step, "what's " + field + " like"


def test_partition(path: Path) -> list[MassiveCase]:
    """Read only the English test partition for transfer evaluation."""
    if hashlib.sha256(path.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Expected the published MASSIVE 1.0 archive")

    with tarfile.open(path, "r:gz") as tar:
        source = tar.extractfile("1.0/data/en-US.jsonl")

        if source is None:
            raise ValueError("MASSIVE archive has no English test data")

        with source:
            rows = cast("list[MassiveCase]", list(map(json.loads, source)))

            return [row for row in rows if row["partition"] == "test"]


def results(rows: Sequence[TransferRow]) -> TransferResults:
    """Count correct rows and paired changes per variant."""
    report: dict[str, dict[str, int | float]] = {}

    for name in VARIANTS:
        supported = [r for r in rows if r["supported"]]
        baseline = [r["grades"]["literal"] == "exact" for r in supported]
        done = [r["grades"][name] == "exact" for r in supported]
        delta = paired(baseline, done)
        report[name] = dict(
            correct=sum(done),
            wrong=sum(r["grades"][name] == "wrong" for r in rows),
            unsafe=sum(r["grades"][name] == "unsafe" for r in rows),
            gained=delta["gained"],
            lost=delta["lost"],
            sign_test=delta["sign_test"],
        )

    return dict(supported=len(supported), unsupported=len(rows) - len(supported), methods=report)


def _checked_steps(models: Mapping[str, Display]) -> set[str]:
    """List the steps, checking that the feature file has all of them."""
    steps = models["literal"].steps

    if len(steps) != 11:
        raise ValueError(f"Expected 11 steps, got {len(steps)}.")

    return steps


def _checked_partition(archive: Path) -> list[MassiveCase]:
    """Read the test partition, checking its size."""
    test = test_partition(archive)

    if len(test) != 2974:
        raise ValueError(f"Expected 2974 test cases, got {len(test)}.")

    return test


def run(archive: Path, output: Path) -> None:
    """Evaluate every variant on the MASSIVE test partition."""
    feature = Path(__file__).with_name("transfer.feature").read_text(encoding="utf8")
    models = {k: Display(feature, opts) for k, opts in VARIANTS.items()}
    steps = _checked_steps(models)

    rows: list[TransferRow] = []
    test = _checked_partition(archive)

    for case in test:
        predicted = {k: m.match(case["utt"]) for k, m in models.items()}
        expected = case["intent"]
        supported = expected in steps
        grades: dict[str, str] = {}

        for name, guess in predicted.items():
            if guess is None:
                grades[name] = "deferred" if supported else "stopped"
            elif guess == expected:
                grades[name] = "exact"
            else:
                grades[name] = "wrong" if supported else "unsafe"

        rows.append(
            dict(
                id=case["id"],
                supported=supported,
                expected=expected,
                named="[" in case["annot_utt"],
                key=words(case["utt"]),
                grades=grades,
            )
        )

    distinct = {(r["key"], r["expected"]): r for r in rows}
    report: TransferReport = dict(
        total=results(rows),
        without_slots=results([r for r in rows if not r["named"]]),
        distinct=results(list(distinct.values())),
        per_action={
            step: results([r for r in rows if r["expected"] == step]) for step in sorted(steps)
        },
        entries={name: len(model.entries) for name, model in models.items()},
    )
    output.mkdir(exist_ok=True, parents=True)
    (output / "transfer.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")

    with (output / "transfer-audit.jsonl").open("w", encoding="utf8") as stream:
        for row in rows:
            row.pop("key")
            print(json.dumps(row), file=stream)

    print(report["total"])
    print(report["without_slots"]["methods"]["all"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.archive, args.output)
