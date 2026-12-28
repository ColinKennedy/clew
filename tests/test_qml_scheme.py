"""Regression tests for the ``qml:`` target scheme (``clewkit[qtpy]``).

Sidecars may name a widget by QML location instead of a catalog id::

    qml:<project-relative path>#<widget objectName>[/<element objectName>[key]]

``clew lint`` looks up a handler by the part before ``:`` and the qtpy adapter parses the
QML with tree-sitter-qmljs. Elements are found by following component types: a widget's type
resolves to a file, whose own objectNames (and those of its base types) are its elements.

The API these tests pin:

* ``QmlScheme(root, import_paths=())``; ``root`` is the project (not git) root.
* ``QmlScheme.check(target) -> list[QmlDiagnostic]`` for one ``qml:`` target.
* ``QmlScheme.lint_file(relative_path) -> list[QmlDiagnostic]`` for problems in the QML itself.
* ``QmlDiagnostic``: ``path`` (relative, forward slashes), ``line`` and ``column`` (1-based or
  ``None``), ``severity`` (``"error"`` or ``"warning"``) and ``message``. ``str()`` is vimgrep
  syntax: ``path:line:col: severity: message``, with each part after the path dropped when
  unknown.
* ``clew.schemes.handler(name)`` returns the registered handler for a scheme or ``None``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.qml import QmlScheme
    from clew.schemes import SchemeDiagnostic


from pathlib import Path

import pytest

from clew.lint import Catalog, lint
from clew.qml import QmlDiagnostic, QmlScheme
from clew.schemes import check_target, handler, split_scheme

pytest.importorskip("tree_sitter_qmljs", reason="needs clewkit[qtpy]")

# One base type shared by two widgets: ``row`` comes from the base, the rest from each file.
APP = {
    "qml/ListPanel.qml": """\
import QtQuick
Item {
    property alias model: rows.model
    ListView { id: rows; objectName: "row" }
}
""",
    "qml/ShotList.qml": """\
import QtQuick
ListPanel {
    TextField { objectName: "filter" }
}
""",
    "qml/NotesPanel.qml": """\
import QtQuick
ListPanel {
    TextField { objectName: "input" }
}
""",
    "qml/Panels.qml": """\
import QtQuick
Item {
    ShotList   { objectName: "shot_list" }
    NotesPanel { objectName: "notes" }
}
""",
}


def _scheme(root: Path, *import_paths: str) -> QmlScheme:
    return QmlScheme(root, import_paths=import_paths)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _errors(diagnostics: list[SchemeDiagnostic]) -> list[SchemeDiagnostic]:
    return [d for d in diagnostics if d.severity == "error"]


@pytest.fixture
def app(tmp_path: Path) -> Path:
    _write(tmp_path, APP)

    return tmp_path


# --------------------------------------------------------------------------- resolving targets


def test_widget_alone_resolves(app: Path) -> None:
    """Resolve a QML widget without requiring an element."""
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list")


def test_element_declared_in_the_widgets_own_file(app: Path) -> None:
    """Find a control declared in its widget's own file."""
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list/filter")


def test_element_inherited_from_the_base_type(app: Path) -> None:
    """Resolve a control inherited from a QML base type."""
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list/row")
    assert [] == _scheme(app).check("qml:qml/Panels.qml#notes/row")


def test_element_key_in_brackets_is_ignored_by_the_check(app: Path) -> None:
    """Ignore runtime row keys when validating a declared element."""
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list/row[<shot>]")
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list/row[latest]")


def test_another_widgets_element_does_not_leak(app: Path) -> None:
    """Keep one widget's elements out of another widget's namespace."""
    found = _scheme(app).check("qml:qml/Panels.qml#notes/filter")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 1 == len(_errors(found))
    assert "filter" in found[0].message and "notes" in found[0].message
    assert 1 == len(_errors(_scheme(app).check("qml:qml/Panels.qml#shot_list/input")))


def test_multi_level_base_chain(tmp_path: Path) -> None:
    """Follow multiple levels of QML inheritance."""
    _write(
        tmp_path,
        {
            "qml/Base.qml": 'import QtQuick\nItem { Item { objectName: "from_base" } }\n',
            "qml/Mid.qml": 'import QtQuick\nBase { Item { objectName: "from_mid" } }\n',
            "qml/Leaf.qml": 'import QtQuick\nMid { Item { objectName: "from_leaf" } }\n',
            "qml/Panels.qml": 'import QtQuick\nItem { Leaf { objectName: "leaf" } }\n',
        },
    )

    for element in ("from_base", "from_mid", "from_leaf"):
        assert [] == _scheme(tmp_path).check(f"qml:qml/Panels.qml#leaf/{element}")


def test_deeper_path_checks_only_the_first_element_segment(app: Path) -> None:
    """Validate the first declared control in a deeper runtime path."""
    # Matches clew's catalog rule: ``panel/tabs/first`` needs element ``tabs``.
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list/filter/anything")
    assert 1 == len(_errors(_scheme(app).check("qml:qml/Panels.qml#shot_list/nope/anything")))


def test_several_widgets_in_one_file_stay_separate(app: Path) -> None:
    """Resolve widgets independently even when they share a QML file."""
    scheme = _scheme(app)
    assert [] == scheme.check("qml:qml/Panels.qml#shot_list/filter")
    assert [] == scheme.check("qml:qml/Panels.qml#notes/input")


def test_elements_declared_in_place_without_a_separate_type(tmp_path: Path) -> None:
    """Recognize inline controls without separate component files."""
    _write(
        tmp_path,
        {
            "qml/Inline.qml": """\
import QtQuick
Item {
    Item {
        objectName: "card"
        Text { objectName: "title" }
    }
}
""",
        },
    )
    assert [] == _scheme(tmp_path).check("qml:qml/Inline.qml#card/title")


def test_same_element_name_in_different_widgets_is_fine(app: Path) -> None:
    """Allow separate widgets to reuse an element name."""
    assert [] == _scheme(app).lint_file("qml/Panels.qml")
    assert [] == _scheme(app).lint_file("qml/ShotList.qml")
    assert [] == _scheme(app).lint_file("qml/NotesPanel.qml")


def test_delegate_inside_repeater_counts_as_an_element(tmp_path: Path) -> None:
    """Find addressable controls inside repeater delegates."""
    _write(
        tmp_path,
        {
            "qml/Grid.qml": """\
import QtQuick
Item {
    Repeater {
        delegate: Rectangle { objectName: "cell" }
    }
}
""",
            "qml/Panels.qml": 'import QtQuick\nItem { Grid { objectName: "grid" } }\n',
        },
    )
    assert [] == _scheme(tmp_path).check("qml:qml/Panels.qml#grid/cell")


def test_file_only_target_has_no_widget_to_check(app: Path) -> None:
    """Accept a file-only QML reference without attempting widget lookup."""
    assert [] == _scheme(app).check("qml:qml/Panels.qml")


# --------------------------------------------------------------------------- bad targets


def test_missing_file(app: Path) -> None:
    """Identify missing QML source files."""
    found = _scheme(app).check("qml:qml/Nope.qml#shot_list")
    assert ["error"] == [d.severity for d in found]
    assert "qml:qml/Nope.qml not found" == found[0].message


def test_unknown_widget_suggests_the_closest_name(app: Path) -> None:
    """Suggest a close widget name when the requested one is misspelled."""
    found = _scheme(app).check("qml:qml/Panels.qml#shot_lst")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert len(found) == 1 and found[0].severity == "error"
    assert 'no widget "shot_lst" in qml/Panels.qml' in found[0].message
    assert 'did you mean "shot_list"' in found[0].message


def test_unknown_widget_with_nothing_close_gives_no_suggestion(app: Path) -> None:
    """Avoid misleading suggestions when no widget name is close."""
    found = _scheme(app).check("qml:qml/Panels.qml#zzzzzz")
    assert "did you mean" not in found[0].message


def test_empty_fragment_is_an_error(app: Path) -> None:
    """Reject a QML target with an empty widget fragment."""
    assert 1 == len(_errors(_scheme(app).check("qml:qml/Panels.qml#")))
    assert 1 == len(_errors(_scheme(app).check("qml:qml/Panels.qml#/row")))


# API-002: pytest passes the fixture.
def test_path_is_resolved_from_the_project_root_not_the_working_directory(  # colint: ignore[API-002]  # noqa: E501
    app: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolve relative QML paths from the project regardless of working directory."""
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    monkeypatch.chdir(elsewhere)
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list")


def test_no_git_repository_is_needed_or_consulted(app: Path) -> None:
    """Keep source checks usable outside a Git checkout."""
    assert not (app / ".git").exists()
    assert [] == _scheme(app).check("qml:qml/Panels.qml#shot_list")


def test_path_cannot_escape_the_project_root(  # colint: ignore[API-002] - pytest passes the fixture
    app: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Reject references that leave the declared project directory."""
    outside = tmp_path_factory.mktemp("outside")
    _write(outside, {"Evil.qml": 'import QtQuick\nItem { Item { objectName: "w" } }\n'})

    for target in (
        f"qml:../{outside.name}/Evil.qml#w",
        f"qml:{(outside / 'Evil.qml').as_posix()}#w",
    ):
        found = _scheme(app).check(target)
        assert 1 == len(_errors(found)), target
        assert "outside" in found[0].message


def test_windows_separators_are_accepted_and_reported_with_forward_slashes(app: Path) -> None:
    """Normalize Windows separators in portable QML diagnostics."""
    assert [] == _scheme(app).check("qml:qml\\Panels.qml#shot_list")
    found = _scheme(app).check("qml:qml\\Gone.qml#x")
    assert "\\" not in str(found[0])


# --------------------------------------------------------------------------- the QML itself


def test_non_literal_object_name_is_an_error_at_its_line(tmp_path: Path) -> None:
    """Report a nonliteral object name at the declaration line."""
    _write(
        tmp_path,
        {
            "qml/Panels.qml": """\
import QtQuick
Item {
    property string which: "a"
    Item { objectName: which }
    Item { objectName: "x" + which }
    Item { objectName: panelId === "a" ? "one" : "two" }
    Item { objectName: "fine" }
}
""",
        },
    )
    found = _scheme(tmp_path).lint_file("qml/Panels.qml")
    assert [4, 5, 6] == [d.line for d in found]
    assert all(d.severity == "error" and "string literal" in d.message for d in found)
    assert all(d.path == "qml/Panels.qml" and d.column for d in found)


def test_single_quoted_literal_is_still_a_literal(tmp_path: Path) -> None:
    """Accept single-quoted literal names during QML inspection."""
    _write(tmp_path, {"qml/P.qml": "import QtQuick\nItem { Item { objectName: 'w' } }\n"})
    assert [] == _scheme(tmp_path).check("qml:qml/P.qml#w")


def test_duplicate_widget_reports_every_location(tmp_path: Path) -> None:
    """Report every location involved in a duplicate widget name."""
    _write(
        tmp_path,
        {
            "qml/Panels.qml": """\
import QtQuick
Item {
    Item { objectName: "notes" }
    Item { objectName: "other" }
    Item { objectName: "notes" }
}
""",
        },
    )
    found = _scheme(tmp_path).lint_file("qml/Panels.qml")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [3, 5] == [d.line for d in found]
    assert "also at line 5" in found[0].message
    assert "also at line 3" in found[1].message

    # Vimgrep has no multi-line form: each location is its own well-formed line.
    for diagnostic in found:
        prefix = f"qml/Panels.qml:{diagnostic.line}:{diagnostic.column}: error: "
        assert str(diagnostic).startswith(prefix)


def test_duplicate_element_inside_one_widget_is_an_error(tmp_path: Path) -> None:
    """Reject duplicate element names within one widget."""
    _write(
        tmp_path,
        {
            "qml/Panels.qml": """\
import QtQuick
Item {
    Item {
        objectName: "w"
        Item { objectName: "row" }
        Item { objectName: "row" }
    }
}
""",
        },
    )
    found = _scheme(tmp_path).lint_file("qml/Panels.qml")
    assert [5, 6] == [d.line for d in found]


def test_object_name_in_comments_and_strings_is_ignored(tmp_path: Path) -> None:
    """Ignore apparent object names embedded in comments or strings."""
    _write(
        tmp_path,
        {
            "qml/P.qml": """\
import QtQuick
// Item { objectName: "ghost" }
/* Item { objectName: "ghost2" } */
Item {
    property string note: 'objectName: "ghost3"'
    Item { objectName: "real" }
}
""",
        },
    )
    scheme = _scheme(tmp_path)
    assert [] == scheme.check("qml:qml/P.qml#real")

    for ghost in ("ghost", "ghost2", "ghost3"):
        assert 1 == len(_errors(scheme.check(f"qml:qml/P.qml#{ghost}")))


def test_syntax_error_is_reported_with_a_location_not_a_crash(tmp_path: Path) -> None:
    """Report QML syntax errors with locations instead of crashing."""
    _write(tmp_path, {"qml/Bad.qml": "import QtQuick\nItem {\n    Item { objectName: \n"})
    found = _scheme(tmp_path).lint_file("qml/Bad.qml")
    assert found and found[0].severity == "error" and found[0].line is not None


def test_empty_file_has_no_widgets(tmp_path: Path) -> None:
    """Treat an empty QML file as having no declared widgets."""
    _write(tmp_path, {"qml/Empty.qml": ""})
    assert 1 == len(_errors(_scheme(tmp_path).check("qml:qml/Empty.qml#w")))


# --------------------------------------------------------------------------- finding types


def test_type_in_a_subfolder_via_import_path(tmp_path: Path) -> None:
    """Locate types in subdirectories reached through import paths."""
    _write(
        tmp_path,
        {
            "qml/Panels.qml": 'import QtQuick\nItem { Card { objectName: "card" } }\n',
            "qml/components/Card.qml": 'import QtQuick\nItem { Item { objectName: "title" } }\n',
        },
    )
    assert [] == _scheme(tmp_path, "qml/components").check("qml:qml/Panels.qml#card/title")
    without = _scheme(tmp_path).check("qml:qml/Panels.qml#card/title")
    assert without and all(d.severity == "warning" for d in without)


def test_qmldir_maps_a_type_to_a_file(tmp_path: Path) -> None:
    """Resolve component filenames through qmldir declarations."""
    _write(
        tmp_path,
        {
            "qml/Panels.qml": 'import QtQuick\nItem { Card { objectName: "card" } }\n',
            "qml/qmldir": "module Demo\nCard 1.0 parts/CardImpl.qml\n",
            "qml/parts/CardImpl.qml": 'import QtQuick\nItem { Item { objectName: "title" } }\n',
        },
    )
    assert [] == _scheme(tmp_path).check("qml:qml/Panels.qml#card/title")


def test_same_folder_wins_over_import_path(tmp_path: Path) -> None:
    """Prefer a local QML component over a conflicting imported type."""
    _write(
        tmp_path,
        {
            "qml/Panels.qml": 'import QtQuick\nItem { Card { objectName: "card" } }\n',
            "qml/Card.qml": 'import QtQuick\nItem { Item { objectName: "local" } }\n',
            "lib/Card.qml": 'import QtQuick\nItem { Item { objectName: "lib" } }\n',
        },
    )
    scheme = _scheme(tmp_path, "lib")
    assert [] == scheme.check("qml:qml/Panels.qml#card/local")
    assert 1 == len(_errors(scheme.check("qml:qml/Panels.qml#card/lib")))


def test_builtin_qt_types_are_not_warned_about(tmp_path: Path) -> None:
    """Avoid false unresolved-type warnings for built-in Qt controls."""
    _write(
        tmp_path,
        {"qml/P.qml": 'import QtQuick\nRectangle { Text { objectName: "label" } }\n'},
    )
    assert [] == _scheme(tmp_path).check("qml:qml/P.qml#label")


def test_unresolved_type_is_a_warning_not_an_error(tmp_path: Path) -> None:
    """Warn about unknown QML types without rejecting the entire file."""
    _write(
        tmp_path,
        {"qml/P.qml": 'import QtQuick\nItem { Mystery { objectName: "m" } }\n'},
    )
    found = _scheme(tmp_path).check("qml:qml/P.qml#m/anything")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["warning"] == [d.severity for d in found]
    assert "Mystery" in found[0].message and "cannot verify" in found[0].message
    # The widget itself is still verified.
    assert [] == _scheme(tmp_path).check("qml:qml/P.qml#m")


def test_inheritance_cycle_terminates_with_a_warning(tmp_path: Path) -> None:
    """Stop following cyclic inheritance and explain the incomplete lookup."""
    _write(
        tmp_path,
        {
            "qml/A.qml": 'import QtQuick\nB { Item { objectName: "from_a" } }\n',
            "qml/B.qml": 'import QtQuick\nA { Item { objectName: "from_b" } }\n',
            "qml/P.qml": 'import QtQuick\nItem { A { objectName: "w" } }\n',
        },
    )
    scheme = _scheme(tmp_path)
    assert [] == scheme.check("qml:qml/P.qml#w/from_a")
    assert [] == scheme.check("qml:qml/P.qml#w/from_b")
    missing = scheme.check("qml:qml/P.qml#w/nope")
    assert any("cycle" in d.message for d in missing)


def test_a_type_that_instantiates_itself_terminates(tmp_path: Path) -> None:
    """Terminate inspection when a QML type instantiates itself."""
    _write(
        tmp_path,
        {
            "qml/Tree.qml": 'import QtQuick\nItem { Tree { objectName: "child" } }\n',
            "qml/P.qml": 'import QtQuick\nItem { Tree { objectName: "t" } }\n',
        },
    )
    assert [] == _scheme(tmp_path).check("qml:qml/P.qml#t/child")


def test_inherited_elements_are_cached_not_reparsed(
    app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reuse inherited element information rather than parsing each base again."""
    scheme = _scheme(app)
    reads: list[Path] = []
    original = Path.read_bytes

    def counting(self: Path) -> bytes:
        reads.append(self)

        return original(self)

    monkeypatch.setattr(Path, "read_bytes", counting)

    for _ in range(5):
        scheme.check("qml:qml/Panels.qml#shot_list/row")

    assert len([p for p in reads if p.name == "ListPanel.qml"]) <= 1


# --------------------------------------------------------------------------- output and registry


def test_vimgrep_format_with_line_and_column() -> None:
    """Include line and column in editor-compatible diagnostics."""
    diagnostic = QmlDiagnostic("qml/Panels.qml", 12, 5, "error", "objectName is not a literal")
    assert "qml/Panels.qml:12:5: error: objectName is not a literal" == str(diagnostic)


def test_vimgrep_format_drops_unknown_parts() -> None:
    """Omit unavailable coordinates from editor diagnostics."""
    assert "a/B.qml:3: error: m" == str(QmlDiagnostic("a/B.qml", 3, None, "error", "m"))
    assert "a/B.qml: error: m" == str(QmlDiagnostic("a/B.qml", None, None, "error", "m"))


def test_diagnostic_paths_are_relative_to_the_project_root(app: Path) -> None:
    """Report source locations relative to the project root."""
    found = _scheme(app).check("qml:qml/Nope.qml#x")
    assert not Path(found[0].path).is_absolute()
    assert str(app) not in str(found[0])


def test_scheme_is_registered_for_the_qml_name() -> None:
    """Route QML references to the registered scheme implementation."""
    assert handler("qml") is not None
    assert handler("qmlx") is None
    assert handler("") is None


def test_unknown_scheme_is_a_lint_error_not_a_crash() -> None:
    """Diagnose unknown schemes during lint without crashing."""
    found = check_target("qmlx:qml/Panels.qml#w", root=Path("."))
    assert len(found) == 1 and found[0].severity == "error"
    assert 'unknown scheme "qmlx"' in found[0].message


def test_plain_widget_ids_are_not_treated_as_schemes() -> None:
    """Keep plain widget names outside scheme dispatch."""
    assert (None, "shot_list/row[<shot>]") == split_scheme("shot_list/row[<shot>]")
    assert ("qml", "qml/P.qml#w") == split_scheme("qml:qml/P.qml#w")
    # A Windows drive letter is a path, not a one-letter scheme.
    assert (None, "C:/proj/P.qml#w") == split_scheme("C:/proj/P.qml#w")


def test_widget_elements_lists_declared_and_inherited_names(app: Path) -> None:
    """Expose both local and inherited elements for widget discovery."""
    scheme = _scheme(app)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert scheme.widget_elements("qml/Panels.qml", "shot_list") == frozenset({"row", "filter"})
    assert scheme.widget_elements("qml/Panels.qml", "shot_list", inherited=False) == frozenset()
    assert scheme.widget_elements("qml/Panels.qml", "nope") is None
    assert scheme.widget_elements("qml/Gone.qml", "x") is None


@pytest.mark.parametrize("element, ok", [("row", True), ("rwo", False)])
def test_lint_checks_a_sidecars_widget_alias_against_the_qml(
    app: Path, element: str, ok: bool
) -> None:
    """Validate the sidecar alias against its actual QML declaration."""
    scenarios = app / "scenarios"
    scenarios.mkdir()
    (scenarios / "read.feature").write_text(
        "Feature: Read\n  Scenario: Read a row\n    # step: read\n"
        "    Then the user looks at the row\n",
        encoding="utf-8",
    )
    (scenarios / "read.layout.yaml").write_text(
        "version: 1\nfeature: read.feature\nscenario: Read a row\n"
        "widgets:\n  shot_list: qml:qml/Panels.qml#shot_list\n"
        f"start: [shot_list]\nsteps:\n  read:\n    explanation: shot_list/{element}\n",
        encoding="utf-8",
    )
    report = lint(scenarios, Catalog({"shot_list": frozenset({"row"})}), root=app)
    assert report.ok == ok, report.diagnostics

    if not ok:
        assert any(f'"{element}"' in d.message for d in report.diagnostics)
