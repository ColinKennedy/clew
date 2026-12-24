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

import argparse
import re
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np

from clew import _korean
from clew._korean import commands, is_korean
from clew._phrase_text import normal
from clew.evaluation import load_cases
from clew.index import SearchIndex
from clew.loader import load_library
from clew.phrases import PhraseMatch
from clew.planning import Planner
from clew.ranking import RankingConfig
from clew.thresholds import _load_host

from .korean_host import TUNING, WRITTEN, grade, scenarios

MODEL = "google/embeddinggemma-300m"
PROMPT = "task: sentence similarity | query: "
_ID = re.compile(r"[A-Za-z]+_sh\d+_[a-z]+|sh\d{4}|ORBIT", re.IGNORECASE)
_SAMPLE = {"task": "ORBIT_sh0040_anim", "shot": "sh0040", "project": "ORBIT", "body": "lighting"}


def record_ids(text):
    """The IDs in a text by kind. A command and its example must name the same kinds."""
    kinds = {}
    for found in _ID.finditer(text):
        kind = "task" if found[0].count("_") > 1 else "shot"
        kinds[kind if "sh" in found[0].casefold() else "project"] = found[0]
    return kinds


def topic(text):
    found = _korean.topic(text)
    return found[0] if found else None


def _filled(phrase):
    sample = {**_SAMPLE, "body": "조명"} if is_korean(phrase) else _SAMPLE
    return re.sub(r"<(\w+)>", lambda m: sample.get(m[1], m[1]), phrase)


def encoder(name, prompt):
    from fastembed import TextEmbedding

    if prompt is None:
        prompt = PROMPT if name == MODEL else ""
    if name in {model["model"] for model in TextEmbedding.list_supported_models()}:
        model = TextEmbedding(name, threads=8)
        return lambda texts: model.embed([prompt + text for text in texts])
    from sentence_transformers import SentenceTransformer

    other = SentenceTransformer(name)
    return lambda texts: other.encode([prompt + text for text in texts])


class Matcher:
    def __init__(self, library, same, embed, refused, lines="en"):
        rows = [
            (f"{name}/{step.id}", phrase)
            for name, scenario in library.items() for step in scenario.steps
            for language, phrase in [("en", normal(p)) for p in step.phrases] + [*step.examples]
            if lines in (language, "both")
        ]
        self.refs, self.phrases = zip(*rows, strict=True)
        filled = [_filled(phrase) for phrase in self.phrases]
        self.kinds = [record_ids(text).keys() for text in filled]
        self.embed, self.examples, self.same = embed, embed(filled), same
        self.refused, self.refusals = np.array(refused), embed(refused)

    def match(self, request):
        """The nearest example of every command, and the least certain command's two scores."""
        matches, scores, others = [], [], self.refusals[self.refused != request]
        for text in commands(request):
            ids, body = record_ids(text), topic(text)
            fits = np.array([
                kinds == ids.keys() and (body is not None if "<body>" in phrase
                                         else not _korean._QUOTED.search(text))
                for kinds, phrase in zip(self.kinds, self.phrases, strict=True)
            ])
            if not fits.any():
                return None, (0.0, 0.0)
            vector = self.embed([text])[0]
            near = np.where(fits, self.examples @ vector, -1.0)
            i = int(near.argmax())
            scores.append((near[i], near[i] - float((others @ vector).max())))
            values = {
                name: body if name == "body" else ids[name]
                for name in re.findall(r"<(\w+)>", self.phrases[i])
            }
            matches.append(PhraseMatch(self.refs[i], text, self.phrases[i], values))
        return tuple(matches), tuple(np.min(scores, axis=0))


def fit(x, y):
    """Logistic regression with a small penalty."""
    mean, spread = x.mean(0), x.std(0) + 1e-9
    z = np.c_[(x - mean) / spread, np.ones(len(x))]
    w, penalty = np.zeros(z.shape[1]), np.diag([1.0] * x.shape[1] + [0.0])
    for _ in range(60):
        p = 1 / (1 + np.exp(-z @ w))
        w -= np.linalg.solve((z.T * (p * (1 - p))) @ z + penalty, z.T @ (p - y) + penalty @ w)
    return lambda a: 1 / (1 + np.exp(-np.c_[(a - mean) / spread, np.ones(len(a))] @ w))


def confidence(x, y, usable, tuning, folds=5):
    """A tuning request is scored by a fit that did not include it."""
    out, train = np.full(len(x), -1.0), np.flatnonzero(tuning & usable)
    fold = np.random.default_rng(0).permutation(len(train)) % folds
    for k in range(folds):
        out[train[fold == k]] = fit(x[train[fold != k]], y[train[fold != k]])(x[train[fold == k]])
    held = np.flatnonzero(~tuning & usable)
    out[held] = fit(x[train], y[train])(x[held])
    return out


BAD = ("wrong", "acted on an unsupported request")


def summary(outcomes):
    count = Counter(outcomes)
    bad = sum(count[name] for name in BAD)
    supported = count["right"] + count["missed"] + count["wrong"]
    return f"{count['right']}/{supported} right, {bad}/{count.total()} wrong actions"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--scenarios", type=Path, default=Path("scenarios"))
    parser.add_argument("--requests", type=Path, default=Path("checks/korean"))
    parser.add_argument("--same", action="append", default=[], metavar="STEP=STEP")
    parser.add_argument("--model", default=MODEL,
                        help="a fastembed model, or any other with sentence-transformers installed")
    parser.add_argument("--prompt", help="text the model expects before each command")
    parser.add_argument("--lines", choices=("en", "ko", "both"), default="en",
                        help="the example lines the model compares with")
    parser.add_argument("--allow", type=int, nargs="+", default=[0, 2, 5],
                        help="wrong actions allowed on tuning requests when choosing the cutoff")
    args = parser.parse_args()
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
        for path in files for host_case in load_cases(path)
    ]
    tuning = np.array([tuned for _, tuned in cases])
    requests = [unicodedata.normalize("NFC", case.request) for case, _ in cases]
    written = np.array([path.stem == WRITTEN for path in files for _ in load_cases(path)])
    encode, saved = encoder(args.model, args.prompt), {}

    def embed(texts):
        if fresh := [text for text in dict.fromkeys(texts) if text not in saved]:
            for text, vector in zip(fresh, encode(fresh), strict=True):
                saved[text] = vector / np.linalg.norm(vector)
        return np.array([saved[text] for text in texts])

    refused = [r for r, (case, tuned) in zip(requests, cases, strict=True) if tuned and case.reject]
    embed(sorted({part for request in requests for part in [request, *commands(request)]}))
    matcher = Matcher(library, same, embed, refused, args.lines)
    planner = Planner(
        library, SearchIndex.build(library), RankingConfig(use_meaning=False),
        itemizer=type("Whole", (), {"itemize": staticmethod(lambda request: [request])})(),
        resolve_phrase=host.resolve_phrase, text_slots=host.text_slots,
    )
    index, rules = planner._phrases, planner._phrases.match

    def outcome(case, state, matches):
        index.match = rules if matches == "rules" else lambda *_, **__: matches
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
    authored, nearest, nothing = map(np.array, (authored, nearest, nothing))
    usable = np.array(usable)
    sure = confidence(np.array(scores), (nearest == "right").astype(float), usable, tuning)
    explained = np.isin(authored, ["right", *BAD])
    setups = {"example lines": authored}
    for allowed in args.allow:
        wrong = np.sort(sure[tuning & np.isin(nearest, BAD)])[::-1]
        cutoff = wrong[allowed] if len(wrong) > allowed else 0.0
        model = np.where(sure > cutoff, nearest, nothing)
        setups[f"model, {allowed} wrong allowed in tuning"] = model
        setups[f"example lines, then model, {allowed}"] = np.where(explained, authored, model)
    for name, outcomes in setups.items():
        print(f"{name:36s} tuning {summary(outcomes[tuning]):34s} "
              f"held back {summary(outcomes[~tuning & ~written]):34s} "
              f"new {summary(outcomes[written])}")


if __name__ == "__main__":
    main()
