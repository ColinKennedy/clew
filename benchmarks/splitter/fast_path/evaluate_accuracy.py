"""Run the accuracy study. Read the separate paraphrases only with --holdout."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from clew.evaluation import Case


import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from fast_path_fixtures import study_cases, study_library

from ..e2e.pipeline import load_set
from .accuracy import METHODS, GradeRow, grade, paired, text_grade
from .interpret import interpret
from .phrase_groups import expand
from .routes import MODES, index
from .study import DIR, StudyRow, attempt, cases

CORRECT = {"exact", "satisfied"}


class AuditRow(TypedDict, total=False):
    """One audited case with its grade under each method."""

    case: str
    group: str
    request: str
    supported: bool
    expected: tuple[str, ...] | tuple[tuple[str, ...], ...]
    novel: bool
    control: str
    complete: str
    without_questions: str
    without_frames: str
    without_notes: str
    actual: list[str]
    skipped: list[str]
    issues: list[str]
    added: list[list[str]]
    answer: str
    reply: object
    shown: list[int] | None
    task_status: str
    jobs: list[object]
    selection: dict[str, str]
    stage: str


class Summary(TypedDict):
    """Totals per method and the paired change."""

    total: int
    supported: int
    methods: dict[str, Counter[str]]
    gained: int
    lost: int
    sign_test: float


def summary(rows: Sequence[AuditRow]) -> Summary:
    """Count grades per method and compare `complete` with the control."""
    counts = {
        method: Counter(cast(str, cast("Mapping[str, object]", row)[method]) for row in rows)
        for method in METHODS
    }
    supported = [row for row in rows if row["supported"]]
    changes = paired(
        [r["control"] in CORRECT for r in supported],
        [r["complete"] in CORRECT for r in supported],
    )

    return dict(total=len(rows), supported=len(supported), methods=counts, **changes)


def done(methods: Mapping[str, Counter[str]], method: str = "complete") -> int:
    """Count the correct outcomes of a method."""
    return sum(methods[method][k] for k in CORRECT)


def errors(methods: Mapping[str, Counter[str]], method: str = "complete") -> int:
    """Count the unsafe and wrong outcomes of a method."""
    return sum(methods[method][k] for k in ("unsafe", "wrong"))


def _graded_result(row: StudyRow) -> AuditRow:
    """Copy the row's identity and grade every method on it."""
    result: AuditRow = dict(
        group=row["group"],
        case=row["case"],
        supported=row["supported"],
        request=row["request"],
        expected=row["expected"],
    )
    grade_row: GradeRow = dict(
        supported=row["supported"],
        expected=row["expected"],
        decisions={
            name: dict(plans=decision["plans"], runs=decision["runs"])
            for name, decision in row["decisions"].items()
        },
    )

    for method in METHODS:
        cast("dict[str, object]", result)[method] = grade(grade_row, method)

    return result


def audit(row: StudyRow) -> AuditRow:
    """Turn a replayed study row into an audit row."""
    result = _graded_result(row)

    d = row["decisions"]["complete"]

    if not d["plans"]:
        result["stage"] = d["stage"]

        return result

    run = d["runs"][0]
    obs = run["observed"]
    result["actual"] = run["actual"]
    result["skipped"] = run["skipped"]
    result["issues"] = run["issues"]

    if obs.get("added"):
        result["added"] = obs["added"]

    if d["answer"]:
        result["answer"] = d["answer"]
        result["reply"] = run.get("reply")
        result["shown"] = obs.get("shown")

    if obs.get("task_status"):
        result["task_status"] = obs["task_status"]

    if obs.get("jobs"):
        result["jobs"] = obs["jobs"]

    result["selection"] = obs["selection"]

    return result


def predict(
    text: str, entries: dict[str, dict[str, int]], refs: dict[str, str], method: str
) -> list[str]:
    """Interpret the complete request, without providing the reference split or screen."""
    clauses, _ = interpret(text, entries, METHODS[method])

    return [refs[max(options, key=lambda goal: goal.strength).name] for options in clauses]


def text_cases(jobs: Sequence[tuple[str, Case]], name: str) -> Iterator[AuditRow]:
    """Yield audit rows for generated wordings of the known cases."""
    lib = study_library()
    refs = {k[1]: "/".join(k) for k in lib.steps}

    if len(refs) != len(lib.steps):
        raise ValueError("Step IDs are not unique across the study library.")

    entries = expand(index(lib.steps.items(), *MODES["both"]), edits=True)

    def norm(text: str) -> str:
        return " ".join(text.casefold().split()).rstrip(".?!")

    known = {norm(case.request) for _, case in jobs}

    for dev in ("dev", "near-miss", "paraphrase"):
        known.update(norm(c.text) for c in load_set(dev))

    for case in load_set(name):
        predictions = {m: predict(case.text, entries, refs, m) for m in METHODS}
        record: AuditRow = dict(
            case=case.id,
            request=case.text,
            supported=bool(case.accept) and all(case.accept),
            expected=case.accept,
            novel=norm(case.text) not in known,
            actual=predictions["complete"],
        )

        for method, steps in predictions.items():
            cast("dict[str, object]", record)[method] = text_grade(steps, case.accept)

        yield record


def _save(path: Path, rows: Sequence[AuditRow]) -> None:
    with path.open("w", encoding="utf-8") as stream:
        for r in rows:
            print(json.dumps(r, ensure_ascii=False), file=stream)


def replay(output: Path, jobs: list[tuple[str, Case]], workers: int) -> Iterator[AuditRow]:
    """Replay the jobs in parallel, saving raw rows and yielding audit rows."""
    with (
        ProcessPoolExecutor(workers) as pool,
        (output / "accuracy-raw.jsonl").open("w", encoding="utf-8") as stream,
    ):
        for i, row in enumerate(pool.map(partial(attempt, compare=True), jobs), 1):
            print(json.dumps(row), file=stream, flush=True)

            if not i % 25:
                print(f"Replayed {i}/{len(jobs)}", flush=True)

            yield audit(row)


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--holdout", action="store_true")

    return parser.parse_args()


def main() -> None:
    """Replay all cases, write the audit and fail if an accuracy check fails."""
    args = _parse_args()

    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    jobs = list(cases(phrases=True))
    jobs.extend(("new", c) for c in study_cases(DIR / "accuracy-pairs.feature"))
    rows = list(replay(output, jobs, args.workers))
    _save(output / "accuracy-audit.jsonl", rows)
    results = {
        key: summary([r for r in rows if r["group"] == key])
        for key in dict.fromkeys(g for g, _ in jobs)
    }
    results["previous"] = previous = summary([r for r in rows if r["group"] != "new"])
    results["all"] = summary(rows)
    original = results["original"]
    checks = dict(
        baseline=previous["total"] == 230
        and previous["supported"] == 112
        and original["supported"] == 75
        and done(original["methods"], "control") == 54
        and done(previous["methods"], "control") == 89
        and errors(previous["methods"], "control") == 0,
        gain=done(original["methods"]) >= 68 and previous["lost"] == 0,
        safety=errors(results["all"]["methods"]) == 0,
        pairs=results["new"]["total"] == 32
        and done(results["new"]["methods"]) == 16
        and results["new"]["methods"]["complete"]["stopped"] == 16,
    )

    if args.holdout:
        archive = list(text_cases(jobs, "paraphrase-holdout"))
        _save(output / "accuracy-text.jsonl", archive)
        results["archive"] = s = summary(archive)
        results["archive_novel"] = summary([row for row in archive if row["novel"]])

        for name, multi in (("archive_single", False), ("archive_multiple", True)):
            results[name] = summary([r for r in archive if (len(r["expected"]) > 1) == multi])

        checks["archive"] = (
            s["supported"] > 0
            and 10 * (done(s["methods"]) - done(s["methods"], "control")) >= s["supported"]
            and errors(s["methods"]) <= errors(s["methods"], "control")
        )

        # Supplementary stress tests. Do not pool variants with the primary score.
        for name in ("holdout", "near-miss-holdout", "typo-holdout"):
            stress = list(text_cases(jobs, name))
            _save(output / f"accuracy-{name}.jsonl", stress)
            results[name] = summary(stress)

    for name, s in results.items():
        print(
            name,
            "supported",
            s["supported"],
            "control",
            done(s["methods"], "control"),
            "complete",
            done(s["methods"]),
            "errors",
            errors(s["methods"]),
            "lost",
            s["lost"],
        )

    print(checks)
    output_results: dict[str, object] = dict(results)
    output_results["checks"] = checks
    (output / "accuracy-summary.json").write_text(json.dumps(output_results, indent=2) + "\n")

    if not all(checks.values()):
        raise SystemExit("Accuracy checks failed. See the audit before drawing conclusions.")


if __name__ == "__main__":
    main()
