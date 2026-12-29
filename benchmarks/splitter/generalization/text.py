"""Paired, whole-request scoring. No gold split or proposed answer reaches a matcher."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Sequence

    from clew.model import Step
    from clew.ranking import Library

    from ..e2e.pipeline import EvalCase


import argparse
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from benchmarks.host_fixture import host_module

from ..e2e.pipeline import load_set
from ..fast_path.accuracy import paired, text_grade
from ..fast_path.phrase_groups import expand
from ..fast_path.routes import MODES, index
from . import author, reserved
from .engine import METHODS, Matcher, sources
from .fixtures import paired_cases

GOOD = {"exact", "satisfied"}
BAD = {"wrong", "unsafe"}
SELECTION = {"project": "ORBIT", "shot": "ORBIT_sh0040"}
SETS = ("paraphrase-holdout", "holdout", "near-miss-holdout", "typo-holdout")


class MeasurementRow(TypedDict):
    """Whether a case is supported and its grade per method."""

    supported: bool
    grades: dict[str, str]


class TextRow(MeasurementRow):
    """A measurement row with the request and the planned paths."""

    case: str
    request: str
    accepted: tuple[tuple[str, ...], ...]
    paths: dict[str, list[str]]


class Measurement(TypedDict):
    """Counts of supported cases and each method's results."""

    supported: int
    unsupported: int
    methods: dict[str, dict[str, int | float]]


def make_entries(steps: Iterable[tuple[tuple[str, str], Step]]) -> dict[str, dict[str, int]]:
    """Build the expanded phrase entries of the library."""
    return expand(index(steps, *MODES["both"]), edits=True)


def measure(rows: Sequence[MeasurementRow], reference: str = "previous") -> Measurement:
    """Count grades and paired changes for each method against `reference`."""
    result: dict[str, dict[str, int | float]] = {}
    supported = [r for r in rows if r["supported"]]

    def scores(method: str) -> list[bool]:
        return [r["grades"][method] in GOOD for r in supported]

    for name in METHODS:
        counts = Counter(r["grades"][name] for r in rows)
        delta = paired(scores(reference), scores(name))
        result[name] = dict(
            completed=sum(scores(name)),
            **counts,
            gained=delta["gained"],
            lost=delta["lost"],
            sign_test=delta["sign_test"],
        )

    return dict(supported=len(supported), unsupported=len(rows) - len(supported), methods=result)


def score(
    cases: Iterable[EvalCase], lib: Library, models: Collection[tuple[str, Matcher]]
) -> Iterator[TextRow]:
    """Grade each model's path for every case."""
    DataService = host_module("data.service").DataService

    data = DataService()
    refs = {key[1]: "/".join(key) for key in lib.steps}

    if len(refs) != len(lib.steps):
        raise ValueError("Step IDs are not unique across the study library.")

    for c in cases:
        paths: dict[str, list[str]] = {}

        for name, model in models:
            decision = model.match(c.text, data, SELECTION)
            paths[name] = [refs[goal.name] for goal in decision.goals]

        grades = {m: text_grade(path, c.accept) for m, path in paths.items()}

        yield dict(
            case=c.id,
            request=c.text,
            supported=bool(c.accept) and all(c.accept),
            accepted=c.accept,
            grades=grades,
            paths=paths,
        )


# API-002: writing the file is this function's job.
def save(path: Path, rows: Iterable[object]) -> None:  # colint: ignore[API-002]
    """Write the rows as JSON Lines."""
    with path.open("w", encoding="utf-8") as out:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=out)


def run(output: Path, include_reserved: bool) -> None:
    """Score the text-only cases and write the results to `output`."""
    # NOTE: `fast_path_fixtures` needs the optional host checkout, so it is imported only when this
    # runs.
    from fast_path_fixtures import study_library

    lib = study_library()
    entries = make_entries(lib.steps.items())
    examples = sources()
    models = {k: Matcher(lib, entries, features, examples) for k, features in METHODS.items()}
    output.mkdir(exist_ok=True, parents=True)
    details: dict[str, object] = dict(
        authored=len(examples[0]),
        proposed=len(author.suggestions(examples[0])),
        accepted=len(examples[1]),
        inferred=len(models["all"].evidence),
        questions=len(models["all"].questions),
    )
    save(output / "inferences.jsonl", [asdict(e) for e in models["all"].evidence])

    for name in (*SETS, *(("rewrites",) if include_reserved else ())):
        cases = reserved.cases() if name == "rewrites" else load_set(name)
        rows = list(score(cases, lib, models.items()))
        save(output / (name + ".jsonl"), rows)
        details[name] = s = measure(rows)
        print(name, s["supported"], s["methods"]["previous"], s["methods"]["all"])

        if name == "paraphrase-holdout":
            for size in (1, 2, 3):
                details[f"clauses-{size}"] = measure(
                    [r for r in rows if len(r["accepted"]) == size]
                )

        if name == "rewrites":
            # Further separate exact matches to the new dictionary from generalization.
            known = {reserved.normalized(p) for p in models["all"].phrases}
            known.update(reserved.normalized(p) for p in models["all"].questions)
            known.update(reserved.normalized(p) for p in entries)

            known.update(reserved.normalized(f.case.request) for f in paired_cases())
            details["no_exact_entry"] = measure(
                [r for r in rows if reserved.normalized(r["request"]) not in known]
            )

    (output / "text.json").write_text(json.dumps(details, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reserved", action="store_true")
    args = parser.parse_args()
    run(args.output, args.reserved)
