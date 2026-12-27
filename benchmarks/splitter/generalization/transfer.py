"""A small second host vocabulary. No QML, models or data from the training partitions."""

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


def read_only(feature):
    step = ""
    for line in feature.splitlines():
        line = line.strip()
        if line.startswith("# step: "):
            step = line.removeprefix("# step: ")
        if line.startswith(LOOK):
            yield step, words(line.removeprefix(LOOK))


def questions(reads, pairs):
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


class Display:
    def __init__(self, feature, flags):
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

    def match(self, request):
        key = words(request)
        if key in self.entries:
            return self.entries[key]
        if TRIM in self.flags:
            key = words(pad_trim(request))
            if key in self.entries:
                return self.entries[key]
        if VOCAB in self.flags:
            found = set()
            for phrase, allowed in alternatives(key):
                step = self.entries.get(phrase)
                if step and (
                    (step in self.reads and allowed == READ)
                    or (step not in self.reads and PLAY in allowed)
                ):
                    found.add(step)
            if len(found) == 1:
                return next(iter(found))
        return None


def test_partition(path):
    """Read only the English test partition for transfer evaluation."""
    if hashlib.sha256(path.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Expected the published MASSIVE 1.0 archive")
    with tarfile.open(path, "r:gz") as tar, tar.extractfile("1.0/data/en-US.jsonl") as source:
        return [r for r in map(json.loads, source) if r["partition"] == "test"]


def results(rows):
    report = {}
    for name in VARIANTS:
        supported = [r for r in rows if r["supported"]]
        baseline = [r["grades"]["literal"] == "exact" for r in supported]
        done = [r["grades"][name] == "exact" for r in supported]
        report[name] = dict(
            correct=sum(done),
            wrong=sum(r["grades"][name] == "wrong" for r in rows),
            unsafe=sum(r["grades"][name] == "unsafe" for r in rows),
            **paired(baseline, done),
        )
    return dict(supported=len(supported), unsupported=len(rows) - len(supported), methods=report)


def run(archive, output):
    feature = Path(__file__).with_name("transfer.feature").read_text(encoding="utf8")
    models = {k: Display(feature, opts) for k, opts in VARIANTS.items()}
    steps = models["literal"].steps
    assert len(steps) == 11
    rows = []
    test = test_partition(archive)
    assert len(test) == 2974
    for case in test:
        predicted = {k: m.match(case["utt"]) for k, m in models.items()}
        expected = case["intent"]
        supported = expected in steps
        grades = {}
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
    report = dict(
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
