"""C1: scenario loading, fact vocabulary, visible-set replay and ``clew lint``."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchmarks.host_fixture import HOST_ROOT, package_name

from clew import (
    Catalog,
    Fact,
    ObservedState,
    ScenarioError,
    Target,
    UnknownPhrase,
    Vocabulary,
    WidgetChange,
    WidgetChangeKind,
    check_scenario,
    default_vocabulary,
    load_library,
    load_scenario,
)
from clew.cli import main
from clew.lint import LintReport, lint
from clew.loader import parse_scenario
from clew.writer import render_layout

FIXTURES = Path(__file__).parent / "fixtures"
GOOD, BROKEN = FIXTURES / "good", FIXTURES / "broken"
CATALOG = FIXTURES / "catalog.yaml"
HOST_SCENARIOS = HOST_ROOT / "scenarios"

# --------------------------------------------------------------------------- lint


EXPECTED_BROKEN = [
    ("anchors.feature", 7, "duplicate step anchor 'one'"),
    ("anchors.feature", 4, "Gherkin step before the first '# step:' anchor"),
    ("anchors.layout.yaml", 4, "step 'ghost' has no '# step: ghost' anchor"),
    ("anchors.feature", 8, "step 'two' has no entry under 'steps:'"),
    ("chunks.layout.yaml", 2, "chunk 'gappy' steps ['a', 'c'] are not consecutive"),
    ("chunks.layout.yaml", 3, "chunk 'backwards' steps ['b', 'a'] are not consecutive"),
    ("chunks.layout.yaml", 4, "chunk 'unknown' names unknown step(s) ['nope']"),
    ("facts.feature", 5, "unknown fact phrasing: 'the moon is full'"),
    ("facts.feature", 7, "unknown fact phrasing: 'everything is great'"),
    ("facts.feature", 10, "doc strings (tips) belong on When"),
    ("no_sidecar.feature", None, "missing layout sidecar no_sidecar.layout.yaml"),
    ("slots.layout.yaml", 3, "slot <take> is not in the Examples columns"),
    ("slots.feature", 9, "Examples column 'unused' is not used"),
    ("syntax.feature", 6, "Gherkin syntax error"),
    ("targets.feature", 18, "step 'two-whens' has more than one When line"),
    ("targets.feature", 5, "step 'when-no-action' has a When but no 'action' target"),
    ("targets.layout.yaml", 3, "step 'when-no-action' has 'explanation' but no 'looks at' line"),
    ("targets.layout.yaml", 5, "step 'action-no-when' has 'action' but no When line"),
    (
        "targets.feature",
        11,
        "step 'look-no-explanation' has a 'looks at' line but no 'explanation'",
    ),
    (
        "targets.layout.yaml",
        9,
        "step 'explanation-no-look' has 'explanation' but no 'looks at' line",
    ),
    ("widgets.layout.yaml", 7, "unknown key 'sideways' in step 'only'"),
    ("widgets.layout.yaml", 1, "unknown widget 'gizmo_panel'"),
    ("widgets.layout.yaml", 4, "widget 'shot_list' has no element 'cell'"),
    ("widgets.layout.yaml", 6, "unknown widget 'nowhere'"),
    ("orphan.layout.yaml", None, "layout sidecar has no matching orphan.feature"),
]


# --------------------------------------------------------------------------- facts and vocabulary


def test_fact_parse_round_trip() -> None:
    """Preserve the meaning of a fact across parsing and formatting."""
    for text in ("logged_in()", "selected(shot=<shot>)", "status(shot=sh1, status=WIP)"):
        assert str(Fact.parse(text)) == text

    assert Fact.parse("logged_in") == Fact.of("logged_in")

    for bad in ("", "x(a)", "x(a=1", "x(a=1, a=2)", "(a=1)"):
        with pytest.raises(ValueError):
            Fact.parse(bad)


def test_wildcard_matching_is_one_way() -> None:
    """Allow wildcards in requirements without treating unknown results as proof."""
    any_version = Fact.of("selected", version="*")
    v3 = Fact.of("selected", version="v003")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert any_version.matches(v3) and any_version.matches(any_version)
    assert not v3.matches(any_version)
    assert not any_version.matches(Fact.of("selected", shot="sh1"))
    assert not any_version.matches(Fact.of("selected", version="v1", shot="sh1"))

    state = ObservedState(facts=frozenset({v3}))
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert state.has(any_version) and state.has(v3)
    assert state.missing([any_version, v3]) == frozenset()
    assert {v3} == ObservedState(facts=frozenset({any_version})).missing([v3])


def test_default_vocabulary() -> None:
    """Recognize the built-in vocabulary used by authored scenarios."""
    vocab = default_vocabulary()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert vocab.parse("the user is logged in") == Fact.of("logged_in")
    assert vocab.parse('shot "<shot>" is selected') == Fact.of("selected", shot="<shot>")
    assert vocab.parse('project  "ORBIT"   is selected') == Fact.of("selected", project="ORBIT")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert vocab.parse("a version is selected") == Fact.of("selected", version="*")
    assert vocab.parse("an asset is selected") == Fact.of("selected", asset="*")
    assert vocab.parse('the status of task "t1" is "WIP"') == Fact.of(
        "status", task="t1", status="WIP"
    )

    with pytest.raises(UnknownPhrase):
        vocab.parse("the moon is full")

    with pytest.raises(UnknownPhrase):
        vocab.parse("the user is logged in now")


def test_app_vocabulary_extends_and_overrides() -> None:
    """Allow hosts to extend or replace built-in fact patterns."""
    vocab = default_vocabulary()
    vocab.define('the node "{node}" is cooked', "cooked(node={node})")
    vocab.define("the user is logged in", "session(state=active)")  # later wins
    vocab.define("the {thing} is open", lambda c: Fact.of("open", widget=c["thing"]))
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert vocab.parse('the node "<node>" is cooked') == Fact.of("cooked", node="<node>")
    assert vocab.parse("the user is logged in") == Fact.of("session", state="active")
    assert vocab.parse("the chat is open") == Fact.of("open", widget="chat")
    assert default_vocabulary().parse("the user is logged in") == Fact.of("logged_in")

    with pytest.raises(ValueError, match="not captured"):
        Vocabulary().define("x is on", "on(x={x})")

    with pytest.raises(ValueError):
        Vocabulary().define("{x} and {x}", "both(a={x})")


# --------------------------------------------------------------------------- loading


def test_personal_action_needs_a_result_and_round_trips() -> None:
    """Require observable results for personal actions and preserve them on reload."""
    feature = (GOOD / "review_version.feature").read_text(encoding="utf8")
    layout = (GOOD / "review_version.layout.yaml").read_text(encoding="utf8")
    marked = layout.replace("  pick-version:", "  pick-version:\n    perform: user")
    scenario = parse_scenario(feature, marked, name="review_version")
    assert ["pick-version"] == [s.id for s in scenario.steps if s.user_input]
    written = render_layout(scenario, "review_version.feature")
    assert parse_scenario(feature, written, name="review_version").steps == scenario.steps
    invalid = layout.replace("  filter-shots:", "  filter-shots:\n    perform: user")

    with pytest.raises(ScenarioError, match="observable result"):
        parse_scenario(feature, invalid, name="review_version")


def test_load_good_scenario() -> None:
    """Load a valid Gherkin scenario together with its layout."""
    scenario = load_scenario(GOOD / "review_version.feature")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "Play a version of a shot" == scenario.name
    assert "review_version.feature" == scenario.feature
    assert ["filter-shots", "pick-version", "read-status", "play"] == [s.id for s in scenario.steps]
    assert (
        {"project": "ORBIT", "shot": "sh0040", "version": "v003"},
        {"project": "ORBIT", "shot": "sh0050", "version": "v001"},
    ) == scenario.examples

    action_only = scenario.step("filter-shots")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert {Fact.of("logged_in"), Fact.of("selected", project="<project>")} == action_only.requires
    assert 'the user types "<shot>" in the shot list filter' == action_only.action
    assert "Narrow the list down to one shot." == action_only.action_tip
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert action_only.explanation_target is None and action_only.look is None
    assert action_only.look_target == Target("shot_list", "filter")
    assert {"project", "shot"} == action_only.slots

    pick = scenario.step("pick-version")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert {Fact.of("selected", version="<version>")} == pick.results_in
    assert "the user looks at the version preview" == pick.look
    assert "The preview opens next to the list." == pick.explanation_tip
    assert pick.action_target == Target("version_list", "row[<version>]")
    assert (
        WidgetChange(WidgetChangeKind.SHOW, "version_preview", next_to="version_list"),
        WidgetChange(WidgetChangeKind.SHOW, "shot_detail"),
        WidgetChange(WidgetChangeKind.HIDE, "chat"),
    ) == pick.changes

    look_only = scenario.step("read-status")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert look_only.action is None and look_only.action_target is None
    assert {Fact.of("selected", version="*")} == look_only.requires
    assert look_only.explanation_target == Target("version_preview", "status_badge")

    play = scenario.step("play")
    assert {Fact.of("finished", job="playback")} == play.results_in


def test_visible_set_replay() -> None:
    """Reconstruct widget visibility by replaying layout changes."""
    scenario = load_scenario(GOOD / "review_version.feature")
    screens = scenario.screens()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert len(screens) == len(scenario.steps) + 1
    assert {"shot_list", "project_picker", "chat"} == screens[0].visible
    assert {"project_picker"} == screens[1].collapsed
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert {"shot_list", "project_picker", "version_preview", "shot_detail"} == screens[2].visible
    assert screens[3] == screens[2]
    assert screens[4].collapsed == frozenset()


def test_wildcard_requirement_met_by_bound_result() -> None:
    """Accept a concrete result that satisfies a wildcard requirement."""
    scenario = load_scenario(GOOD / "review_version.feature")
    after_pick = ObservedState(facts=frozenset({Fact.of("selected", version="v003")}))
    assert not after_pick.missing(scenario.step("read-status").requires)


def test_load_library_and_plain_scenario() -> None:
    """Discover both plain scenarios and outlines in a scenario library."""
    library = load_library(GOOD)
    assert ["plain", "review_version"] == sorted(library)
    plain = library["plain"]
    assert plain.examples == () and plain.start == frozenset()
    assert (WidgetChange(WidgetChangeKind.SHOW, "chat"),) == plain.step("open-chat").changes


def test_load_errors_raise_with_all_diagnostics() -> None:
    """Report all loading problems together so authors can fix them in one pass."""
    with pytest.raises(ScenarioError) as info:
        load_scenario(BROKEN / "targets.feature")

    assert 6 == len(info.value.diagnostics)

    with pytest.raises(ScenarioError):
        load_library(BROKEN)


def test_slot_in_plain_scenario_is_an_error(tmp_path: Path) -> None:
    """Require an outline when a scenario uses data placeholders."""
    (tmp_path / "x.feature").write_text(
        'Feature: f\n  Scenario: s\n    # step: a\n    Given shot "<shot>" is selected\n'
    )
    (tmp_path / "x.layout.yaml").write_text("steps:\n  a: {}\n")
    messages = [str(d) for d in check_scenario(tmp_path / "x.feature").diagnostics]
    assert len(messages) == 1 and "slot <shot> is not in Examples" in messages[0]
    assert messages[0].startswith(f"{tmp_path / 'x.feature'}:3:")


def test_lint_broken_fixtures_report_each_error() -> None:
    """Report every expected authoring error in the broken fixtures."""
    report = lint(BROKEN, Catalog.load(CATALOG))
    found = [(d.path.name, d.line, d.message) for d in report.diagnostics]

    for name, line, text in EXPECTED_BROKEN:
        assert any(n == name and ln == line and text in m for n, ln, m in found), (
            f"missing {name}:{line}: {text}\nfound:\n" + "\n".join(map(str, report.diagnostics))
        )

    assert len(found) == len(EXPECTED_BROKEN) + 1  # + 'two' has a looks-at line but no explanation
    assert not report.ok and report.scenario_count == 8


def test_lint_good_fixtures_clean() -> None:
    """Keep valid scenarios free of lint diagnostics."""
    report = lint(GOOD, Catalog.load(CATALOG))
    assert report.ok, "\n".join(map(str, report.diagnostics))
    assert 2 == report.scenario_count


def test_catalog_formats(tmp_path: Path) -> None:
    """Accept the supported widget catalog representations."""
    listed = Catalog.load(FIXTURES / "catalog.json")
    assert {"project_picker": frozenset(), "shot_list": frozenset()} == listed.widgets
    assert {"row", "filter"} == Catalog.load(CATALOG).widgets["shot_list"]
    bad = tmp_path / "bad.yaml"
    bad.write_text("widgets:\n  a: [1, 2]\n")

    with pytest.raises(ValueError, match=r"bad\.yaml"):
        Catalog.load(bad)


def test_cli_lint(capsys: pytest.CaptureFixture[str]) -> None:
    """Surface scenario lint results through the command line."""
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert 0 == main(["lint", str(GOOD), "--catalog", str(CATALOG)])
    assert "2 scenario(s), 0 error(s)" in capsys.readouterr().err
    assert 1 == main(["lint", str(BROKEN), "--catalog", str(CATALOG)])
    out = capsys.readouterr().out
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert f"{BROKEN / 'facts.feature'}:5: unknown fact phrasing" in out
    assert 2 == main(["lint", str(GOOD), "--catalog", str(FIXTURES / "nope.yaml")])
    assert 1 == main(["lint", str(FIXTURES / "nope")])


# API-002: pytest passes the fixture.
def test_cli_lint_custom_vocabulary(  # colint: ignore[API-002]
    capsys: pytest.CaptureFixture[str]
) -> None:
    """Honor host vocabulary when linting from the command line."""
    assert 1 == main(["lint", str(GOOD), "--vocabulary", "clew.vocabulary:Vocabulary"])
    assert "unknown fact phrasing: 'the user is logged in'" in capsys.readouterr().out
    assert 0 == main(["lint", str(GOOD), "--vocabulary", "clew.vocabulary:default_vocabulary"])


# --------------------------------------------------------------------------- host


def _lint_host_scenarios() -> LintReport:
    """Lint the host's scenarios, against its widget catalog when it has one."""
    app_catalog = HOST_ROOT / "src" / package_name() / "widgets/catalog.json"
    # Current host sidecars point directly at the QML widget definitions.
    catalog = Catalog.load(app_catalog) if app_catalog.is_file() else None
    report = lint(HOST_SCENARIOS, catalog)

    return report


@pytest.mark.skipif(not HOST_SCENARIOS.is_dir(), reason="host/scenarios not checked out")
def test_host_scenarios_load_and_lint_clean() -> None:
    """Validate the sibling host's authored scenarios against the shared loader."""
    report = _lint_host_scenarios()
    assert report.ok, "\n".join(map(str, report.diagnostics))

    library = load_library(HOST_SCENARIOS)
    open_shot = library["open_shot"]
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert [
        "pick-project",
        "pick-shot",
        "pick-version",
        "check-status",
    ] == [s.id for s in open_shot.steps]
    assert {Fact.of("selected", version="*")} == open_shot.step("check-status").requires
    assert {
        "project_picker",
        "shot_list",
        "shot_detail",
        "version_list",
        "version_preview",
    } == open_shot.screens()[-1].visible


@pytest.mark.parametrize("old,new", [("blue", "action"), ("orange", "explanation")])
def test_renamed_target_key_names_its_replacement(old: str, new: str) -> None:
    """Name the replacement key when an author uses an obsolete target name."""
    layout = f'__version__: "1.0.0"\nsteps:\n  go: {{{old}: toolbar}}\n'
    feature = (
        "# __version__: 1.0.0\nFeature: F\n\n  Scenario: S\n"
        "    # step: go\n    When the user clicks go\n"
    )

    with pytest.raises(ScenarioError, match=f"unknown key '{old}'.*renamed to '{new}'"):
        parse_scenario(feature, layout, name="renamed")
