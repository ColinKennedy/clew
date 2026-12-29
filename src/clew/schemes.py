"""Target schemes: name a widget by where it is defined instead of by a catalog id.

A sidecar target is one of:

* ``shot_list/row[<shot>]``: a catalog id (no dot, no scheme); checked against a catalog.
* ``foo.bar.Fizz/row[<shot>]``: no scheme and a dotted widget part: a Python class
  (same as ``python:foo.bar.Fizz/row[<shot>]``).
* ``qml:qml/Panels.qml#shot_list/row[<shot>]``: a widget (and element) in a QML file.

The part before ``:`` picks a handler. ``python`` is built in; ``qml`` comes from the
``clewkit[qtpy]`` adapter. More can be registered through the ``clewkit.schemes`` entry-point
group, so another host (React and so on) brings its own parser. A handler is a class
``Handler(root: Path, import_paths: Sequence[str] = ())`` whose ``check(target)`` returns
diagnostics for one target and whose ``lint_file(path)`` checks a source file on its own.

Nothing here imports the code it checks; handlers read source text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import entry_points
from pathlib import Path
from typing import Literal, Protocol, cast

__all__ = [
    "Reference",
    "SchemeDiagnostic",
    "check_target",
    "element_name",
    "handler",
    "parse_reference",
    "split_scheme",
]

_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9_+-]+):(?![/\\])")
_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
_KEY = re.compile(r"\[[^\[\]]*\]")

# Handlers that ship with clewkit; entry points may add more or override these.
_BUILTIN = {"python": "clew.pyscheme:PythonScheme", "qml": "clew.qml:QmlScheme"}


@dataclass(frozen=True)
class SchemeDiagnostic:
    """One problem found in a target or in the source it names, in vimgrep terms.

    ``path`` is relative to the project root with forward slashes. ``line`` and ``column`` are
    1-based and ``None`` when unknown.
    """

    path: str
    line: int | None
    column: int | None
    severity: Literal["error", "warning"]
    message: str

    def __str__(self) -> str:
        """Format as ``path:line:column: severity: message``."""
        where = self.path

        if self.line is not None:
            where += f":{self.line}"

            if self.column is not None:
                where += f":{self.column}"

        return f"{where}: {self.severity}: {self.message}"


@dataclass(frozen=True)
class Reference:
    """A parsed target: the widget id the rest of clewkit uses, plus where it is defined.

    ``widget`` is the short id (the QML objectName, or the Python class name). ``source`` is
    the full scheme-qualified location of the widget (``qml:qml/Panels.qml#shot_list`` or
    ``foo.bar.Fizz``) and is ``None`` for a plain catalog id. ``element`` is everything after
    the first ``/``, keys included.
    """

    scheme: str | None
    widget: str
    element: str | None
    source: str | None


class _Handler(Protocol):
    def __init__(self, root: Path, *, import_paths: Sequence[str] = ()) -> None: ...
    def check(self, target: str) -> list[SchemeDiagnostic]: ...
    def lint_file(self, path: str) -> list[SchemeDiagnostic]: ...


def split_scheme(text: str) -> tuple[str | None, str]:
    """Split ``scheme:rest``. A one-letter prefix is a drive letter, not a scheme."""
    match = _SCHEME.match(text)

    if match is None:
        return None, text

    return match.group(1), text[match.end() :]


def _python_reference(rest: str, text: str) -> Reference:
    """Read a ``Class.path/element`` target. ``text`` is quoted in errors."""
    head, _sep, element = rest.partition("/")

    if not head:
        raise ValueError(f"target has no class: {text!r}")

    return Reference("python", head.rsplit(".", 1)[-1], element or None, f"python:{head}")


def parse_reference(text: str) -> Reference:
    """Split a written target into widget id, element and source. Raises ``ValueError``."""
    scheme, rest = split_scheme(text)

    if scheme is None:
        head, sep, element = rest.partition("/")

        if _DOTTED.fullmatch(head):
            scheme = "python"
        else:
            return Reference(None, head, element if sep and element else None, None)

        rest = text

    if scheme == "python":
        return _python_reference(rest, text)

    location, hash_, fragment = rest.partition("#")
    widget, sep, element = fragment.partition("/")

    if not hash_ or not widget:
        # A file with no widget (or a typo'd fragment) still parses; the handler reports it.
        return Reference(scheme, widget or location, element or None, f"{scheme}:{location}")

    return Reference(scheme, widget, element or None, f"{scheme}:{location}#{widget}")


def element_name(element: str | None) -> str | None:
    """The first element segment, keys removed: ``row[<shot>]/x`` is ``row``."""
    if not element:
        return None

    return _KEY.sub("", element).split("/", 1)[0] or None


def handler(name: str) -> type[_Handler] | None:
    """The handler class registered for a scheme, or ``None``."""
    if not name:
        return None

    for entry in entry_points(group="clewkit.schemes"):
        if entry.name == name:
            return cast(type[_Handler], entry.load())

    target = _BUILTIN.get(name)

    if target is None:
        return None

    module, _, attr = target.partition(":")

    return cast(type[_Handler], getattr(import_module(module), attr))


def check_target(
    target: str, *, root: Path, import_paths: Sequence[str] = ()
) -> list[SchemeDiagnostic]:
    """Check one written target. Plain catalog ids have nothing to check here."""
    scheme, _ = split_scheme(target)

    if scheme is None and parse_reference(target).scheme is None:
        return []

    name = scheme or "python"
    cls = handler(name)

    if cls is None:
        return [SchemeDiagnostic(target, None, None, "error", f'unknown scheme "{name}"')]

    return cls(Path(root), import_paths=tuple(import_paths)).check(target)
