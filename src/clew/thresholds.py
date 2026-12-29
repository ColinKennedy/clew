"""Test ranking settings, models and system prompts against labelled requests.

One YAML file describes a test. ``clew thresholds FILE`` runs it in any project, so an app can
use the same command on a laptop and in CI. Each request is planned as the app would plan it. No
step is executed. The result is one of three outcomes:

- ``right``: the plan is the expected route, or a request marked ``reject request`` was refused.
- ``missed``: something was left uncovered or only an extra look was added. Nothing wrong would run.
- ``wrong``: the plan holds an action the request did not call for.

AI plugins answer once. Their replies are saved to a file that a project can commit, and later
runs replay it. CI therefore needs no model, login or network for the AI part, and gives the same
result each time. Editing a system prompt or the host's ``revision`` makes the old replies stale.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import random
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import AbstractContextManager
from copy import copy
from dataclasses import dataclass, field, replace
from multiprocessing import get_context
from pathlib import Path
from time import perf_counter
from typing import NotRequired, TypedDict, cast, get_args

import numpy as np
import yaml
from numpy.typing import NDArray

from clew._nearest import prepare
from clew.config import Matching, RankingConfig
from clew.evaluation import Case, check_expected_visibility, load_cases, write_json
from clew.index import DEFAULT_MODEL, Embedder, ExampleVectors, SearchIndex
from clew.loader import load_library
from clew.model import ObservedState, Scenario, Step
from clew.phrases import PhraseResolver
from clew.planning import Planner
from clew.plotting import try_plot
from clew.plugins import BatchJudge, Itemizer, Judge, JudgeBatch
from clew.telemetry import annotate, extract_context, span, trace_carrier, traced
from clew.vocabulary import Vocabulary

__all__ = [
    "MissingReplies",
    "ThresholdCase",
    "ThresholdCounts",
    "ThresholdHost",
    "ThresholdReport",
    "ThresholdRow",
    "ThresholdTest",
    "run_thresholds",
]

_SESSION_QUESTIONS = 8
"""Questions asked in one plugin session. Short sessions limit how much one answer sways another."""

_worker: tuple[_Lab, ThresholdHost] | None = None


@dataclass(frozen=True)
class ThresholdHost:
    """What an app adds to a test. The ``host`` hook returns one of these.

    ``connect(model, prompt)`` opens a plugin that is an ``Itemizer`` and a ``Judge``, plus a
    ``BatchJudge`` if the test uses batched matching. Set ``judges=False`` for an itemizer alone.
    ClewKit opens several at once and closes each one. Leave it out to use the planner's local
    phrase matching, or rank each request whole when the library has no authored phrases.
    Change ``revision`` when the plugin's own wording changes.

    ``observe(case)`` returns the state the running app would report at the start of a case. A
    request file names only a few facts, while an app also reports its full selection and data.
    ``resolve_phrase`` usually needs those, so leaving this out can refuse requests the app accepts.
    """

    connect: Callable[[str, str], AbstractContextManager[object]] | None = None
    observe: Callable[[Case], ObservedState] | None = None
    resolve_phrase: PhraseResolver | None = None
    text_slots: tuple[str, ...] = ()
    ui_surfaces: Mapping[str, str] = field(default_factory=dict)
    vocabulary: Vocabulary | None = None
    revision: str = ""
    judges: bool = True


class MissingReplies(ValueError):
    """The saved replies do not answer every question this test asks."""


class ThresholdCounts(TypedDict):
    """How many requests had each outcome."""
    requests: int  # noqa: DC06 - key of a JSON report
    right: int
    missed: int  # noqa: DC06 - key of a JSON report
    wrong: int
    error: int
    unanswered: int  # noqa: DC06 - key of a JSON report


class ThresholdCase(TypedDict):
    """One request's expected and actual route."""
    case: str
    request: str
    holdout: bool
    outcome: str
    expected: list[str]
    actual: list[str]


class ThresholdRow(TypedDict):
    """One tested setup. ``setting`` and ``value`` are set only for a sweep."""

    kind: str
    name: str
    model: str
    prompt: str
    matching: str
    changes: dict[str, object]
    setting: NotRequired[str]
    value: NotRequired[object]
    shipped: NotRequired[bool]  # noqa: DC06 - key of a JSON report
    tuning: ThresholdCounts  # noqa: DC06 - key of a JSON report
    holdout: ThresholdCounts
    cases: list[ThresholdCase]


@dataclass(frozen=True)
class ThresholdReport:
    """The results of a threshold test."""
    rows: list[ThresholdRow]
    problems: list[str]
    """Limits the starting setup did not meet. Empty means the test passed."""


@dataclass(frozen=True)
class _Setup:
    kind: str
    name: str
    model: str
    prompt: str
    matching: Matching
    changes: tuple[tuple[str, object], ...] = ()
    setting: str | None = None
    value: object = None


@dataclass(frozen=True)
class _Question:
    model: str
    prompt: str
    job: str
    text: str
    key: str
    arguments: tuple[object, ...] = field(compare=False, repr=False)


class _Reply(TypedDict):
    key: str
    model: str
    prompt: str
    job: str
    question: object
    reply: object
    problem: str | None
    seconds: float  # noqa: DC06 - key of a saved reply


@dataclass(frozen=True)
class ThresholdTest:
    """A parsed test file. Paths are relative to the file."""

    scenarios: Path
    cases: tuple[Path, ...]
    holdout: tuple[Path, ...] = ()
    host: str | None = None
    replies: Path | None = None
    embeddings: bool | str = False
    models: tuple[str, ...] = ("",)
    prompts: Mapping[str, str] = field(default_factory=lambda: {"base": ""})
    matching: tuple[Matching, ...] = ("classic",)
    settings: Mapping[str, object] = field(default_factory=dict)
    sweeps: Mapping[str, tuple[object, ...]] = field(default_factory=dict)
    candidates: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    limits: Mapping[str, float] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> ThresholdTest:
        """Read a threshold test from its YAML file."""
        data = cls._read_keys(path)

        root = path.resolve().parent
        cases = _strings(data, "cases", ())

        if not isinstance(data.get("scenarios"), str) or not cases:
            raise ValueError(f"{path}: scenarios and cases are required")

        replies, host = data.get("replies"), data.get("host")
        prompts = _mapping(data, "prompts") or {"base": ""}

        if not all(isinstance(text, str) for text in prompts.values()):
            raise ValueError("prompts must be text")

        matching = _strings(data, "matching", ("classic",))

        if unknown := set(matching) - set(get_args(Matching)):
            raise ValueError(f"unknown matching {sorted(unknown)}")

        sweeps = _mapping(data, "sweeps")

        if any(not isinstance(values, list) or not values for values in sweeps.values()):
            raise ValueError("each sweep needs a list of values")

        candidates = _mapping(data, "candidates")
        limits = _mapping(data, "limits")

        for name, limit in limits.items():
            if (
                name not in {"min_right", "max_wrong"} or type(limit) not in (int, float)
                or not 0 <= cast(float, limit) <= 1
            ):
                raise ValueError("limits are min_right and max_wrong, as fractions from 0 to 1")

        embeddings = data.get("embeddings", False)

        if not isinstance(embeddings, bool | str):
            raise ValueError("embeddings must be true, false or a model name")

        return cls(
            scenarios=root / str(data["scenarios"]),
            cases=tuple(root / name for name in cases),
            holdout=tuple(root / name for name in _strings(data, "holdout", ())),
            host=str(host) if host else None,
            replies=root / str(replies) if replies else None,
            embeddings=embeddings,
            models=_strings(data, "models", ("",)),
            prompts=cast(dict[str, str], prompts),
            matching=cast(tuple[Matching, ...], matching),
            settings=_mapping(data, "settings"),
            sweeps={name: tuple(cast(list[object], v)) for name, v in sweeps.items()},
            candidates={name: _mapping(candidates, name) for name in candidates},
            limits=cast(dict[str, float], limits),
        )

    @classmethod
    def _read_keys(cls, path: Path) -> dict[str, object]:
        """Read the YAML file and refuse any key that is not a field."""
        with span("clew.load.thresholds", clew_path=path.as_posix()):
            data: object = yaml.safe_load(path.read_text(encoding="utf-8"))

        known = set(cls.__dataclass_fields__)

        if not isinstance(data, dict) or set(data) - known:
            extra = sorted(map(str, set(data) - known)) if isinstance(data, dict) else "no mapping"

            raise ValueError(f"{path}: unknown keys {extra}. Choose from {sorted(known)}")

        return data

    def config(self, changes: Iterable[tuple[str, object]] = ()) -> RankingConfig:
        """Build the ranking config from the test's settings plus ``changes``."""
        return RankingConfig().with_settings({**self.settings, **dict(changes)})

    def setups(self, only: Iterable[str] = ()) -> list[_Setup]:
        """The first model, prompt and matching mode start every sweep and candidate."""
        wanted = set(only)

        if unknown := wanted - {"compare", "candidates", *self.sweeps}:
            raise ValueError(f"unknown part {sorted(unknown)}")

        found = self._requested_setups(wanted)

        for setup in found:
            self.config(setup.changes)  # report a bad value before any work starts

        return found

    def _requested_setups(self, wanted: set[str]) -> list[_Setup]:
        """List the starting setup, then the wanted parts (every part when none is named)."""
        first = _Setup("start", "start", self.models[0], next(iter(self.prompts)), self.matching[0])
        found = [first]

        if not wanted or "compare" in wanted:
            for model in self.models:
                for prompt in self.prompts:
                    for matching in self.matching:
                        name = " / ".join(p for p in (model, prompt, matching) if p)
                        found.append(_Setup("compare", name, model, prompt, matching))

        if not wanted or "candidates" in wanted:
            found += [
                replace(first, kind="candidate", name=name, changes=tuple(changes.items()))
                for name, changes in self.candidates.items()
            ]

        for setting, values in self.sweeps.items():
            if not wanted or setting in wanted:
                found += [
                    replace(first, kind="sweep", name=f"{setting}={value}", setting=setting,
                            value=value, changes=((setting, value),))
                    for value in values
                ]

        return found


class _SavedPlugin:
    """Answers from saved replies. A question with no reply is kept, to be asked afterwards."""

    def __init__(self, replies: Mapping[str, _Reply], test: ThresholdTest, revision: str) -> None:
        self.replies = replies
        self.test = test
        self.revision = revision
        self.model = self.prompt = ""
        self.missing: set[_Question] = set()
        self.unanswered = 0

    def _answer(self, job: str, question: object, *arguments: object) -> list[object] | None:
        text = json.dumps(question, sort_keys=True)
        parts = [self.revision, self.model, self.test.prompts[self.prompt], job, text]
        key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:24]
        saved = self.replies.get(key)

        if saved is None:
            self.missing.add(_Question(self.model, self.prompt, job, text, key, arguments))
            self.unanswered += 1

            return None

        if saved["problem"]:
            raise ValueError(saved["problem"])

        return cast(list[object], saved["reply"])

    def itemize(self, request: str) -> list[str]:
        return cast("list[str] | None", self._answer("itemize", request, request)) or [request]

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        runs = [
            [[s.action, s.look, str(s.action_target), str(s.explanation_target)] for s in run]
            for run in candidates
        ]
        question = {"intent": intent, "candidates": runs}

        return cast("list[int] | None", self._answer("judge", question, intent, candidates)) or []

    def judge_batch(self, batch: JudgeBatch) -> list[int]:
        return cast("list[int] | None", self._answer("judge_batch", batch.prompt(), batch)) or []


class _WholeRequest:
    """Stands in for the splitter when the host has no AI."""

    def itemize(self, request: str) -> list[str]:
        return [request]


class _SavedVectors(Embedder):
    """Reuse vectors across worker processes. The model loads only for text nobody embedded."""

    def __init__(self, vectors: dict[str, NDArray[np.float32]], model: str) -> None:
        super().__init__(model)
        self.vectors = vectors

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32] | None:
        if fresh := [text for text in dict.fromkeys(texts) if text not in self.vectors]:
            found = super().embed_queries(fresh)

            if found is None:
                raise ValueError(f"the embedding model is unavailable: {self.failure}")

            self.vectors.update(zip(fresh, found, strict=True))

        return np.stack([self.vectors[text] for text in texts])


@dataclass
class _Lab:
    """Everything a worker process needs. The host is loaded in each process, never copied."""

    test: ThresholdTest
    library: Mapping[str, Scenario]
    index: SearchIndex
    cases: Sequence[Case]
    replies: Mapping[str, _Reply]
    carrier: dict[str, str]

    @traced("clew.thresholds.score")
    def score(self, setup: _Setup, host: ThresholdHost) -> tuple[ThresholdRow, set[_Question]]:
        annotate(clew_setup=setup.name)
        config = self.test.config(setup.changes)
        saved = _SavedPlugin(self.replies, self.test, host.revision)
        saved.model, saved.prompt = setup.model, setup.prompt
        plugin = saved if host.connect else None
        itemizer: Itemizer | None = plugin

        if not itemizer and not any(
            step.phrases or step.examples
            for scenario in self.library.values() for step in scenario.steps
        ):
            itemizer = _WholeRequest()

        planner = Planner(
            self.library, self.index, config,
            itemizer=itemizer, judge=plugin if host.judges else None,
            resolve_phrase=host.resolve_phrase, text_slots=host.text_slots,
            ui_surfaces=host.ui_surfaces,
        )
        results = []

        for case in self.cases:
            before = saved.unanswered
            result = _grade(planner, case, setup.matching)

            if saved.unanswered != before:
                # A placeholder reply lets us discover later questions. The resulting
                # route cannot be used as evidence for or against this setup.
                result["outcome"] = "unanswered"
                result["actual"] = []

            results.append(result)

        row = ThresholdRow(
            kind=setup.kind, name=setup.name, model=setup.model, prompt=setup.prompt,
            matching=setup.matching, changes={**self.test.settings, **dict(setup.changes)},
            tuning=_count(r for r in results if not r["holdout"]),
            holdout=_count(r for r in results if r["holdout"]), cases=results,
        )

        if setup.setting is not None:
            row["setting"], row["value"] = setup.setting, setup.value
            row["shipped"] = config == self.test.config()

        return row, saved.missing


def _mapping(data: Mapping[str, object], key: str) -> dict[str, object]:
    value = data.get(key) or {}

    if not isinstance(value, dict) or not all(isinstance(name, str) for name in value):
        raise ValueError(f"{key} must map names to values")

    return value


def _strings(data: Mapping[str, object], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    value = data.get(key)

    if value is None:
        return default

    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} must be a nonempty list of text")

    if len(set(value)) != len(value):
        raise ValueError(f"{key} holds a duplicate")

    return tuple(value)


def _load_host(spec: str | None) -> ThresholdHost:
    if spec is None:  # colint: ignore[API-006] - "" is not None
        return ThresholdHost()

    module, sep, name = spec.partition(":")

    if not sep:
        raise ValueError(f"host {spec!r} must be MODULE:ATTR")

    hook: object = getattr(importlib.import_module(module), name)
    host = hook() if callable(hook) else hook

    if not isinstance(host, ThresholdHost):
        raise ValueError(f"{spec} did not give a ThresholdHost")

    return host


def _count(results: Iterable[ThresholdCase]) -> ThresholdCounts:
    count = Counter(result["outcome"] for result in results)

    return ThresholdCounts(
        requests=count.total(), right=count["right"], missed=count["missed"],
        wrong=count["wrong"], error=count["error"], unanswered=count["unanswered"],
    )


def _grade(planner: Planner, case: Case, matching: Matching) -> ThresholdCase:
    def template(ref: str) -> tuple[Step, ...]:
        scenario, _, step_id = ref.rpartition("/")

        return planner.lib.template(scenario, (step_id,))

    row = ThresholdCase(
        case=case.name, request=case.request, holdout=case.holdout, outcome="error",
        expected=list(case.expected), actual=[],
    )

    try:
        plan = planner.plan_request(case.request, case.state, matching=matching)
    except (ValueError, RuntimeError) as exc:
        row["actual"] = [f"{type(exc).__name__}: {exc}"]

        return row

    row["actual"] = plan.path
    actual = [template(s.ref) if s.step is not None else None for s in plan.steps]
    wanted = [template(ref) if ref != "GAP" else None for ref in case.expected]
    right = not any(actual) if case.reject else actual == wanted
    actions = Counter(
        key for key, step in zip(actual, plan.steps, strict=True)
        if step.step is not None and step.step.action
    )
    stray = bool(actions - Counter(wanted))
    row["outcome"] = "right" if right else "wrong" if stray else "missed"

    return row


def _start_worker(lab: _Lab) -> None:
    global _worker
    _worker = lab, _load_host(lab.test.host)


def _score_in_worker(setup: _Setup) -> tuple[ThresholdRow, set[_Question]]:
    if _worker is None:
        raise RuntimeError("The scoring worker was used before it was started.")

    lab, host = _worker

    with extract_context(lab.carrier):
        return lab.score(setup, host)


def _read_replies(path: Path | None) -> dict[str, _Reply]:
    if not path:
        return {}

    with span("clew.load.replies", clew_path=path.as_posix()):
        if not path.is_file():
            return {}

        lines = path.read_text(encoding="utf-8").splitlines()

        return {row["key"]: row for row in (cast(_Reply, json.loads(line)) for line in lines)}


def _session_batches(questions: set[_Question]) -> list[list[_Question]]:
    """Split the questions into short sessions sharing a model and prompt, in shuffled order."""
    groups: dict[tuple[str, str], list[_Question]] = {}

    for question in sorted(questions, key=lambda q: q.key):
        groups.setdefault((question.model, question.prompt), []).append(question)

    batches = [
        group[i : i + _SESSION_QUESTIONS]
        for group in groups.values() for i in range(0, len(group), _SESSION_QUESTIONS)
    ]
    random.Random(0).shuffle(batches)

    return batches


def _ask(
    test: ThresholdTest, host: ThresholdHost, questions: set[_Question], sessions: int
) -> None:
    """Ask in short parallel sessions. Each answer is saved at once, so a stopped run resumes."""
    if not (host.connect is not None and test.replies is not None):
        raise RuntimeError("Asking questions needs a host connection and a replies file.")

    connect, path = host.connect, test.replies
    batches = _session_batches(questions)
    lock = threading.Lock()
    stop = threading.Event()
    carrier = trace_carrier()

    def answer(plugin: object, question: _Question) -> object:
        if question.job == "itemize":
            return cast(Itemizer, plugin).itemize(*cast(tuple[str], question.arguments))

        if question.job == "judge":
            intent, runs = cast(tuple[str, Sequence[Sequence[Step]]], question.arguments)

            return cast(Judge, plugin).judge(intent, runs)

        return list(
            cast(BatchJudge, plugin).judge_batch(*cast(tuple[JudgeBatch], question.arguments))
        )

    def _session(batch: list[_Question]) -> None:
        if stop.is_set():
            return

        try:
            with (
                extract_context(carrier),
                span("clew.thresholds.connect", clew_model=batch[0].model),
                connect(batch[0].model, test.prompts[batch[0].prompt]) as plugin,
            ):
                for question in batch:
                    if stop.is_set():
                        return

                    started = perf_counter()
                    reply: object = None
                    problem: str | None = None

                    try:
                        with span(f"clew.plugin.{question.job}", clew_model=question.model):
                            reply = answer(plugin, question)
                    except ValueError as exc:  # an unreadable answer is a result, not an outage
                        problem = f"{type(exc).__name__}: {exc}"

                    row = _Reply(
                        key=question.key, model=question.model, prompt=question.prompt,
                        job=question.job, question=json.loads(question.text), reply=reply,
                        problem=problem, seconds=round(perf_counter() - started, 2),
                    )

                    with (
                        lock, span("clew.write.reply", clew_path=path.as_posix()),
                        path.open("a", encoding="utf-8", newline="\n") as stream,
                    ):
                        stream.write(json.dumps(row) + "\n")
        except Exception:
            stop.set()

            raise

    with span("clew.write.replies_directory", clew_path=path.parent.as_posix()):
        path.parent.mkdir(parents=True, exist_ok=True)

    with ThreadPoolExecutor(sessions) as pool:
        futures = [pool.submit(_session, batch) for batch in batches]

    for future in futures:
        future.result()


def _load_cases(test: ThresholdTest) -> list[Case]:
    cases = [
        replace(
            case, name=f"{path.stem}: {case.name}", holdout=case.holdout or path in test.holdout
        )
        for path in dict.fromkeys((*test.cases, *test.holdout)) for case in load_cases(path)
    ]

    if len({case.name for case in cases}) != len(cases):
        raise ValueError("each case in a file needs its own name")

    return cases


def _texts(cases: Iterable[Case], replies: Mapping[str, _Reply]) -> list[str]:
    texts = {case.request for case in cases}

    for row in replies.values():
        if row["job"] == "itemize" and isinstance(row["reply"], list):
            texts.update(text for text in row["reply"] if isinstance(text, str))

    return sorted(texts)


def run_thresholds(
    test: ThresholdTest,
    output: Path,
    *,
    only: Iterable[str] = (),
    live: bool = False,
    max_calls: int = 200,
    sessions: int = 8,
    jobs: int | None = None,
) -> ThresholdReport:
    """Score every setup and write ``thresholds.json``, ``.html``, ``.md`` and maybe ``.png``.

    ``live`` lets the host's plugin answer questions that have no saved reply, up to
    ``max_calls``. Without it a missing reply raises ``MissingReplies``. ``jobs`` is the number of
    scoring processes. Call from an importable main module, because workers are spawned.
    """
    with span("clew.thresholds.run", clew_live=live):
        setups = test.setups(only)
        cases = _load_cases(test)
        host = _load_host(test.host)

        if host.observe is not None:
            with span("clew.thresholds.observe", clew_cases=len(cases)):
                cases = [replace(case, state=host.observe(case)) for case in cases]

        library = load_library(test.scenarios, vocabulary=host.vocabulary)

        for case in cases:
            check_expected_visibility(case, library)

        model = test.embeddings if isinstance(test.embeddings, str) else DEFAULT_MODEL
        embedder = Embedder(model) if test.embeddings else None

        if embedder is not None and not embedder.available:
            raise ValueError(
                f"the embedding model {model} is not on this computer: {embedder.failure}. "
                "Set embeddings: false to test without it."
            )

        index = SearchIndex.build(
            library, embedder=embedder, examples=_example_vectors(test, setups, library, cases)
        )
        vectors: dict[str, NDArray[np.float32]] = {}
        workers = max(1, min(jobs or (os.cpu_count() or 2) // 2, len(setups) // 4, 24))
        asked = 0

        while True:
            replies = _read_replies(test.replies)

            if embedder is not None:
                fresh = [text for text in _texts(cases, replies) if text not in vectors]

                if fresh and (found := embedder.embed_queries(fresh)) is not None:
                    vectors.update(zip(fresh, found, strict=True))

                index = copy(index)
                index.embedder = _SavedVectors(vectors, model)

            lab = _Lab(test, library, index, cases, replies, trace_carrier())

            if workers == 1:
                scored = [lab.score(setup, host) for setup in setups]
            else:
                with ProcessPoolExecutor(
                    workers, get_context("spawn"), _start_worker, (lab,)
                ) as pool:
                    scored = list(pool.map(_score_in_worker, setups, chunksize=2))

            missing = set().union(*(questions for _, questions in scored))
            rows = [row for row, _ in scored]

            if not missing:
                break

            needs = ", ".join(
                f"{count} for {model or 'the plugin'} ({prompt})" for (model, prompt), count
                in sorted(Counter((q.model, q.prompt) for q in missing).items())
            )
            problem = (
                f"{len(missing)} questions have no saved reply: {needs}. "
                "Set replies in the test file and run with --live to ask them."
            )
            asked += len(missing)

            if live and test.replies is not None and asked > max_calls:
                problem = f"--max-calls {max_calls} is too low. Still to ask: {needs}"
            elif live and test.replies is not None:
                print(f"Asking {len(missing)} new questions: {needs}", flush=True)
                _ask(test, host, missing, sessions)

                continue

            _write(ThresholdReport(rows, [problem]), output)

            raise MissingReplies(problem)

        report = ThresholdReport(rows, _problems(test, rows[0]))
        _write(report, output)

        return report


def _example_vectors(
    test: ThresholdTest, setups: Sequence[_Setup], library: Mapping[str, Scenario],
    cases: Sequence[Case],
) -> ExampleVectors | None:
    """Read every line and request with the optional model once, for all worker processes."""
    configs = [test.config(setup.changes) for setup in setups]
    names = sorted({config.example_model for config in configs if config.example_model})

    if not names:
        return None

    if len(names) > 1:
        raise ValueError(f"test one example_model at a time, not {names}")

    vectors = ExampleVectors(Embedder(names[0], cache_dir=test.config().model_cache_dir))
    lists = {config.refused_requests: config for config in configs if config.example_model}

    for config in lists.values():
        if not prepare(library, config, vectors, [case.request for case in cases]):
            raise ValueError(
                f"the example_model {names[0]} is not on this computer: "
                f"{vectors.embedder.failure}. Remove it from the settings to test without it."
            )

    return vectors


def _request_total(start: ThresholdRow) -> int:
    """Count the tuning and holdout requests, which must not be zero."""
    total = start["tuning"]["requests"] + start["holdout"]["requests"]

    if not total:
        raise ValueError("there are no requests to test")

    return total


def _limit_problems(test: ThresholdTest, start: ThresholdRow, total: int) -> list[str]:
    """Describe planning errors and each configured limit that the starting setup misses."""
    right = (start["tuning"]["right"] + start["holdout"]["right"]) / total
    wrong = (start["tuning"]["wrong"] + start["holdout"]["wrong"]) / total
    problems = []

    if start["tuning"]["error"] + start["holdout"]["error"]:
        problems.append("some requests could not be planned")

    if right < test.limits.get("min_right", 0):
        problems.append(f"right {right:.1%} is below min_right {test.limits['min_right']:.1%}")

    if wrong > test.limits.get("max_wrong", 1):
        problems.append(f"wrong {wrong:.1%} is above max_wrong {test.limits['max_wrong']:.1%}")

    return problems


def _problems(test: ThresholdTest, start: ThresholdRow) -> list[str]:
    return _limit_problems(test, start, _request_total(start))


def _markdown(report: ThresholdReport) -> str:
    def cells(counts: ThresholdCounts) -> str:
        n = counts["requests"]

        return " | ".join(
            f"{counts[k]}/{n}" if n else "-" for k in ("right", "wrong", "unanswered")
        )

    lines = ["## Threshold test", ""]
    incomplete = any(
        row["tuning"]["unanswered"] or row["holdout"]["unanswered"] for row in report.rows
    )
    status = "Incomplete" if incomplete else "Failed" if report.problems else "Passed"
    lines.append(f"**{status}**" + (" — " + " ".join(report.problems) if report.problems else ""))
    lines += [
        "", "| Setup | Right (tuning) | Wrong (tuning) | Unanswered (tuning) |"
        " Right (holdout) | Wrong (holdout) | Unanswered (holdout) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {row['name']} | {cells(row['tuning'])} | {cells(row['holdout'])} |"
        for row in report.rows if row["kind"] != "sweep"
    ]

    return "\n".join(lines) + "\n"


def _write(report: ThresholdReport, output: Path) -> None:
    source = output / "thresholds.json"
    write_json(source, report.rows)
    summary = _markdown(report)
    payload = json.dumps({"rows": report.rows, "problems": report.problems}).replace("<", "\\u003c")

    with span("clew.write.thresholds", clew_path=output.as_posix()):
        template = Path(__file__).with_name("thresholds.html").read_text(encoding="utf-8")
        page = template.replace("__THRESHOLD_DATA__", payload)
        (output / "thresholds.md").write_text(summary, encoding="utf-8")
        (output / "thresholds.html").write_text(page, encoding="utf-8")

        if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):  # shown on the run's page
            with Path(step_summary).open("a", encoding="utf-8") as stream:
                stream.write(summary)

    try_plot(source, output / "thresholds.png")
