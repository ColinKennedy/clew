"""``clew lint``: check a scenario directory, optionally against the app's widget catalog."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from clew.loader import LAYOUT_SUFFIX, Diagnostic, WidgetRef, check_scenario, find_scenarios
from clew.schemes import SchemeDiagnostic, check_target, handler, split_scheme
from clew.telemetry import span
from clew.visibility import Feature
from clew.vocabulary import Vocabulary

__all__ = ["Catalog", "LintReport", "lint"]


@dataclass(frozen=True)
class Catalog:
    """The app's widget catalog: widget ids and the named elements inside each.

    File format (``.json``, or YAML for any other suffix)::

        widgets:
          shot_list:
            elements: [row, filter]   # names usable as shot_list/row[...], shot_list/filter
          shot_detail: {}             # a widget with no named elements
          chat:                       # same as {}

    ``widgets`` may also be a plain list of ids (``widgets: [shot_list, chat]``), meaning none
    of them has named elements.

    A target ``widget/element`` is checked by its first element segment with any ``[...]``
    removed: ``shot_list/row[<shot>]`` needs element ``row``; ``panel/tabs/first`` needs
    ``tabs``. Widgets without listed elements accept no element.
    """

    widgets: Mapping[str, frozenset[str]]

    def check(self, refs: Iterable[WidgetRef]) -> list[Diagnostic]:
        """One diagnostic per reference to a widget or element this catalog does not list."""
        found: list[Diagnostic] = []

        for ref in refs:
            if ref.reference is not None:
                continue  # names source; checked by its scheme

            elements = self.widgets.get(ref.widget)

            if elements is None:
                found.append(
                    Diagnostic(
                        ref.path, ref.line, f"unknown widget {ref.widget!r} (not in catalog)"
                    )
                )
            elif ref.element is not None and ref.element not in elements:
                known = ", ".join(sorted(elements)) or "none"
                found.append(
                    Diagnostic(
                        ref.path,
                        ref.line,
                        f"widget {ref.widget!r} has no element {ref.element!r} "
                        f"(catalog lists: {known})",
                    )
                )

        return found

    @classmethod
    def from_data(cls, data: object) -> Catalog:
        """Build a catalog from parsed data with a ``widgets`` mapping or list."""
        if not isinstance(data, Mapping) or "widgets" not in data:
            raise ValueError("catalog must be a mapping with a 'widgets' key")

        widgets = data["widgets"]

        if isinstance(widgets, list):
            widgets = {str(widget): None for widget in widgets}

        if not isinstance(widgets, Mapping):
            raise ValueError("catalog 'widgets' must be a mapping or a list")

        parsed = _parse_widgets(widgets)

        return cls(parsed)

    @classmethod
    def load(cls, path: Path | str) -> Catalog:
        """Read a catalog file. Raises ``ValueError`` (or ``OSError``) if it is unusable."""
        path = Path(path)

        with span("clew.load.catalog", clew_path=path.as_posix()):
            text = path.read_text(encoding="utf-8")

            try:
                data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
            except (json.JSONDecodeError, yaml.YAMLError) as exc:
                raise ValueError(f"{path}: cannot parse catalog: {exc}") from exc

        try:
            return cls.from_data(data)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc


@dataclass(frozen=True)
class LintReport:
    """The result of linting a set of scenarios."""
    scenario_count: int
    diagnostics: tuple[Diagnostic, ...]
    warnings: tuple[Diagnostic, ...] = ()
    """Things lint could not verify (for example an unresolved QML base type); not failures."""

    @property
    def ok(self) -> bool:
        """Whether lint found no errors. Warnings do not count."""
        return not self.diagnostics


def _parse_widgets(widgets: Mapping[object, object]) -> dict[str, frozenset[str]]:
    """Read each catalog widget's element names."""
    parsed: dict[str, frozenset[str]] = {}

    for widget, body in widgets.items():
        body = body or {}

        if not isinstance(body, Mapping):
            raise ValueError(f"catalog widget {widget!r} must map to {{elements: [...]}}")

        elements = body.get("elements") or []

        if not isinstance(elements, list):
            raise ValueError(f"catalog widget {widget!r}: 'elements' must be a list")

        parsed[str(widget)] = frozenset(str(element) for element in elements)

    return parsed


def lint(
    directory: Path | str,
    catalog: Catalog | None = None,
    *,
    vocabulary: Vocabulary | None = None,
    root: Path | str | None = None,
    import_paths: Sequence[str] = (),
    require_version: bool = False,
    strict: bool = False,
) -> LintReport:
    """Check every scenario under ``directory``; with a catalog, also check widget ids.

    Targets written with a scheme (``qml:...``) or as a dotted Python class are checked against
    source under ``root`` (default: the nearest folder above ``directory`` holding a
    ``pyproject.toml``, else ``directory``); the git root plays no part.

    Pass ``strict=True`` to require authored prompts on protected actions.
    Diagnostics are in file order: per feature file, then orphaned sidecars.
    """
    directory = Path(directory)

    if directory.is_dir():
        features, orphans = find_scenarios(directory)
        search_root = directory
    elif directory.is_file() and directory.name.endswith((".feature", LAYOUT_SUFFIX)):
        feature = directory

        if directory.name.endswith(LAYOUT_SUFFIX):
            feature = directory.with_name(directory.name[:-len(LAYOUT_SUFFIX)] + ".feature")

        features, orphans = [feature], []
        search_root = directory.parent
    else:
        diagnostic = Diagnostic(directory, None, "expected a scenario file or directory")

        return LintReport(0, (diagnostic,))

    diagnostics: list[Diagnostic] = []
    warnings: list[Diagnostic] = []
    project = Path(root) if root is not None else _project_root(search_root)
    checked: set[tuple[str, str]] = set()
    files_seen: set[tuple[str, str]] = set()

    if not features:
        diagnostics.append(Diagnostic(directory, None, "no .feature files found"))

    for path in features:
        result = check_scenario(
            path, vocabulary=vocabulary, require_version=require_version, strict=strict,
        )
        diagnostics.extend(result.diagnostics)

        if result.scenario is not None:
            rule = result.scenario.visibility

            if rule.allows(Feature.GUIDE) and not rule.allows(Feature.SEARCH):
                warnings.append(Diagnostic(path, None, "visible to guide but hidden from search"))

        if catalog:
            diagnostics.extend(catalog.check(result.widget_refs))

        for ref in result.widget_refs:
            if ref.reference is None or (str(ref.path), ref.reference) in checked:
                continue

            checked.add((str(ref.path), ref.reference))
            found = check_target(ref.reference, root=project, import_paths=import_paths)
            _relocate(found, ref, diagnostics, warnings)

            for scheme_name, location in _files_of(ref.reference):
                if (scheme_name, location) in files_seen:
                    continue

                files_seen.add((scheme_name, location))
                cls = handler(scheme_name)

                if cls is None:
                    continue

                source = cls(project, import_paths=tuple(import_paths)).lint_file(location)

                for item in source:
                    target = Diagnostic(
                        project / item.path,
                        item.line,
                        f"{item.severity}: {item.message}"
                        if item.severity == "warning"
                        else item.message,
                    )
                    (warnings if item.severity == "warning" else diagnostics).append(target)

    diagnostics.extend(orphans)

    return LintReport(len(features), tuple(diagnostics), tuple(warnings))


def _project_root(directory: Path | str) -> Path:
    """The nearest folder at or above ``directory`` with a ``pyproject.toml`` (not the git root)."""
    start = Path(directory).resolve()

    for folder in (start, *start.parents):
        if (folder / "pyproject.toml").is_file():
            return folder

    return start


def _relocate(
    found: Iterable[SchemeDiagnostic],
    ref: WidgetRef,
    errors: list[Diagnostic],
    warnings: list[Diagnostic],
) -> None:
    """Report scheme diagnostics at the sidecar line that wrote the target."""
    for item in found:
        if item.severity == "warning":
            warnings.append(Diagnostic(ref.path, ref.line, f"warning: {item.message}"))
        else:
            errors.append(Diagnostic(ref.path, ref.line, item.message))


def _files_of(reference: str) -> list[tuple[str, str]]:
    """The source file a ``qml:`` reference names, for a one-time check of the file itself."""
    scheme, rest = split_scheme(reference)

    if scheme == "qml":
        return [("qml", rest.partition("#")[0].replace("\\", "/"))]

    return []
