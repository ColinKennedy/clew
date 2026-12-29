"""Regression tests for the ``python:`` scheme and the sidecar ``widgets:`` aliases."""

from __future__ import annotations

from pathlib import Path

import pytest

from clew import Catalog, load_scenario
from clew.lint import _project_root, lint
from clew.pyscheme import PythonScheme
from clew.schemes import check_target, parse_reference

FEATURE = """\
Feature: Open a shot

  Scenario: Open a shot
    # step: pick
    When the user picks "p1" in the project picker
      \"\"\"
      Pick it.
      \"\"\"
    Then the user looks at the shot list
      \"\"\"
      See it.
      \"\"\"
"""

WIDGETS = {
    "app/__init__.py": "",
    "app/base.py": "class ListWidget:\n    row = 1\n    _private = 2\n",
    "app/shots.py": (
        "from app.base import ListWidget\n"
        "\n"
        "class ShotList(ListWidget):\n"
        "    filter: int = 0\n"
        "\n"
        "class Plain:\n"
        "    pass\n"
    ),
}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Write the sample widget project."""
    _write(tmp_path, WIDGETS)

    return tmp_path


# --------------------------------------------------------------------------- parsing


def test_scheme_less_dotted_path_is_a_python_class() -> None:
    """Resolve an unprefixed dotted path as a Python class."""
    ref = parse_reference("foo.bar.Fizz/row[<shot>]")
    assert (ref.scheme, ref.widget, ref.element, ref.source) == (
        "python",
        "Fizz",
        "row[<shot>]",
        "python:foo.bar.Fizz",
    )


def test_explicit_python_scheme_matches_the_scheme_less_form() -> None:
    """Treat explicit and implicit Python references equivalently."""
    assert parse_reference("python:foo.bar.Fizz/row") == parse_reference("foo.bar.Fizz/row")


def test_plain_id_is_not_a_reference() -> None:
    """Keep a plain widget ID available for catalog lookup."""
    ref = parse_reference("shot_list/row")
    assert (ref.scheme, ref.widget, ref.element, ref.source) == (None, "shot_list", "row", None)


def test_qml_reference_splits_path_widget_and_element() -> None:
    """Separate the QML file, widget and element in a target reference."""
    ref = parse_reference("qml:qml/Panels.qml#shot_list/row[<shot>]")
    assert (ref.scheme, ref.widget, ref.element) == ("qml", "shot_list", "row[<shot>]")
    assert "qml:qml/Panels.qml#shot_list" == ref.source


# --------------------------------------------------------------------------- checking


def test_class_and_own_element(project: Path) -> None:
    """Resolve a public element declared directly on its Python class."""
    scheme = PythonScheme(project)
    assert [] == scheme.check("app.shots.ShotList")
    assert [] == scheme.check("app.shots.ShotList/filter")


def test_inherited_element_resolved_across_modules(project: Path) -> None:
    """Find inherited controls defined in another Python module."""
    assert [] == PythonScheme(project).check("app.shots.ShotList/row[<shot>]")


def test_private_attribute_is_not_an_element(project: Path) -> None:
    """Exclude private attributes from addressable UI elements."""
    found = PythonScheme(project).check("app.shots.ShotList/_private")
    assert len(found) == 1 and found[0].severity == "error"


def test_missing_element_lists_what_exists(project: Path) -> None:
    """List available controls when an element lookup fails."""
    found = PythonScheme(project).check("app.shots.Plain/row")
    assert "error" == found[0].severity
    assert 'no element "row"' in found[0].message and "known: none" in found[0].message


def test_missing_class_suggests_the_closest(project: Path) -> None:
    """Suggest the closest available class for a misspelled reference."""
    found = PythonScheme(project).check("app.shots.ShotLst")
    assert 'did you mean "ShotList"' in found[0].message
    assert "app/shots.py" == found[0].path


def test_missing_module(project: Path) -> None:
    """Explain which Python module could not be located."""
    found = PythonScheme(project).check("app.nope.Thing")
    assert 'module "app.nope" not found' in found[0].message


def test_src_layout_is_searched(tmp_path: Path) -> None:
    """Discover referenced classes in projects using a src directory."""
    _write(tmp_path, {"src/pkg/w.py": "class W:\n    row = 1\n"})
    assert [] == PythonScheme(tmp_path).check("pkg.w.W/row")


def test_unresolvable_base_class_is_a_warning(tmp_path: Path) -> None:
    """Warn when an unresolved base prevents complete element discovery."""
    _write(tmp_path, {"m.py": "from elsewhere import Thing\nclass W(Thing):\n    a = 1\n"})
    scheme = PythonScheme(tmp_path)
    assert [] == scheme.check("m.W/a")
    found = scheme.check("m.W/b")
    assert ["warning"] == [d.severity for d in found]


def test_relative_import_of_a_base(tmp_path: Path) -> None:
    """Follow relative imports when locating inherited controls."""
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/base.py": "class B:\n    row = 1\n",
            "pkg/w.py": "from .base import B\nclass W(B):\n    pass\n",
        },
    )
    assert [] == PythonScheme(tmp_path).check("pkg.w.W/row")


def test_base_cycle_terminates(tmp_path: Path) -> None:
    """Terminate lookup on cyclic Python inheritance."""
    _write(tmp_path, {"m.py": "class A(B):\n    a = 1\nclass B(A):\n    b = 1\n"})
    scheme = PythonScheme(tmp_path)
    assert [] == scheme.check("m.A/b")
    assert "error" == scheme.check("m.A/zzz")[0].severity


def test_syntax_error_is_reported_with_a_line(tmp_path: Path) -> None:
    """Locate Python syntax errors on their source lines."""
    _write(tmp_path, {"m.py": "class A(:\n"})
    found = PythonScheme(tmp_path).check("m.A")
    assert found[0].severity == "error" and found[0].line == 1


def test_check_target_routes_scheme_less_dotted_paths(project: Path) -> None:
    """Send unprefixed dotted targets to the Python checker."""
    assert [] == check_target("app.shots.ShotList/row", root=project)
    assert [] == check_target("shot_list/row", root=project)
    assert "error" == check_target("python:app.shots.Nope", root=project)[0].severity


# --------------------------------------------------------------------------- sidecars


def _scenario_dir(root: Path, layout: str) -> Path:
    scenarios = root / "scenarios"
    _write(
        scenarios.parent,
        {
            "scenarios/open.feature": FEATURE,
            "scenarios/open.layout.yaml": layout,
        },
    )

    return scenarios


def _lint_messages(project: Path, layout: str) -> list[str]:
    """Lint a scenario with this sidecar and return the printed diagnostics."""
    report = lint(_scenario_dir(project, layout), root=project)
    messages = [str(d) for d in report.diagnostics]

    return messages


def test_lint_checks_python_references_in_a_sidecar(project: Path) -> None:
    """Validate sidecar references against Python source."""
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
start: [app.shots.ShotList]
steps:
  pick:
    action: app.shots.ShotList/row
    explanation: app.shots.ShotList/nope
"""
    messages = _lint_messages(project, layout)
    assert 1 == len(messages), messages
    assert 'no element "nope"' in messages[0] and ":8:" in messages[0]


def test_widgets_alias_expands_and_keeps_the_short_id(project: Path) -> None:
    """Keep short widget IDs usable after resolving their aliases."""
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
widgets:
  shots: app.shots.ShotList
start: [shots]
steps:
  pick:
    action: shots/row
    explanation: shots
"""
    scenarios = _scenario_dir(project, layout)
    assert lint(scenarios, root=project).ok
    scenario = load_scenario(scenarios / "open.feature")
    assert scenario.start == frozenset({"shots"})
    assert "shots/row" == str(scenario.steps[0].action_target)


def test_alias_target_is_checked_through_its_reference(project: Path) -> None:
    """Validate each alias target against its declared source."""
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
widgets:
  shots: app.shots.ShotList
steps:
  pick:
    action: shots/missing
    explanation: shots
"""
    report = lint(_scenario_dir(project, layout), root=project)
    assert any('no element "missing"' in d.message for d in report.diagnostics)


def test_bad_aliases_are_reported(project: Path) -> None:
    """Report invalid widget alias definitions."""
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
widgets:
  plain_id: shot_list
  with_element: app.shots.ShotList/row
  "bad-name": app.shots.ShotList
steps:
  pick:
    action: plain_id
    explanation: plain_id
"""
    messages = [d.message for d in lint(_scenario_dir(project, layout), root=project).diagnostics]
    assert any("neither a 'scheme:location'" in m for m in messages)
    assert any("not an element" in m for m in messages)
    assert any("letters, digits" in m for m in messages)


def test_unknown_scheme_in_a_sidecar_is_an_error(project: Path) -> None:
    """Reject unknown target schemes in layout files."""
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
steps:
  pick:
    action: qmlx:a/B.qml#w
    explanation: qmlx:a/B.qml#w
"""
    messages = [d.message for d in lint(_scenario_dir(project, layout), root=project).diagnostics]
    assert 'unknown scheme "qmlx"' in messages[0]


def test_catalog_ids_still_go_through_the_catalog(project: Path) -> None:
    """Keep ordinary widget IDs subject to catalog validation."""
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
steps:
  pick:
    action: shot_list/row
    explanation: shot_list
"""
    catalog = Catalog.from_data({"widgets": {"shot_list": {"elements": ["row"]}}})
    assert lint(_scenario_dir(project, layout), catalog, root=project).ok
    empty = Catalog.from_data({"widgets": ["other"]})
    assert not lint(_scenario_dir(project, layout), empty, root=project).ok


def test_qml_references_in_a_sidecar(project: Path) -> None:
    """Resolve QML targets declared alongside scenario steps."""
    pytest.importorskip("tree_sitter_qmljs", reason="needs clewkit[qtpy]")
    _write(
        project,
        {
            "qml/ListPanel.qml": 'import QtQuick\nItem { ListView { objectName: "row" } }\n',
            "qml/ShotList.qml": (
                'import QtQuick\nListPanel { TextField { objectName: "filter" } }\n'
            ),
            "qml/Panels.qml": 'import QtQuick\nItem { ShotList { objectName: "shot_list" } }\n',
        },
    )
    layout = """\
version: 1
feature: open.feature
scenario: Open a shot
widgets:
  shot_list: qml:qml/Panels.qml#shot_list
start: [shot_list]
steps:
  pick:
    action: shot_list/row[<shot>]
    explanation: qml:qml/Panels.qml#shot_list/missing
"""
    # <shot> is not a column here, so lint also reports the slot; only the QML result matters.
    messages = [d.message for d in lint(_scenario_dir(project, layout), root=project).diagnostics]
    assert any('has no element "missing"' in m for m in messages)
    assert not any('"row"' in m for m in messages)


def test_root_defaults_to_the_nearest_pyproject_not_git(tmp_path: Path) -> None:
    """Use the nearest Python project boundary when resolving references."""
    (tmp_path / ".git").mkdir()
    inner = tmp_path / "inner" / "scenarios"
    inner.mkdir(parents=True)
    (tmp_path / "inner" / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert _project_root(inner) == (tmp_path / "inner").resolve()
