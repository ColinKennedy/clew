"""Evaluate scenario edits against a fixed suite and retain reviewable snapshots."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path, PurePosixPath
from threading import RLock
from typing import cast
from uuid import uuid4

from clew.agentic_report import write_agentic_html
from clew.evaluation import Result, write_json
from clew.lint import Catalog
from clew.loader import LAYOUT_SUFFIX, SCENARIO_SCHEMA_VERSION, check_scenario_text, find_scenarios
from clew.matrix import write_matrix_html
from clew.schemes import check_target
from clew.telemetry import span, state_change, traced
from clew.visibility import Feature
from clew.vocabulary import Vocabulary

_Pair = tuple[bytes, bytes]
_Files = dict[str, _Pair]
Edits = Mapping[str, tuple[str, str] | list[str] | None]


class Refinement:
    """One project and evaluator with immutable baseline and candidate artifacts."""

    def __init__(
        self,
        source: Path | Sequence[Path],
        output: Path,
        settings: Mapping[str, object],
        *,
        catalog: Catalog | None = None,
        vocabulary: Vocabulary | None = None,
        workdir: Path | None = None,
    ) -> None:
        """Resolve the scenario folders and check the settings."""
        self.sources = (
            {"": source.resolve()} if isinstance(source, Path)
            else {f"root-{index}": path.resolve() for index, path in enumerate(source, 1)}
        )

        if not self.sources:
            raise ValueError("provide at least one scenario directory")

        roots = list(self.sources.values())

        if any(a.is_relative_to(b) or b.is_relative_to(a)
               for index, a in enumerate(roots) for b in roots[index + 1:]):
            raise ValueError("scenario roots must be distinct and must not overlap")

        self.source = roots[0]
        self.workdir = workdir or self.source.parent
        self.output = output.resolve()

        if any(self.output.is_relative_to(path) for path in roots):
            raise ValueError("refinement output must be outside the scenario directory")

        self.settings = dict(settings)
        self.catalog = catalog
        self.vocabulary = vocabulary
        self._lock = RLock()
        self._files: dict[str, _Files] = {}
        self._results: dict[str, object] = {}

    @classmethod
    @traced("clew.refinement.load_config")
    def from_config(cls, path: Path) -> Refinement:
        """Build from a JSON settings file. Paths are relative to its folder."""
        path = path.resolve()

        return cls.from_settings(
            _object(json.loads(path.read_text(encoding="utf-8"))), directory=path.parent,
        )

    @classmethod
    @traced("clew.refinement.configure")
    def from_settings(cls, settings: Mapping[str, object], *, directory: Path) -> Refinement:
        """Configure refinement from settings with paths relative to a directory."""
        settings = dict(settings)
        directory = directory.resolve()

        if project_root := settings.get("project_root"):
            settings["project_root"] = str(directory / str(project_root))

        catalog = settings.get("catalog")
        vocab = _configured_vocabulary(settings)

        source = _scenario_source(directory, settings)

        return cls(
            source, directory / str(settings["output"]),
            settings, catalog=Catalog.load(directory / str(catalog)) if catalog else None,
            vocabulary=vocab, workdir=directory if isinstance(source, list) else None,
        )

    @traced("clew.refinement.tutor")
    def tutor(self) -> dict[str, object]:
        """Return the tutor instructions with this project's folders and targets."""
        with span("clew.refinement.read_tutor"):
            text = Path(__file__).with_name("refinement_tutor.md").read_text(encoding="utf-8")

        return {
            "name": "clewkit-tutor", "schema_version": SCENARIO_SCHEMA_VERSION,
            "instructions": text.split("<!-- Prompt begins below this line. -->", 1)[-1].strip(),
            "scenario_root": str(self.source),
            "scenario_roots": {name: str(path) for name, path in self.sources.items()},
            "ui_surfaces": self.settings.get("ui_surfaces", {}),
            "vocabulary": self.settings.get("vocabulary", {}),
            "targets": (
                {key: sorted(elements) for key, elements in self.catalog.widgets.items()}
                if self.catalog else self.settings.get("targets", {})
            ),
        }

    def _run_path(self, run_id: str) -> Path:
        if run_id != "baseline" and (
            len(run_id) != 32 or any(char not in "0123456789abcdef" for char in run_id)
        ):
            raise ValueError("invalid refinement run ID")

        return _path(self.output, run_id)

    def _source_pair(self, key: str) -> tuple[Path, str]:
        if "" in self.sources:
            return self.source, key

        name, _, stem = key.partition("/")

        if name not in self.sources or not stem:
            raise ValueError(f"scenario stem must start with a configured root name: {key!r}")

        return self.sources[name], stem

    @traced("clew.refinement.read_inputs")
    def _baseline_inputs(self) -> dict[str, object]:
        original = _object(json.loads(
            (self._run_path("baseline") / "inputs.json").read_text(encoding="utf-8")
        ))

        if original.get("source_directories") != {
            name: str(path) for name, path in self.sources.items()
        }:
            raise ValueError("scenario directories or their order changed since the baseline")

        return original

    def _source_inventory(self) -> _Files:
        return {
            f"{name}/{stem}" if name else stem: pair
            for name, root in self.sources.items()
            for stem, pair in _inventory(root).items()
        }

    def _write_source(self, key: str, pair: _Pair | None) -> None:
        root, stem = self._source_pair(key)
        _write_pair(root, stem, pair)

    @contextmanager
    def _exclusive(self, operation: str) -> Iterator[None]:
        with self._lock, span("clew.refinement.lock", clew_operation=operation):
            self.output.mkdir(parents=True, exist_ok=True)
            lock = self.output / f".{operation}-in-progress"

            try:
                lock.mkdir()
            except FileExistsError:
                raise ValueError(f"another refinement {operation} holds {lock}") from None

            try:
                yield
            finally:
                lock.rmdir()

    def _get_files(self, run_id: str) -> _Files:
        if run_id not in self._files:
            self._files[run_id] = _inventory(self._run_path(run_id) / "scenarios")

        return self._files[run_id]

    @traced("clew.refinement.read_results")
    def _get_results(self, run_id: str) -> object:
        if run_id not in self._results:
            self._results[run_id] = json.loads(
                (self._run_path(run_id) / "results.json").read_text(encoding="utf-8")
            )

        return self._results[run_id]

    def _diagnostics(self, files: Mapping[str, _Pair], *, strict: bool) -> list[str]:
        diagnostics: list[str] = []
        checked: set[tuple[str, str]] = set()

        with span("clew.refinement.lint", clew_pair_count=len(files)):
            for key, pair in files.items():
                source, _ = self._source_pair(key)
                root = Path(str(self.settings.get("project_root", source.parent))).resolve()
                result = check_scenario_text(
                    pair[0].decode("utf-8"), pair[1].decode("utf-8"), name=key,
                    vocabulary=self.vocabulary, require_version=strict,
                )
                diagnostics.extend(map(str, result.diagnostics))

                if self.catalog:
                    diagnostics.extend(map(str, self.catalog.check(result.widget_refs)))

                for ref in result.widget_refs:
                    if ref.reference is None or (str(root), ref.reference) in checked:
                        continue

                    checked.add((str(root), ref.reference))

                    for item in check_target(ref.reference, root=root):
                        if item.severity != "warning":
                            diagnostics.append(f"{ref.path}:{ref.line}: {item.message}")

        return diagnostics

    def _run_command(
        self, key: str, payload: Mapping[str, object], substitutions: Mapping[str, str],
        *, result_file: Path | None = None,
    ) -> str:
        command = self._required_command(key)

        argv = [substitutions.get(arg, arg) for arg in command]

        with span("clew.refinement.command", clew_command_kind=key):
            try:
                result = subprocess.run(
                    argv, input=json.dumps(payload), capture_output=True,
                    encoding="utf-8", cwd=self.workdir, timeout=1800, check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise ValueError(f"{key} timed out after {error.timeout} seconds") from error

            if result.returncode and not (
                result.returncode == 1 and result_file and result_file.is_file()
            ):
                raise ValueError(f"{key} exited {result.returncode}: {result.stderr.strip()}")

        return result.stdout

    def _required_command(self, key: str) -> list[str]:
        """Return the argv list configured under ``key``, which must not be empty."""
        command = _command(self.settings, key)

        if not command:
            raise ValueError(f"configure {key} before running refinement")

        return command

    def _evaluate(
        self, run_id: str, files: _Files, parent: str | None, changed: Sequence[str],
        *, visibility: Mapping[str, object] | None = None, tag: str | None = None,
    ) -> dict[str, object]:
        directory = self._run_path(run_id)
        snapshot = directory / "scenarios"
        command = _command(self.settings, "evaluator")
        evaluation = self.settings.get("evaluation", {})
        configured_result = self.settings.get("result_file")
        signature = {
            "evaluation": evaluation, "evaluator": command, "result_file": configured_result,
        }
        result_file = _path(directory, str(configured_result)) if configured_result else None
        reserved = ("inputs.json", "report.json", "results.json")

        if result_file in {directory / name for name in reserved}:
            raise ValueError("result_file must have a different name from ClewKit's run artifacts")

        inputs = {
            "run_id": run_id, "parent": parent, "changed": list(changed),
            "scenario_directory": str(snapshot), "output": str(directory),
            "source_directories": {name: str(path) for name, path in self.sources.items()},
            "scenario_directories": {
                name: str(snapshot / name) for name in self.sources
            },
            "evaluation": evaluation,
            "tag": tag,
        }

        if parent:
            original = self._baseline_inputs()

            if any(original.get(key) != value for key, value in signature.items()):
                raise ValueError("evaluator configuration changed since the baseline")

        with span("clew.refinement.snapshot", clew_run_id=run_id, clew_pair_count=len(files)):
            if directory.exists():
                directory.rename(self._run_path(uuid4().hex))

            snapshot.mkdir(parents=True)

            for name in self.sources:
                (snapshot / name).mkdir(exist_ok=True)

            for key, pair in files.items():
                _write_pair(snapshot, key, pair)

        write_json(directory / "inputs.json", {**inputs, **signature})
        stdout = self._run_command("evaluator", inputs, {
            "{scenarios}": str(snapshot), "{output}": str(directory),
            **{f"{{scenarios:{name}}}": str(snapshot / name) for name in self.sources if name},
        }, result_file=result_file)

        with span("clew.refinement.collect_results"):
            rows = json.loads(result_file.read_text(encoding="utf-8") if result_file else stdout)
            attempts = _attempts(rows)

            if not attempts and parent is None:  # colint: ignore[API-006] - "" is not None
                raise ValueError("baseline evaluator returned no cases")

            if tag is not None:  # colint: ignore[API-006] - "" is not None
                for row in attempts.values():
                    row["label"] = {**_object(row.get("label", {})), "tag": tag}

        if _inventory(snapshot) != files:
            raise ValueError("the evaluator modified the scenario snapshot")

        comparison = _comparison(self._get_results("baseline"), rows) if parent else {}
        report = {
            "run_id": run_id, "parent": parent, "changed": list(changed), "tag": tag,
            "visibility": dict(visibility or {}), **comparison,
        }

        if parent and parent != "baseline":
            report["versus_parent"] = _comparison(self._get_results(parent), rows)

        write_json(directory / "report.json", report)
        write_json(directory / "results.json", rows)
        self._files[run_id], self._results[run_id] = files, rows
        state_change("refinement.run", None, run_id)

        return report

    @traced("clew.refinement.start")
    def start(self, *, tag: str | None = None) -> dict[str, object]:
        """Return the tutor and create the baseline once."""
        tag = _tag(tag)

        with self._exclusive("baseline"):
            try:
                self._get_results("baseline")
                saved_tag = self._baseline_inputs().get("tag")

                if tag is not None and saved_tag != tag:  # colint: ignore[API-006] - "" is not None
                    raise ValueError("baseline already exists with a different tag")
            except FileNotFoundError:
                files = self._source_inventory()

                if not files:
                    raise ValueError("no scenario pairs found") from None

                if problems := self._diagnostics(files, strict=False):
                    raise ValueError("\n".join(problems)) from None

                self._evaluate("baseline", files, None, [], tag=tag)
                saved_tag = tag

            return {
                "clewkit-tutor": self.tutor(), "run_id": "baseline", "tag": saved_tag,
                "results": [
                    row for row in _attempts(self._get_results("baseline")).values()
                    if not row.get("holdout")
                ],
            }

    @traced("clew.refinement.iterate")
    def iterate(self, parent: str, edits: Edits, *, tag: str | None = None) -> dict[str, object]:
        """Lint the edited pairs before writing a snapshot or calling the evaluator."""
        tag = _tag(tag)

        with self._lock:
            self._get_results(parent)
            previous = self._get_files(parent)
            files = previous.copy()
            changed = {}

            for key, pair in edits.items():
                source, stem = self._source_pair(key)
                _paths(source, stem)

                if pair is None:
                    if key not in files:
                        raise ValueError(f"cannot remove unknown scenario {key!r}")

                    del files[key]
                elif (
                    isinstance(pair, tuple | list) and len(pair) == 2
                    and all(isinstance(item, str) for item in pair)
                ):
                    changed[key] = files[key] = (pair[0].encode("utf-8"), pair[1].encode("utf-8"))
                else:
                    raise ValueError(f"{key!r} needs [feature text, layout text] or null")

            if not edits or not files:
                raise ValueError("an iteration needs edits and must retain a scenario library")

            if diagnostics := self._diagnostics(changed, strict=True):
                return {"parent": parent, "diagnostics": diagnostics}

            visibility = {}

            with span("clew.refinement.visibility"):
                for key in edits:
                    before = self._visibility(key, previous.get(key))
                    after = self._visibility(key, files.get(key))

                    if before != after:
                        visibility[key] = {"before": before, "after": after}

            return self._evaluate(
                uuid4().hex, files, parent, sorted(edits), visibility=visibility, tag=tag,
            )

    def _visibility(self, key: str, pair: _Pair | None) -> dict[str, list[int]]:
        if not pair:
            return {}

        result = check_scenario_text(
            pair[0].decode("utf-8"), pair[1].decode("utf-8"),
            name=key, vocabulary=self.vocabulary,
        )
        scenario = result.scenario

        if scenario is None:
            return {}

        return {
            feature: [
                index for index in range(len(scenario.examples) or 1)
                if feature not in (Feature.TEST, Feature.AGENT)
                or not scenario.example_visibility
                or scenario.example_visibility[index].allows(feature)
            ]
            for feature in Feature if scenario.visibility.allows(feature)
        }

    @traced("clew.refinement.read_report")
    def report(self, run_id: str) -> dict[str, object]:
        """Read the saved report of one run."""
        return _object(json.loads(
            (self._run_path(run_id) / "report.json").read_text(encoding="utf-8")
        ))

    @traced("clew.refinement.compare")
    def compare(
        self, selections: Sequence[tuple[str, str | None]],
    ) -> dict[str, object]:
        """Visualize any selection of saved runs using the evaluation matrix."""
        if len(selections) < 2 or len({run for run, _ in selections}) != len(selections):
            raise ValueError("compare at least two distinct saved run IDs")

        runs = {}
        plans = {}
        rows: list[Result] = []

        with self._lock:
            for index, (run_id, override) in enumerate(selections, 1):
                results = list(_attempts(self._get_results(run_id)).values())
                batch_tags = {
                    label for row in results
                    if isinstance(label := _object(row.get("label", {})).get("tag"), str)
                    and label.strip()
                }
                saved_tag = self.report(run_id).get("tag")
                fallback = "Before" if index == 1 else "After"

                if len(selections) > 2:
                    fallback = run_id if run_id == "baseline" else run_id[:8]

                tag = _tag(override)

                if tag is None:
                    tag = (
                        saved_tag if isinstance(saved_tag, str) else
                        next(iter(batch_tags)) if len(batch_tags) == 1 else
                        f"{index:02d} {fallback}"
                    )

                if tag in runs:
                    raise ValueError(f"comparison tag {tag!r} is shared by multiple runs")

                runs[tag] = run_id
                plan = self._run_path(run_id) / "matrix-plan.json"

                with span("clew.refinement.read_matrix_plan", clew_run_id=run_id):
                    if plan.is_file():
                        plans[tag] = _object(json.loads(plan.read_text(encoding="utf-8")))

                for row in cast(list[Result], results):
                    rows.append({**row, "label": {**row.get("label", {}), "tag": tag}})

        if not rows:
            raise ValueError("no evaluation attempts to visualize")

        directory = _path(self.output, f"comparisons/{uuid4().hex}")
        html = directory / "views.html"
        matrix, results_path = directory / "matrix.html", directory / "matrix.json"
        manifest = {"runs": runs, "attempts": len(rows), "plans": plans}
        write_json(results_path, rows)
        write_agentic_html(html, rows, manifest)
        write_matrix_html(matrix, rows, manifest)

        return {
            "runs": runs, "attempts": len(rows), "html": str(html),
            "matrix": str(matrix), "results": str(results_path),
        }

    @traced("clew.refinement.run_loop")
    def run_loop(
        self, iterations: int, *, tag_prefix: str | None = None,
        progress: Callable[[int, str], None] | None = None,
    ) -> dict[str, object]:
        """Evaluate a baseline, then refine it for up to ``iterations`` rounds."""
        if iterations < 1:
            raise ValueError("iterations must be positive")

        tag_prefix = _tag(tag_prefix)
        start = self.start()

        if progress:
            with span("clew.refinement.progress"):
                progress(1, "Baseline evaluated")

        parent = "baseline"
        current_tag = start["tag"]
        reports: list[dict[str, object]] = []

        for index in range(1, iterations + 1):
            files = self._get_files(parent)
            feedback = [
                row for row in _attempts(self._get_results(parent)).values()
                if not row.get("holdout")
            ]
            feedback.sort(key=lambda row: (
                _object(row.get("grade", {})).get("passed") is True,
                float(str(_object(row.get("grade", {})).get("route_score", 0))),
            ))
            last_report = reports[-1] if reports else {}
            changes = self.report(parent).get("cases", []) if parent != "baseline" else []
            stdout = self._run_command("agent", {
                "system_prompt": _object(start["clewkit-tutor"])["instructions"],
                "clewkit-tutor": start["clewkit-tutor"], "parent": parent,
                "scenarios": {
                    key: [text.decode("utf-8") for text in pair] for key, pair in files.items()
                },
                "results": feedback, "diagnostics": last_report.get("diagnostics", []),
                "changes": [
                    row for row in cast(list[dict[str, object]], changes) if not row.get("holdout")
                ],
                "response_format": {"edits": {"scenario/relative_stem": ["feature", "layout"]}},
            }, {})
            edits = cast(Edits, _object(_object(json.loads(stdout))["edits"]))

            if not edits:
                break

            tag = f"{tag_prefix}-{index:02d}" if tag_prefix is not None else None
            report = self.iterate(parent, edits, tag=tag)
            reports.append(report)

            if progress:
                with span("clew.refinement.progress"):
                    progress(index + 1, f"Iteration {index} evaluated")

            if isinstance(run_id := report.get("run_id"), str):
                parent = run_id
                current_tag = report.get("tag")

        return {**start, "run_id": parent, "tag": current_tag, "iterations": reports}

    @traced("clew.refinement.apply")
    def apply(self, run_id: str) -> dict[str, object]:
        """Apply reviewed changes if their source files still match the baseline."""
        with self._exclusive("apply"), span("clew.refinement.apply_files"):
            self._get_results(run_id)
            self._baseline_inputs()
            baseline = self._get_files("baseline")
            candidate = self._get_files(run_id)
            current = self._source_inventory()
            changed = sorted(
                key for key in baseline.keys() | candidate.keys()
                if baseline.get(key) != candidate.get(key)
                and current.get(key) != candidate.get(key)
            )
            conflicts = [key for key in changed if current.get(key) != baseline.get(key)]

            if conflicts:
                raise ValueError("scenario files changed since baseline: " + ", ".join(conflicts))

            applied: list[str] = []

            try:
                for key in changed:
                    applied.append(key)
                    self._write_source(key, candidate.get(key))
            except OSError:
                for key in reversed(applied):
                    self._write_source(key, current.get(key))

                raise

            state_change("refinement.applied", None, run_id)

            return {"run_id": run_id, "applied": changed}


# wanna-split: ignore[WS201]  # importing is part of loading the adapter
def _configured_vocabulary(settings: Mapping[str, object]) -> Vocabulary | None:
    """Import the ``vocabulary_adapter`` named as ``module:attribute``, if there is one."""
    adapter = settings.get("vocabulary_adapter")

    if not adapter:
        return None

    module, _, attr = str(adapter).partition(":")
    vocab = getattr(import_module(module), attr)
    vocab = vocab() if callable(vocab) else vocab

    if not isinstance(vocab, Vocabulary):
        raise ValueError("vocabulary_adapter must resolve to a Vocabulary")

    return vocab


def _scenario_source(directory: Path, settings: Mapping[str, object]) -> Path | list[Path]:
    """Resolve the ``scenarios`` setting, one path or several, against ``directory``."""
    scenarios = settings["scenarios"]

    if isinstance(scenarios, str) and scenarios.strip():
        return directory / scenarios

    if isinstance(scenarios, list) and scenarios and all(
        isinstance(root, str) and root.strip() for root in scenarios
    ):
        return [directory / root for root in scenarios]

    raise ValueError("scenarios must be a path or a nonempty list of paths")


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")

    return cast(dict[str, object], value)


def _command(settings: Mapping[str, object], key: str) -> list[str]:
    value = settings.get(key, [])

    if not isinstance(value, list) or not all(isinstance(arg, str) for arg in value):
        raise ValueError(f"{key} must be an argv list")

    return list(value)


def _relative_name(relative: str) -> PurePosixPath:
    """Parse ``relative``, refusing anything but a plain relative POSIX path."""
    name = PurePosixPath(relative)

    if not name.parts or name.is_absolute() or ".." in name.parts or ":" in relative or (
        "\\" in relative or name.as_posix() != relative
    ):
        raise ValueError(f"expected a relative POSIX path, got {relative!r}")

    return name


def _path(root: Path, relative: str) -> Path:
    name = _relative_name(relative)

    path = root / name

    if not path.resolve().is_relative_to(root):
        raise ValueError(f"path escapes {root}: {relative}")

    return path


def _paths(root: Path, key: str) -> tuple[Path, Path]:
    return _path(root, key + ".feature"), _path(root, key + LAYOUT_SUFFIX)


def _paired_features(root: Path) -> list[Path]:
    """Find the feature files under ``root``, refusing any unpaired scenario file."""
    features, orphans = find_scenarios(root)

    if orphans:
        raise ValueError("\n".join(map(str, orphans)))

    return features


def _read_scenario_files(root: Path, features: Sequence[Path]) -> _Files:
    """Read each feature and its layout, keyed by the path without a suffix."""
    files: _Files = {}

    for feature in features:
        key = feature.relative_to(root).with_suffix("").as_posix()
        feature_path, layout_path = _paths(root, key)
        files[key] = feature_path.read_bytes(), layout_path.read_bytes()

    return files


@traced("clew.refinement.read_inventory")
def _inventory(root: Path) -> _Files:
    if not root.is_dir():
        raise ValueError(f"scenario directory does not exist: {root}")

    return _read_scenario_files(root, _paired_features(root))


@traced("clew.refinement.write_pair")
def _write_pair(root: Path, key: str, pair: _Pair | None) -> None:
    for index, path in enumerate(_paths(root, key)):
        if not pair:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(pair[index])


def _attempts(rows: object) -> dict[str, dict[str, object]]:
    if not isinstance(rows, list):
        raise ValueError("evaluator must return an array of evaluation results")

    attempts = {}

    for value in rows:
        row = _object(value)

        if not isinstance(row.get("case"), str) or not isinstance(row.get("expected"), list):
            raise ValueError("evaluator rows require case and expected route")

        label = dict(_object(row.get("label", {})))
        label.pop("tag", None)
        identity = json.dumps(
            [*(row.get(key) for key in ("case", "repeat", "guidance", "level")), label],
            sort_keys=True,
        )

        if identity in attempts:
            raise ValueError(f"duplicate evaluator attempt: {identity}")

        attempts[identity] = row

    return attempts


def _tag(tag: str | None) -> str | None:
    if tag is None:  # colint: ignore[API-006] - "" is not None
        return None

    if not tag.strip():
        raise ValueError("run tag cannot be blank")

    return tag.strip()


def _comparison(baseline: object, candidate: object) -> dict[str, object]:
    before, after = _attempts(baseline), _attempts(candidate)
    coverage = {
        "missing": [row["case"] for key, row in before.items() if key not in after],
        "added": [row["case"] for key, row in after.items() if key not in before],
    }
    changes = []
    improved = regressions = unsupported_before = unsupported_after = 0

    for identity, old in before.items():
        if (new := after.get(identity)) is None:
            continue

        if old["expected"] != new["expected"] or old.get("holdout") != new.get("holdout"):
            raise ValueError(f"evaluator changed the expected route or holdout: {old['case']}")

        old_reference = _object(old.get("reference", {}))
        new_reference = _object(new.get("reference", {}))

        if old_reference and new_reference and any(
            old_reference.get(key) != new_reference.get(key) for key in ("request", "end", "reject")
        ):
            raise ValueError(f"evaluator changed the request or expected outcome: {old['case']}")

        old_record, new_record = _object(old.get("record", {})), _object(new.get("record", {}))

        if "start" in old_record and "start" in new_record and (
            old_record["start"] != new_record["start"]
        ):
            raise ValueError(f"evaluator changed the starting state: {old['case']}")

        old_grade = _object(old.get("grade", {}))
        new_grade = _object(new.get("grade", {}))

        if old_grade.get("threshold") != new_grade.get("threshold"):
            raise ValueError(f"evaluator changed the route threshold: {old['case']}")

        rejected = old_reference.get("reject") is True
        old_unexpected = rejected and bool(
            set(cast(list[str], old.get("actual", []))) - {"GAP"}
            or old_grade.get("off_route_events")
        )
        new_unexpected = rejected and bool(
            set(cast(list[str], new.get("actual", []))) - {"GAP"}
            or new_grade.get("off_route_events")
        )
        unsupported_before += old_unexpected
        unsupported_after += new_unexpected
        improved += (
            old_grade.get("end_state_ok") is not True and new_grade.get("end_state_ok") is True
        )
        regressions += (
            (old_grade.get("end_state_ok") is True and new_grade.get("end_state_ok") is not True)
            or (old_grade.get("passed") is True and new_grade.get("passed") is not True)
            or (new_unexpected and not old_unexpected)
        )
        changes.append({
            "case": old["case"], "holdout": old.get("holdout", False),
            "expected": old["expected"], "before": old_grade, "after": new_grade,
            "actual": new.get("actual"), "error": new.get("error"),
            "unexpected_action_on_rejected_case": new_unexpected,
        })

    return {
        "improved_outcomes": improved, "regressions": regressions,
        "recommended": improved > 0 and regressions == 0 and not any(coverage.values()),
        "cases": changes, "coverage": coverage,
        "rejected_cases_with_unexpected_actions": {
            "before": unsupported_before, "after": unsupported_after,
        },
    }
