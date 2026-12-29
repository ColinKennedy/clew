"""The ``python:`` target scheme: a widget is a Python class, found without importing it.

``foo.bar.Fizz/row[<shot>]`` (or ``python:foo.bar.Fizz/row``) names class ``Fizz`` in module
``foo.bar``. Its elements are the public attributes assigned in the class body (``row = ...``
or ``row: Element``) plus those of its base classes, resolved by reading source with ``ast``.
Modules are looked up under the project root, ``<root>/src`` and any extra import paths.
"""

from __future__ import annotations

import ast
import difflib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from clew.schemes import SchemeDiagnostic, element_name, parse_reference, split_scheme

__all__ = ["PythonScheme"]


@dataclass
class _Module:
    path: Path
    tree: ast.Module | None
    error: SyntaxError | None = None
    classes: dict[str, ast.ClassDef] = field(default_factory=dict)
    imports: dict[str, str] = field(default_factory=dict)  # local name -> dotted path


class PythonScheme:
    """Checks ``python:`` (or scheme-less dotted) targets against source under a project root."""

    def __init__(self, root: Path | str, import_paths: Sequence[str] = ()) -> None:
        """Search ``root``, its ``src`` folder and ``import_paths`` for modules."""
        self.root = Path(root).resolve()
        self.search = [self.root, self.root / "src", *(self.root / p for p in import_paths)]
        self._modules: dict[Path, _Module] = {}

    def check(self, target: str) -> list[SchemeDiagnostic]:
        """Return the problems found with ``target``."""
        ref = parse_reference(target)
        _, rest = split_scheme(target)
        dotted = (ref.source or rest).removeprefix("python:").partition("/")[0]
        module_name, _, class_name = dotted.rpartition(".")

        if not module_name:
            return [self._error(dotted, f'"{dotted}" is not a dotted path to a class')]

        module = self._module(module_name)

        if module is None:
            return [self._error(dotted, f'module "{module_name}" not found under the project')]

        shown = self._shown(module.path)

        if module.error is not None:
            return [
                SchemeDiagnostic(
                    shown,
                    module.error.lineno,
                    module.error.offset,
                    "error",
                    f"syntax error: {module.error.msg}",
                )
            ]

        node = module.classes.get(class_name)

        if node is None:
            hint = difflib.get_close_matches(class_name, list(module.classes), n=1)
            tip = f' (did you mean "{hint[0]}"?)' if hint else ""

            return [self._error(shown, f'no class "{class_name}" in {shown}{tip}')]

        element = element_name(ref.element)

        if element is None:
            return []

        names: set[str] = set()
        unresolved: list[str] = []
        self._collect(module, node, names, unresolved, set())

        if element in names:
            return []

        if unresolved:
            return [
                SchemeDiagnostic(
                    shown,
                    node.lineno,
                    node.col_offset + 1,
                    "warning",
                    f'cannot verify element "{element}" of "{class_name}": base class '
                    f"{unresolved[0]} not found in the project",
                )
            ]

        known = ", ".join(sorted(names)) or "none"

        return [
            SchemeDiagnostic(
                shown,
                node.lineno,
                node.col_offset + 1,
                "error",
                f'class "{class_name}" has no element "{element}" (known: {known})',
            )
        ]

    def lint_file(self, path: str) -> list[SchemeDiagnostic]:
        """Syntax problems in one source file."""
        full = (self.root / path).resolve()
        module = self._load(full)

        if module is None:
            return [self._error(path, f"{path} not found")]

        if module.error is not None:
            return [
                SchemeDiagnostic(
                    self._shown(full),
                    module.error.lineno,
                    module.error.offset,
                    "error",
                    f"syntax error: {module.error.msg}",
                )
            ]

        return []

    # ------------------------------------------------------------------

    def _collect(
        self,
        module: _Module,
        node: ast.ClassDef,
        names: set[str],
        unresolved: list[str],
        seen: set[tuple[Path, str]],
    ) -> None:
        key = (module.path, node.name)

        if key in seen:
            return

        seen.add(key)
        names.update(_class_attributes(node))

        for base in node.bases:
            dotted = _dotted(base)

            if dotted is None or dotted in ("object", "Protocol", "Generic"):
                continue

            found = self._resolve_base(module, dotted)

            if found is None:
                unresolved.append(dotted)
            else:
                self._collect(found[0], found[1], names, unresolved, seen)

    def _resolve_base(self, module: _Module, dotted: str) -> tuple[_Module, ast.ClassDef] | None:
        head, _, tail = dotted.partition(".")

        if not tail and head in module.classes:
            return module, module.classes[head]

        origin = module.imports.get(head)

        if origin is None:
            return None

        # wanna-split: ignore[WS213]  # two lines that split one dotted name
        full = f"{origin}.{tail}" if tail else origin
        mod_name, _, cls_name = full.rpartition(".")
        other = self._module(mod_name)

        if other is None or other.tree is None or cls_name not in other.classes:
            return None

        return other, other.classes[cls_name]

    def _module(self, dotted: str) -> _Module | None:
        parts = dotted.split(".")

        for base in self.search:
            for candidate in (
                base.joinpath(*parts).with_suffix(".py"),
                base.joinpath(*parts, "__init__.py"),
            ):
                if candidate.is_file():
                    return self._load(candidate.resolve())

        return None

    def _load(self, path: Path) -> _Module | None:
        if path in self._modules:
            return self._modules[path]

        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None

        module = self._parse_module(path, text)

        self._modules[path] = module

        return module

    def _parse_module(self, path: Path, text: str) -> _Module:
        """Index a module's classes and imports, or keep its syntax error."""
        module = _Module(path, None)

        try:
            tree = ast.parse(text, filename=str(path))
        except SyntaxError as exc:
            module.error = exc
        else:
            module.tree = tree
            package = self._package_of(path)

            for statement in tree.body:
                if isinstance(statement, ast.ClassDef):
                    module.classes[statement.name] = statement
                elif isinstance(statement, ast.ImportFrom) and statement.module is not None:
                    source = _absolute(statement, package)

                    for alias in statement.names:
                        module.imports[alias.asname or alias.name] = f"{source}.{alias.name}"
                elif isinstance(statement, ast.Import):
                    for alias in statement.names:
                        local = alias.asname or alias.name.split(".")[0]
                        module.imports[local] = alias.name if alias.asname else local

        return module

    def _package_of(self, path: Path) -> str:
        for base in self.search:
            if path.is_relative_to(base):
                parts = list(path.relative_to(base).with_suffix("").parts)

                if parts and parts[-1] == "__init__":
                    return ".".join(parts[:-1])

                return ".".join(parts[:-1])

        return ""  # colint: ignore[API-004] - a top-level module's package name

    def _shown(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    @staticmethod
    def _error(path: str, message: str) -> SchemeDiagnostic:
        return SchemeDiagnostic(path, None, None, "error", message)


def _assigned_names(node: ast.ClassDef) -> set[str]:
    """Return the plain names assigned directly in a class body."""
    names: set[str] = set()

    for statement in node.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            names.add(statement.target.id)

    return names


def _class_attributes(node: ast.ClassDef) -> set[str]:
    return {name for name in _assigned_names(node) if not name.startswith("_")}


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id

    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)

        return None if head is None else f"{head}.{node.attr}"

    if isinstance(node, ast.Subscript):
        return _dotted(node.value)

    return None


def _absolute(statement: ast.ImportFrom, package: str) -> str:
    if not statement.level:
        return statement.module or ""

    parts = package.split(".") if package else []
    base = parts[: len(parts) - (statement.level - 1)] if statement.level > 1 else parts

    return ".".join([*base, statement.module] if statement.module else base)
