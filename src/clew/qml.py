"""The ``qml:`` target scheme (``clewkit[qtpy]``): check sidecar targets against QML source.

``qml:<project-relative path>#<widget>[/<element>[key]]`` names a QML object by its literal
``objectName``. A widget's elements are the named objects inside it, plus those of the file its
type comes from and of every base type above that (QML inheritance), found by reading the
source with tree-sitter-qmljs. Nothing is run or imported.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from clew.schemes import SchemeDiagnostic, element_name, parse_reference, split_scheme

if TYPE_CHECKING:
    from tree_sitter import Node, Parser

__all__ = ["QmlDiagnostic", "QmlScheme"]

QmlDiagnostic = SchemeDiagnostic

_NOT_LITERAL = object()

# Types that ship with Qt Quick and Qt Quick Controls. They have no source in the project, so
# they end a base-type chain without a warning.
_QT_TYPES = frozenset(
    [
        "Item",
        "Rectangle",
        "Text",
        "Image",
        "BorderImage",
        "AnimatedImage",
        "Row",
        "Column",
        "Grid",
        "Flow",
        "Repeater",
        "Loader",
        "MouseArea",
        "TapHandler",
        "HoverHandler",
        "DragHandler",
        "PointHandler",
        "FocusScope",
        "Flickable",
        "ListView",
        "GridView",
        "PathView",
        "TextInput",
        "TextEdit",
        "TextField",
        "TextArea",
        "Canvas",
        "Timer",
        "Connections",
        "Binding",
        "Component",
        "QtObject",
        "Instantiator",
        "Window",
        "Item3D",
        "Shape",
        "ShapeLayer",
        "SequentialAnimation",
        "ParallelAnimation",
        "PropertyAnimation",
        "NumberAnimation",
        "ColorAnimation",
        "Behavior",
        "Transition",
        "State",
        "StateGroup",
        "ScrollView",
        "ScrollBar",
        "ScrollIndicator",
        "Button",
        "ToolButton",
        "RoundButton",
        "CheckBox",
        "RadioButton",
        "Switch",
        "Slider",
        "Dial",
        "SpinBox",
        "ComboBox",
        "Tumbler",
        "Label",
        "Frame",
        "GroupBox",
        "Pane",
        "Page",
        "Popup",
        "Dialog",
        "Drawer",
        "Menu",
        "MenuItem",
        "MenuBar",
        "MenuSeparator",
        "ToolBar",
        "ToolTip",
        "TabBar",
        "TabButton",
        "StackView",
        "SwipeView",
        "SplitView",
        "ItemDelegate",
        "SwipeDelegate",
        "CheckDelegate",
        "RadioDelegate",
        "ApplicationWindow",
        "Control",
        "Container",
        "Action",
        "ActionGroup",
        "BusyIndicator",
        "ProgressBar",
        "PageIndicator",
        "Overlay",
        "ColumnLayout",
        "RowLayout",
        "GridLayout",
        "StackLayout",
        "Layout",
        "FlowLayout",
        "ShaderEffect",
        "ShaderEffectSource",
        "Rotation",
        "Scale",
        "Translate",
        "Matrix4x4",
        "DropArea",
        "Drag",
        "Gradient",
        "GradientStop",
        "Palette",
        "SystemPalette",
        "FontMetrics",
        "TextMetrics",
        "FontLoader",
        "Screen",
        "Qt",
    ]
)


@dataclass
class _Node:
    type: str
    line: int
    column: int
    name: str | object | None = None  # literal objectName, None, or _NOT_LITERAL
    name_line: int = 0
    name_column: int = 0
    children: list[_Node] = field(default_factory=list)

    def walk(self) -> Iterator[_Node]:
        yield self

        for child in self.children:
            yield from child.walk()

    def named(self) -> Iterator[_Node]:
        for node in self.walk():
            if isinstance(node.name, str):
                yield node


@dataclass
class _File:
    path: Path
    root: _Node | None
    imports_dirs: list[str]
    errors: list[tuple[int, int, str]]


class QmlScheme:
    """Checks ``qml:`` targets and QML files under a project root.

    ``root`` is the project root (not the git root); every target path is relative to it and
    may not leave it. ``import_paths`` are extra folders (relative to ``root``) searched for
    component types, after the folder of the file that uses the type.
    """

    def __init__(self, root: Path | str, import_paths: Sequence[str] = ()) -> None:
        self.root = Path(root).resolve()
        self.import_paths = tuple(import_paths)
        self._files: dict[tuple[Path, int], _File] = {}

    # ------------------------------------------------------------------ public

    def check(self, target: str) -> list[SchemeDiagnostic]:
        """Problems with one written ``qml:`` target."""
        _, rest = split_scheme(target)
        location, hash_, _ = rest.partition("#")
        location = location.replace("\\", "/")
        shown = location
        located = self._locate(location)

        if isinstance(located, str):
            return [SchemeDiagnostic(shown, None, None, "error", located)]

        loaded = self._load(located)

        if loaded is None:
            return [SchemeDiagnostic(shown, None, None, "error", f"qml:{shown} not found")]

        if not hash_:
            return []

        ref = parse_reference(f"qml:{location}#{rest.partition('#')[2]}")

        if not ref.source or "#" not in ref.source:
            return [SchemeDiagnostic(shown, None, None, "error", f"qml:{shown}# names no widget")]

        return self._check_widget(shown, loaded, ref.widget, element_name(ref.element))

    # API-002: changing this signature would break callers.
    def lint_file(self, path: str) -> list[SchemeDiagnostic]:  # colint: ignore[API-002]
        """Problems in one QML file that would stop a sidecar from addressing it."""
        shown = path.replace("\\", "/")
        located = self._locate(shown)

        if isinstance(located, str):
            return [SchemeDiagnostic(shown, None, None, "error", located)]

        loaded = self._load(located)

        if loaded is None:
            return [SchemeDiagnostic(shown, None, None, "error", f"qml:{shown} not found")]

        found = [SchemeDiagnostic(shown, ln, col, "error", msg) for ln, col, msg in loaded.errors]

        if loaded.root is None:
            return found

        for node in loaded.root.walk():
            if node.name is _NOT_LITERAL:
                found.append(
                    SchemeDiagnostic(
                        shown,
                        node.name_line,
                        node.name_column,
                        "error",
                        "objectName is not a string literal; sidecars cannot address it",
                    )
                )

        found.extend(self._duplicates(shown, loaded.root, None))

        return sorted(found, key=lambda d: (d.line or 0, d.column or 0))

    # API-002: changing this signature would break callers.
    def widget_elements(  # noqa: DC04 - called by the host (catalog.py)  # colint: ignore[API-002]
        self, path: str, widget: str, *, inherited: bool = True
    ) -> frozenset[str] | None:
        """The element names of one widget, or ``None`` if the file or widget does not exist.

        With ``inherited=False`` only the objects written inside the widget itself count, not
        those that come from its type or base types.
        """
        located = self._locate(path.replace("\\", "/"))
        loaded = None if isinstance(located, str) else self._load(located)

        if loaded is None or loaded.root is None:
            return None

        node = next((n for n in loaded.root.named() if n.name == widget), None)

        if node is None:
            return None

        names = {str(n.name) for n in node.walk() if isinstance(n.name, str) and n is not node}

        if inherited:
            self._inherited(loaded.path, node.type, names, [], [], set())

        return frozenset(names)

    # ------------------------------------------------------------------ checking

    def _check_widget(
        self, shown: str, loaded: _File, widget: str, element: str | None
    ) -> list[SchemeDiagnostic]:
        nodes = [n for n in (loaded.root.named() if loaded.root else ()) if n.name == widget]

        if not nodes:
            tip = _widget_hint(loaded, widget)

            return [
                SchemeDiagnostic(
                    shown, None, None, "error", f'no widget "{widget}" in {shown}{tip}'
                )
            ]

        if element is None:  # colint: ignore[API-006] - "" is not None
            return []

        node = nodes[0]
        names = {str(n.name) for n in node.walk() if isinstance(n.name, str) and n is not node}
        notes: list[str] = []
        unresolved: list[str] = []
        self._inherited(loaded.path, node.type, names, notes, unresolved, set())

        if element in names:
            return []

        known = ", ".join(sorted(names)) or "none"
        cycle = f" ({'; '.join(notes)})" if notes else ""
        found = [
            SchemeDiagnostic(
                shown,
                node.line,
                node.column,
                "error" if not unresolved else "warning",
                f'widget "{widget}" has no element "{element}" (known: {known}){cycle}'
                if not unresolved
                else f'cannot verify element "{element}" of widget "{widget}": type '
                f"{unresolved[0]} not found in the project",
            )
        ]

        return found

    def _inherited(
        self,
        origin: Path,
        type_name: str,
        names: set[str],
        notes: list[str],
        unresolved: list[str],
        seen: set[Path],
    ) -> None:
        """Add the objectNames of ``type_name``'s file and of its base types."""
        if not type_name:
            return

        file = self._resolve_type(origin, type_name)

        if file is None:
            if type_name not in _QT_TYPES:
                unresolved.append(type_name)

            return

        if file in seen:
            notes.append(f"inheritance cycle through {type_name}")

            return

        seen.add(file)
        loaded = self._load(file)

        if loaded is None or loaded.root is None:
            return

        names.update(str(n.name) for n in loaded.root.named() if n is not loaded.root)

        if isinstance(loaded.root.name, str):
            names.add(loaded.root.name)

        self._inherited(file, loaded.root.type, names, notes, unresolved, seen)

    def _duplicates(self, shown: str, node: _Node, owner: _Node | None) -> list[SchemeDiagnostic]:
        found: list[SchemeDiagnostic] = []
        scope: dict[str, list[_Node]] = {}

        for child in node.children:
            for named in self._first_named(child):
                scope.setdefault(str(named.name), []).append(named)

        for name, group in scope.items():
            if len(group) < 2:
                continue

            what = "widget" if owner is None else "element"
            where = "" if owner is None else f' in "{owner.name}"'

            for item in group:
                others = [str(o.name_line) for o in group if o is not item]
                plural = "s" if len(others) > 1 else ""
                found.append(
                    SchemeDiagnostic(
                        shown,
                        item.name_line,
                        item.name_column,
                        "error",
                        f'duplicate {what} objectName "{name}"{where} '
                        f"(also at line{plural} {', '.join(others)})",
                    )
                )

        for group in scope.values():
            for named in group:
                found.extend(self._duplicates(shown, named, named))

        # Unnamed objects can hold named ones; scan below them.
        return found

    def _first_named(self, node: _Node) -> Iterator[_Node]:
        """The nearest named objects at or below ``node`` (not through another named one)."""
        if isinstance(node.name, str):
            yield node

            return

        for child in node.children:
            yield from self._first_named(child)

    # ------------------------------------------------------------------ files

    def _locate(self, location: str) -> Path | str:
        if not location:
            return "qml: has no path"

        candidate = Path(location)
        full = (candidate if candidate.is_absolute() else self.root / candidate).resolve()

        if not full.is_relative_to(self.root):
            return f"qml:{location} is outside the project root"

        return full

    def _resolve_type(self, origin: Path, type_name: str) -> Path | None:
        directory = origin.parent
        search = [directory, *(self.root / p for p in self.import_paths)]
        loaded = self._load(origin)

        if loaded is not None:
            search[1:1] = [directory / d for d in loaded.imports_dirs]

        for folder in search:
            candidate = folder / f"{type_name}.qml"

            if candidate.is_file():
                return candidate.resolve()

            mapped = _qmldir(folder / "qmldir").get(type_name)

            if mapped and (folder / mapped).is_file():
                return (folder / mapped).resolve()

        return None

    def _load(self, path: Path) -> _File | None:
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return None

        key = (path, stamp)

        if key in self._files:
            return self._files[key]

        try:
            source = path.read_bytes()
        except OSError:
            return None

        loaded = self._parse(path, source)
        self._files[key] = loaded

        return loaded

    def _parse(self, path: Path, source: bytes) -> _File:
        parser = _qml_parser()
        tree = parser.parse(source)
        errors: list[tuple[int, int, str]] = []
        _find_errors(tree.root_node, errors)
        imports_dirs = []
        root: _Node | None = None

        for child in tree.root_node.children:
            if child.type == "ui_import":
                string = next((c for c in child.children if c.type == "string"), None)

                if string is not None:
                    imports_dirs.append(_text(string, source).strip("\"'"))
            elif child.type == "ui_object_definition" and not root:
                root = _build(child, source)

        return _File(path, root, imports_dirs, errors)


def _widget_hint(loaded: _File, widget: str) -> str:
    """Suggest the file's closest widget name, or nothing."""
    widgets = sorted({str(n.name) for n in (loaded.root.named() if loaded.root else ())})
    hint = difflib.get_close_matches(widget, widgets, n=1)
    tip = f' (did you mean "{hint[0]}"?)' if hint else ""

    return tip


def _qml_parser() -> Parser:
    """Build a tree-sitter QML parser, naming the missing extra if it cannot."""
    try:
        # NOTE: needs the optional `qtpy` extra, so only the code that uses it imports it.
        import tree_sitter_qmljs
        from tree_sitter import Language, Parser
    except ImportError as exc:
        raise ImportError("the qml: scheme needs clewkit[qtpy] (tree-sitter-qmljs)") from exc

    parser = Parser(Language(tree_sitter_qmljs.language()))

    return parser


def _text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _literal(value: Node | None, source: bytes) -> str | object:
    """The text of a plain string literal, else ``_NOT_LITERAL``."""
    if not value or value.type != "expression_statement" or value.named_child_count != 1:
        return _NOT_LITERAL

    string = value.named_children[0]

    if string.type != "string":
        return _NOT_LITERAL

    parts = [child for child in string.named_children]

    if any(part.type != "string_fragment" for part in parts):
        return _NOT_LITERAL

    return "".join(_text(part, source) for part in parts)


def _find_errors(node: Node, found: list[tuple[int, int, str]]) -> None:
    if node.is_missing:
        found.append((node.start_point[0] + 1, node.start_point[1] + 1, f"missing {node.type}"))
    elif node.type == "ERROR":
        found.append((node.start_point[0] + 1, node.start_point[1] + 1, "syntax error"))

        return

    for child in node.children:
        _find_errors(child, found)


def _build(node: Node, source: bytes) -> _Node:
    """A ``ui_object_definition`` as a tree of objects; bindings holding objects are children."""
    type_node = node.child_by_field_name("type_name") or next(
        (c for c in node.children if c.type in ("identifier", "nested_identifier")), None
    )
    type_name = _text(type_node, source).rsplit(".", 1)[-1] if type_node else ""
    out = _Node(type_name, node.start_point[0] + 1, node.start_point[1] + 1)
    initializer = next((c for c in node.children if c.type == "ui_object_initializer"), None)

    if initializer is None:
        return out

    for member in initializer.children:
        _members(member, out, source)

    return out


def _members(member: Node, out: _Node, source: bytes) -> None:
    if member.type == "ui_object_definition":
        out.children.append(_build(member, source))
    elif member.type == "ui_binding":
        key = next((c for c in member.children if c.type == "identifier"), None)
        value = member.children[-1] if member.children else None

        if key is not None and _text(key, source) == "objectName":
            out.name = _literal(value, source)
            out.name_line = key.start_point[0] + 1
            out.name_column = key.start_point[1] + 1
        else:
            _objects_in(value, out, source)
    elif member.type == "ui_inline_component":
        inner = next((c for c in member.children if c.type == "ui_object_definition"), None)

        if inner is not None:
            out.children.append(_build(inner, source))
    elif member.type in ("ui_property", "ui_property_modifier"):
        _objects_in(member.children[-1] if member.children else None, out, source)


def _objects_in(node: Node | None, out: _Node, source: bytes) -> None:
    if not node:
        return

    if node.type == "ui_object_definition":
        out.children.append(_build(node, source))

        return

    for child in node.children:
        _objects_in(child, out, source)


def _qmldir(path: Path) -> dict[str, str]:
    """``Type [version] file`` lines of a ``qmldir``: type name to relative file."""
    types: dict[str, str] = {}

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return types

    for line in lines:
        words = line.split("#", 1)[0].split()

        if words and words[0] in ("singleton", "internal"):
            words = words[1:]

        if len(words) >= 2 and words[-1].endswith(".qml") and re.fullmatch(r"[A-Z]\w*", words[0]):
            types[words[0]] = words[-1]

    return types
