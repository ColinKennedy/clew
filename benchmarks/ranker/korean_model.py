"""Tune a multilingual meaning model for Korean requests against a host's graded cases.

Each command in a request is compared with the ``# example:`` lines in English, Korean or both
(``--lines``). ``--scenarios`` can name a folder of fully Korean files. A request runs only when
every command is confident enough. Confidence combines the best score with its lead over the
tuning requests that must be refused. Both are fitted on tuning requests, never on held-back ones.
The host's own phrase and record checks still apply. No AI is called.

This compares models and downloads the one it is given. ClewKit ships none of them. Its own
matcher, ``clew._nearest``, needs no model and can use one. Use ``clew thresholds`` to measure it.

Run from the host checkout with both packages on the path::

    python -m benchmarks.ranker.korean_model HOST.integration.thresholds:local_host
"""

from __future__ import annotations

import argparse
import re
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from numpy.typing import NDArray

    from clew.evaluation import Case
    from clew.model import ObservedState, Scenario

import numpy as np

from clew import _korean
from clew._korean import commands, is_korean
from clew._phrase_text import normal
from clew.config import RankingConfig
from clew.evaluation import load_cases
from clew.index import SearchIndex
from clew.loader import load_library
from clew.phrases import PhraseMatch
from clew.planning import Planner
from clew.thresholds import _load_host

from .korean_host import TUNING, WRITTEN, grade, scenarios

Numeric = np.float64 | np.float32 | np.float16 | np.int8 | np.int32 | np.int64

MODEL = "google/embeddinggemma-300m"
PROMPT = "task: sentence similarity | query: "
_ID = re.compile(r"[A-Za-z]+_sh\d+_[a-z]+|sh\d{4}|ORBIT", re.IGNORECASE)
_SAMPLE = {"task": "ORBIT_sh0040_anim", "shot": "sh0040", "project": "ORBIT", "body": "lighting"}

BAD = ("wrong", "acted on an unsupported request")


class Matcher:
    """Match requests to steps by embedding similarity, with refusal examples."""
    def __init__(
        self,
        library: Mapping[str, Scenario],
        same: Mapping[str, str],
        embed: Callable[[Sequence[str]], NDArray[Numeric]],
        refused: list[str],
        lines: str = "en",
    ) -> None:
        """Embed the phrases of every step and the refused requests."""
        rows = [
            (f"{name}/{step.id}", phrase)
            for name, scenario in library.items()
            for step in scenario.steps
            for language, phrase in [("en", normal(p)) for p in step.phrases] + [*step.examples]
            if lines in (language, "both")
        ]
        self.refs, self.phrases = zip(*rows, strict=True)
        filled = [_filled(phrase) for phrase in self.phrases]
        self.kinds = [record_ids(text).keys() for text in filled]
        self.embed, self.examples, self.same = embed, embed(filled), same
        self.refused, self.refusals = np.array(refused), embed(refused)

    def match(self, request: str) -> tuple[tuple[PhraseMatch, ...] | None, tuple[float, float]]:
        """The nearest example of every command, and the least certain command's two scores."""
        matches, scores, others = [], [], self.refusals[self.refused != request]

        for text in commands(request):
            ids, body = record_ids(text), topic(text)
            fits = np.array(
                [
                    kinds == ids.keys()
                    and (
                        body is not None if "<body>" in phrase else not _korean._QUOTED.search(text)
                    )
                    for kinds, phrase in zip(self.kinds, self.phrases, strict=True)
                ]
            )

            if not fits.any():
                return None, (0.0, 0.0)

            vector = self.embed([text])[0]
            near = np.where(fits, self.examples @ vector, -1.0)
            i = int(near.argmax(axis=0))
            scores.append((float(near[i]), float(near[i] - (others @ vector).max())))
            values: dict[str, str] = {}

            for name in re.findall(r"<(\w+)>", self.phrases[i]):
                if name == "body":
                    if body is None:
                        raise ValueError(
                            f"Phrase {self.phrases[i]!r} needs a body, but the request has none."
                        )

                    values[name] = body
                else:
                    values[name] = ids[name]

            matches.append(PhraseMatch(self.refs[i], text, self.phrases[i], values))

        lowest = np.min(scores, axis=0)

        return tuple(matches), (float(lowest[0]), float(lowest[1]))


def record_ids(text: str) -> dict[str, str]:
    """The IDs in a text by kind. A command and its example must name the same kinds."""
    kinds = {}

    for found in _ID.finditer(text):
        kind = "task" if found[0].count("_") > 1 else "shot"
        kinds[kind if "sh" in found[0].casefold() else "project"] = found[0]

    return kinds


def topic(text: str) -> str | None:
    """Return the topic the Korean helper finds in the text, if any."""
    found = _korean.topic(text)

    return found[0] if found else None


def _filled(phrase: str) -> str:
    sample = {**_SAMPLE, "body": "조명"} if is_korean(phrase) else _SAMPLE

    return re.sub(r"<(\w+)>", lambda m: sample.get(m[1], m[1]), phrase)


def encoder(
    name: str, prompt: str | None
) -> Callable[[Sequence[str]], Iterable[NDArray[Numeric]]]:
    """Load an embedding model with fastembed, or sentence-transformers if unsupported."""
    # NOTE: `fastembed` loads ONNX Runtime, which is slow; only embedding with a model needs it.
    from fastembed import TextEmbedding

    if prompt is None:  # colint: ignore[API-006] - "" is not None
        prompt = PROMPT if name == MODEL else ""

    if name in {model["model"] for model in TextEmbedding.list_supported_models()}:
        model = TextEmbedding(name, threads=8)

        return lambda texts: model.embed([prompt + text for text in texts])

    # NOTE: `sentence_transformers` is not a project dependency; only this code path needs it.
    from sentence_transformers import SentenceTransformer

    other = SentenceTransformer(name)

    return lambda texts: other.encode([prompt + text for text in texts])


def fit(
    x: NDArray[np.float64], y: NDArray[np.float64]
) -> Callable[[NDArray[np.float64]], NDArray[np.float64]]:
    """Logistic regression with a small penalty."""
    mean, spread = x.mean(0), x.std(0) + 1e-9
    z = np.c_[(x - mean) / spread, np.ones(len(x))]
    w, penalty = np.zeros(z.shape[1]), np.diag(np.array([1.0] * x.shape[1] + [0.0]))

    for _ in range(60):
        p = 1 / (1 + np.exp(-z @ w))
        w -= np.linalg.solve((z.T * (p * (1 - p))) @ z + penalty, z.T @ (p - y) + penalty @ w)

    return lambda a: 1 / (1 + np.exp(-np.c_[(a - mean) / spread, np.ones(len(a))] @ w))


def confidence(
    x: NDArray[np.float64],
    y: NDArray[np.float64],
    usable: NDArray[np.bool_],
    tuning: NDArray[np.bool_],
    folds: int = 5,
) -> NDArray[np.float64]:
    """A tuning request is scored by a fit that did not include it."""
    out, train = np.full(len(x), -1.0), np.flatnonzero(tuning & usable)
    fold = np.random.default_rng(0).permutation(len(train)) % folds

    for k in range(folds):
        out[train[fold == k]] = fit(x[train[fold != k]], y[train[fold != k]])(x[train[fold == k]])

    held = np.flatnonzero(~tuning & usable)
    out[held] = fit(x[train], y[train])(x[held])

    return out


def summary(outcomes: Iterable[str]) -> str:
    """Format how many requests were right and how many caused a wrong action."""
    count = Counter(outcomes)
    bad = sum(count[name] for name in BAD)
    supported = count["right"] + count["missed"] + count["wrong"]

    return f"{count['right']}/{supported} right, {bad}/{count.total()} wrong actions"


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--scenarios", type=Path, default=Path("scenarios"))
    parser.add_argument("--requests", type=Path, default=Path("checks/korean"))
    parser.add_argument("--same", action="append", default=[], metavar="STEP=STEP")
    parser.add_argument(
        "--model",
        default=MODEL,
        help="a fastembed model, or any other with sentence-transformers installed",
    )
    parser.add_argument("--prompt", help="text the model expects before each command")
    parser.add_argument(
        "--lines",
        choices=("en", "ko", "both"),
        default="en",
        help="the example lines the model compares with",
    )
    parser.add_argument(
        "--allow",
        type=int,
        nargs="+",
        default=[0, 2, 5],
        help="wrong actions allowed on tuning requests when choosing the cutoff",
    )

    return parser.parse_args()


def main() -> None:
    """Compare the embedding matcher with the written rules on the request files."""
    args = _parse_args()
    same = dict(pair.split("=") for pair in args.same)
    host = _load_host(args.host)

    with tempfile.TemporaryDirectory() as work:
        library = load_library(
            scenarios(args.scenarios, Path(work) / "library", examples=True),
            vocabulary=host.vocabulary,
        )

    files = sorted(args.requests.glob("*.feature"))
    cases = [
        (host_case, path.stem in TUNING and not host_case.holdout)
        for path in files
        for host_case in load_cases(path)
    ]
    tuning = np.array([tuned for _, tuned in cases])
    requests = [unicodedata.normalize("NFC", case.request) for case, _ in cases]
    written = np.array([path.stem == WRITTEN for path in files for _ in load_cases(path)])
    encode = encoder(args.model, args.prompt)
    saved: dict[str, NDArray[Numeric]] = {}

    def embed(texts: Sequence[str]) -> NDArray[Numeric]:
        if fresh := [text for text in dict.fromkeys(texts) if text not in saved]:
            for text, vector in zip(fresh, encode(fresh), strict=True):
                saved[text] = vector / np.linalg.norm(vector)

        return np.array([saved[text] for text in texts])

    refused = [r for r, (case, tuned) in zip(requests, cases, strict=True) if tuned and case.reject]
    embed(sorted({part for request in requests for part in [request, *commands(request)]}))
    matcher = Matcher(library, same, embed, refused, args.lines)
    planner = Planner(
        library,
        SearchIndex.build(library),
        RankingConfig(use_meaning=False),
        itemizer=type("Whole", (), {"itemize": staticmethod(lambda request: [request])})(),
        resolve_phrase=host.resolve_phrase,
        text_slots=host.text_slots,
    )
    index = planner._phrases

    if index is None:
        raise RuntimeError("The planner has no phrase index.")

    def outcome(
        case: Case, state: ObservedState, matches: tuple[PhraseMatch, ...] | Literal["rules"] | None
    ) -> str:
        if matches == "rules":
            plan = planner.plan_request(case.request, state)
        else:
            with patch.object(index, "match", return_value=matches):
                plan = planner.plan_request(case.request, state)

        row = {"expected": [r for r in case.expected if r != "GAP"], "actual": plan.path}

        return grade(row, same)

    authored, nearest, nothing, scores, usable = [], [], [], [], []

    for (case, _), request in zip(cases, requests, strict=True):
        state = host.observe(case) if host.observe else case.state
        matches, score = matcher.match(request)
        authored.append(outcome(case, state, "rules"))
        nearest.append(outcome(case, state, matches))
        nothing.append(outcome(case, state, None))
        scores.append(score)
        usable.append(matches is not None)

    authored_array, nearest_array, nothing_array = map(np.array, (authored, nearest, nothing))
    usable_array = np.array(usable)
    sure = confidence(
        np.array(scores), (nearest_array == "right").astype(float), usable_array, tuning
    )
    explained = np.isin(authored_array, ["right", *BAD])
    setups = {"example lines": authored_array}

    for allowed in args.allow:
        wrong = np.sort(sure[tuning & np.isin(nearest_array, BAD)])[::-1]
        cutoff = wrong[allowed] if len(wrong) > allowed else 0.0
        model = np.where(sure > cutoff, nearest_array, nothing_array)
        setups[f"model, {allowed} wrong allowed in tuning"] = model
        setups[f"example lines, then model, {allowed}"] = np.where(explained, authored_array, model)

    for name, outcomes in setups.items():
        print(
            f"{name:36s} tuning {summary(outcomes[tuning]):34s} "
            f"held back {summary(outcomes[~tuning & ~written]):34s} "
            f"new {summary(outcomes[written])}"
        )


if __name__ == "__main__":
    main()
