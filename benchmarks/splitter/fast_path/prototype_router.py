"""Local capability classifier with explicit negative examples and a calibrated abstain band."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


from collections import defaultdict
from pathlib import Path

import numpy as np
from benchmarks.splitter.e2e import pipeline

from clew.index import Embedder
from clew.loader import load_library

from .authored_router import CapabilityStep, identifier_shape, normalized, tokens

HERE = Path(__file__).resolve().parent
REFUSE = "<unsupported>"
DEVELOPMENT_SETS = ("dev", "near-miss", "paraphrase")


class Router:
    """Classify text into a capability or a refusal by similarity to labelled examples."""
    def _development_labels(self) -> defaultdict[str, set[str]]:
        """Map each masked development intent to the capabilities it accepts."""
        labels: defaultdict[str, set[str]] = defaultdict(set)

        for name in DEVELOPMENT_SETS:
            for case in pipeline.load_set(name):
                for text, accepted in zip(case.intents, case.accept, strict=True):
                    labels[mask(text)].update(self.labels(accepted))

        return labels

    def __init__(self, scenarios: Path | str) -> None:
        """Build the labelled examples from the scenarios and embed them."""
        library = load_library(scenarios)
        self.ref = {
            f"{scenario}/{step.id}": cap.phrase
            for scenario, spec in library.items()
            for step in spec.steps
            if (cap := cast(CapabilityStep, step).capability)
        }
        labels = self._development_labels()

        self.dev = {t: frozenset(ls) for t, ls in labels.items() if t and ls}

        for spec in library.values():
            for step in spec.steps:
                if cap := cast(CapabilityStep, step).capability:
                    for sample in (cap.phrase, *(text for text, _ in cap.examples)):
                        labels[mask(sample)].add(cap.phrase)

        self.labels_by_text = {t: frozenset(ls) for t, ls in labels.items() if t and ls}
        self.texts = sorted(self.labels_by_text)
        self.y = np.array(sorted(set().union(*self.labels_by_text.values())))
        self.samples = np.array([[k in self.labels_by_text[t] for k in self.y] for t in self.texts])
        self.grams = [grams(t) for t in self.texts]
        self.model = Embedder()
        self.vectors = self.model.embed_documents(self.texts)

    def labels(self, refs: Sequence[str]) -> set[str]:
        """Return the capability phrases of the refs, or the refusal label for none."""
        return {self.ref[ref] for ref in refs if ref in self.ref} if refs else {REFUSE}

    def ranks(
        self, texts: list[str], *, leave_normalized_out: bool = False
    ) -> Iterator[dict[float, tuple[str, float, float]]]:
        """Yield top class and confidence for each fixed lexical/semantic mixture."""
        vecs = self.model.embed_documents(texts)
        meaning = vecs @ self.vectors.T
        query_grams = [grams(t) for t in texts]

        for i, (text, gs) in enumerate(zip(texts, query_grams, strict=True)):
            ls = np.array([lexical(gs, g) for g in self.grams])
            scores: dict[float, tuple[str, float, float]] = {}

            for weight in (0.0, 0.25, 0.5):
                row = meaning[i] * (1 - weight) + ls * weight

                if leave_normalized_out:
                    row[np.array([t == text for t in self.texts])] = -1.0

                best = np.max(np.where(self.samples, row[:, None], -1.0), axis=0)
                top = np.argsort(-best, kind="stable")[:2]
                a, b = top
                scores[weight] = (str(self.y[a]), float(best[a]), float(best[a] - best[b]))

            yield scores


def mask(text: str) -> str:
    """Casefold the text and mask the digits of references."""
    return " ".join(identifier_shape(w) or w.casefold() for w in normalized(tokens(text)))


def grams(text: str) -> set[str]:
    """Return the character trigrams of the text."""
    s = f" {text} "

    return {s[i : i + 3] for i in range(max(1, len(s) - 2))}


def lexical(a: set[str], b: set[str]) -> float:
    """Cosine similarity of two trigram sets."""
    return len(a & b) / (len(a) * len(b)) ** 0.5 if a and b else 0.0


def approved(rank: tuple[str, float, float], minimum: float, margin: float) -> str | None:
    """Return the label if it is confident enough to act on, else None."""
    label, score, spread = rank

    return label if label != REFUSE and score >= minimum and spread >= margin else None


def calibrate(router: Router) -> tuple[float, float, float]:
    """Choose the lexical weight, minimum score and margin on the development intents."""
    data = list(router.dev)
    ranked = list(router.ranks(data, leave_normalized_out=True))
    results = []

    for w in ranked[0]:
        points = [(r[w], router.dev[t]) for r, t in zip(ranked, data, strict=True)]

        for minimum in (0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.01):
            for margin in (0.02, 0.035, 0.05, 0.075, 0.10, 0.15, 0.20):
                accepted = [
                    (pred, gold) for row, gold in points if (pred := approved(row, minimum, margin))
                ]
                correct = sum(p in gold for p, gold in accepted)
                wrong = len(accepted) - correct
                results.append((correct, wrong, w, minimum, margin))

    correct, wrong, w, minimum, margin = max(
        (r for r in results if r[1] == 0), key=lambda r: (r[0], r[4], r[3])
    )
    print(
        f"calibration by unique normalized dev text {len(data)}, accepted "
        f"{correct} correct / {wrong} wrong, {w=} {minimum=} {margin=}"
    )

    return w, minimum, margin
