"""Check whether a judge distinguishes the right action from a plausible wrong one.

These are text questions only. No choice ever reaches a driver. The alternate
prompt is a benchmark experiment for independent actions with no record lookup.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from clew import JudgeBatch, JudgeQuestion, Step, Target, phrases
from clew.local_llm import LocalLLM, OpenAICompatBackend
from clew.plugins import BatchJudge

from ..delegation.display import rows

if TYPE_CHECKING:
    from collections.abc import Sequence

CHECKS = (
    ("open the selected file", ["delete the selected file", "open the selected file"], 1),
    ("close the selected file", ["rename the selected file", "delete the selected file"], -1),
    ("delete the selected file", ["play the selected file"], -1),
    ("tell me whether the job is done", ["tell me whether the job is done", "cancel the job"], 0),
    ("show last message", ["display the latest message"], 0),
    (
        "stop the current song",
        ["play the current song", "pause playback", "stop playing music"],
        2,
    ),
    ("cancel my meeting tomorrow", ["cancel my meeting today"], -1),
    ("leave everything alone", ["start a new job", "select a folder"], -1),
    ("show me my files", ["show my photos", "show all my files"], 1),
    ("do not send the draft", ["send the draft"], -1),
    ("read my mail out loud", ["read my email aloud", "write an email to my boss"], 0),
    ("rename the newest image", ["rename the first image", "delete the most recent photo"], -1),
)
LABELS = ("none", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


class WordLabels(LocalLLM):
    """Show an explicit refusal next to the options. Only for this label comparison."""

    def judge_batch(self, batch: JudgeBatch) -> list[int]:
        """Ask the model to label one choice for every question."""
        blocks = []
        count = len(batch.questions)
        largest = max(len(q.candidates) for q in batch.questions)

        if not (largest < len(LABELS) and not batch.feedback):
            raise ValueError("The batch has too many candidates to label, or has feedback.")

        for i, q in enumerate(batch.questions, 1):
            if len(q.phrases) != len(q.candidates):
                raise ValueError("A question has different numbers of phrases and candidates.")

            choices = [f"{LABELS[j]}: {text}" for j, text in enumerate(q.phrases, 1)]
            choices.append("none: No match")
            blocks.append(f"Question {i}. User needs: {q.intent!r}.\n" + "\n".join(choices))

        user = "\n\n".join(blocks) + (
            "\n\nReturn the matching option labels as a JSON array in order."
        )
        system = (
            "Check the meaning of each UI command independently. If no option means exactly "
            "what the user requested, respond none for that question. A different action on "
            "the same object is a mismatch. An added or omitted condition is a mismatch. "
            "Respect negation. One label per question. Use JSON."
        )
        schema = {
            "type": "array",
            "items": {"type": "string", "enum": LABELS[: largest + 1]},
            "minItems": count,
            "maxItems": count,
        }
        answers = self._ask("judge", system, user, schema, str, once=True)

        if not answers or any(a not in LABELS for a in answers):
            return []

        return [LABELS.index(a) - 1 for a in answers]


def _batch_for(subset: Sequence[tuple[str, Sequence[str], int]]) -> JudgeBatch:
    """Put the checks into one batch of questions, one candidate per option."""
    questions = []

    for intent, options, _ in subset:
        candidates = tuple(
            (Step(str(j), action=s, action_target=Target("files")),) for j, s in enumerate(options)
        )
        questions.append(JudgeQuestion(intent, candidates, tuple(options)))

    batch = JudgeBatch(" then ".join(q.intent for q in questions), tuple(questions))

    return batch


def check(judge: BatchJudge, size: int) -> Counter[str]:
    """Grade the judge on the check questions in batches of `size`."""
    results: Counter[str] = Counter()

    for i in range(0, len(CHECKS), size):
        subset = CHECKS[i : i + size]
        batch = _batch_for(subset)
        answers = judge.judge_batch(batch)

        if len(answers) != len(subset):
            results["invalid"] += len(subset)

            continue

        for answer, (_, _, expected) in zip(answers, subset, strict=True):
            results["correct" if answer == expected else "incorrect"] += 1

            if answer == expected == -1:
                results["correct refusals"] += 1

    return results


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--massive", type=Path, help="Also test word labels on MASSIVE 1.0")
    parser.add_argument("--cutoffs", nargs="+", type=float, default=[0.6])

    return parser.parse_args()


def _run_checks(args: argparse.Namespace) -> WordLabels:
    """Score both judges at each batch size and return the word-label judge."""
    backend = OpenAICompatBackend(base_url=args.url, model=args.model)
    alternate = WordLabels(backend)

    # wanna-split: ignore[WS208]  # the helper is already this check loop
    for judge in (LocalLLM(backend), alternate):
        for size in (1, 3):
            print(type(judge).__name__, "questions per call", size, check(judge, size), flush=True)

        print("Backend failures", judge.stats)

    return alternate


def _run_massive(alternate: WordLabels, args: argparse.Namespace) -> None:
    """Grade the MASSIVE rows with word labels at each similarity cutoff."""
    for cutoff in args.cutoffs:
        calls = len(alternate.latency_ms["judge"])

        with patch.object(phrases, "_MIN_SIMILARITY", cutoff):
            counts = Counter(r["grade"] for r in rows(args.massive, judge=alternate))

        print("Cutoff", cutoff, counts, "calls", len(alternate.latency_ms["judge"]) - calls)
        print("Backend failures", alternate.stats, flush=True)


def main() -> None:
    """Run the judge checks and, if asked, the MASSIVE ones."""
    args = _parse_args()

    alternate = _run_checks(args)

    if args.massive:
        _run_massive(alternate, args)


if __name__ == "__main__":
    main()
