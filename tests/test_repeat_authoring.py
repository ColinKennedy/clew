"""Run the repeat policy through the CLI, loader, vocabulary and scenario writer."""

from pathlib import Path

import pytest

from clew.cli import main
from clew.loader import check_scenario_text, parse_scenario
from clew.vocabulary import Vocabulary, default_vocabulary
from clew.writer import render_feature, render_layout

FEATURE = """# __version__: 1.1.0
Feature: Render
  Scenario Outline: Render
    # step: submit
    # repeatable: false
    # repeat-message: Another render for <shot> could duplicate the job.
    # repeat-confirm: Submit again
    # repeat-confirm-tip: Start another job for <shot>.
    Given shot "<shot>" is selected
    When the user clicks Submit
    # step: inspect
    Then the user looks at the monitor

    Examples:
      | shot |
      | demo |
"""
LAYOUT = """__version__: "1.1.0"
start: [panel]
steps:
  submit: {action: panel/submit}
  inspect: {explanation: panel/jobs}
"""
GENERIC = "\n".join(line for line in FEATURE.splitlines() if "# repeat-" not in line)
PLAIN = GENERIC.replace("    # repeatable: false\n", "")

OUTPUT = FEATURE.replace(
    "# step: inspect", 'Then render job "<job>" is created\n    # step: inspect'
).replace("the monitor", 'job "<job>"')
JOB_LAYOUT = LAYOUT.replace("panel/jobs", "'panel/jobs[<job>]'")


@pytest.mark.parametrize("path", ["render.feature", "render.layout.yaml", "."])
def test_strict_lint_is_per_invocation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], path: str,
) -> None:
    """Ensure strict repeat checks apply only to the invocation that requests them."""
    feature = tmp_path / "render.feature"
    feature.write_text(GENERIC, encoding="utf-8")
    (tmp_path / "render.layout.yaml").write_text(LAYOUT, encoding="utf-8")
    args = ["lint", str(tmp_path / path)]
    assert 0 == main(args)
    assert 1 == main([*args, "--strict"])
    diagnostic = capsys.readouterr().out
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "render.feature:5: step 'submit'" in diagnostic
    assert "# repeat-message:" in diagnostic
    assert "# repeat-confirm: and # repeat-confirm-tip: with --strict" in diagnostic
    assert 0 == main(args)
    pair = FEATURE.replace("    # repeat-confirm-tip: Start another job for <shot>.\n", "")
    feature.write_text(pair, encoding="utf-8")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 0 == main(args)
    assert 1 == main([*args, "--strict"])
    assert "requires # repeat-confirm-tip: with --strict" in capsys.readouterr().out

    for valid in (PLAIN, GENERIC.replace("false", "true"), FEATURE):
        feature.write_text(valid, encoding="utf-8")
        assert 0 == main([*args, "--strict"])


def test_legacy_and_protected_versions(tmp_path: Path) -> None:
    """Distinguish legacy scenarios from versions supporting protected actions."""
    for version in ("", "1.0.0"):
        def convert(text: str, version: str = version) -> str:
            return text.replace("1.1.0", version) if version else text.split("\n", 1)[1]

        (tmp_path / "render.feature").write_text(convert(PLAIN), encoding="utf-8")
        (tmp_path / "render.layout.yaml").write_text(convert(LAYOUT), encoding="utf-8")
        args = ["lint", str(tmp_path), "--strict", "--allow-legacy"]
        assert 0 == main(args)
        (tmp_path / "render.feature").write_text(convert(FEATURE), encoding="utf-8")
        assert 1 == main(args)


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("false", value, "true or false")
        for value in ("False", "TRUE", "'false'", "0", "no", "", "true false")
    ] + [
        ("repeatable", "repetable", "bad directive"),
        ("repeatable:", "repeatable =", "bad directive"),
        ("repeat-message", "repeat-mesage", "bad directive"),
        ("false", "false\n    # repeatable: false", "duplicate"),
        ("false", "true", "requires # repeatable: false"),
        ("# repeatable: false", "", "requires # repeatable: false"),
        ("# repeat-confirm: Submit again", "", "requires # repeat-confirm"),
        ("Start another job for <shot>.", "", "repeat-confirm-tip requires nonblank"),
        ("Start another job for <shot>.", "Start <bad>", "unknown input <bad>"),
        ("Start another job for <shot>.", "Start <shot", "placeholders"),
        ("Start another", "Start\n    # repeat-confirm-tip: Another", "duplicate"),
        ("repeat-confirm-tip", "repeat-confirm-tipp", "bad directive"),
        ("Submit again", "", "requires nonblank"),
        ("Submit again", "Submit <shot>", "literal"),
        ("for <shot>", "for <shot", "placeholders"),
        ("for <shot>", "for <shott>", "unknown input <shott>"),
        ("Feature: Render", "# repeatable: false\nFeature: Render", "follow a step"),
        ("Examples:", "Examples:\n      # repeatable: false", "before Examples"),
        ("When the user", "# repeat-message: hi\n    When the user", "directly under"),
        ("# step: inspect", "# step: inspect\n    # repeatable: false", "requires a When"),
    ],
)
def test_invalid_even_without_strict(old: str, new: str, problem: str) -> None:
    """Reject malformed repeat metadata even when strict checks are off."""
    result = check_scenario_text(FEATURE.replace(old, new), LAYOUT)
    assert result.scenario is None
    assert any(problem in d.message and d.line for d in result.diagnostics), result.diagnostics


def test_roundtrip_keeps_policy_out_of_action_and_request_phrases() -> None:
    """Keep repeat instructions out of searchable phrases when rewriting a scenario."""
    scenario = parse_scenario(FEATURE, LAYOUT)
    submit = scenario.steps[0]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert not submit.repeatable and submit.repeat_confirm == "Submit again"
    assert "Another render for <shot> could duplicate the job." == submit.repeat_message
    assert "Start another job for <shot>." == submit.repeat_confirm_tip
    assert not submit.phrases and not submit.action_tip
    assert "the user clicks Submit" == submit.action
    layout = render_layout(scenario, "scenario.feature")
    assert "repeat" not in layout
    assert parse_scenario(render_feature(scenario), layout) == scenario


def _job_vocabulary() -> Vocabulary:
    vocabulary = default_vocabulary()
    vocabulary.define('render job "{id}" is created', "created(job={id})", outputs=("job",))

    return vocabulary


def test_generated_output_roundtrip() -> None:
    """Preserve generated output declarations through a load and save cycle."""
    vocab = _job_vocabulary()
    scenario = parse_scenario(OUTPUT, JOB_LAYOUT, vocabulary=vocab)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert {"job"} == scenario.steps[0].output_slots
    assert not scenario.steps[1].output_slots
    assert {"job"} == scenario.steps[1].slots
    assert ({"shot": "demo"},) == scenario.examples
    assert parse_scenario(
        render_feature(scenario, vocab), render_layout(scenario, "scenario.feature"),
        vocabulary=vocab.copy(),
    ) == scenario


@pytest.mark.parametrize(
    ("feature", "layout", "problem"),
    [
        (OUTPUT.replace("Submit", "Submit <job>"), JOB_LAYOUT, "before step"),
        (OUTPUT, JOB_LAYOUT.replace("panel/submit", "'panel/submit[<job>]'"), "before step"),
        (OUTPUT.replace("<job>", "<shot>"), JOB_LAYOUT, "cannot be an Examples input"),
        (OUTPUT.replace("Then the user", 'Then render job "<job>" is created\n    And the user'),
         JOB_LAYOUT, "already produced"),
        (OUTPUT.replace("for <shot>", "for <job>"), JOB_LAYOUT, "unknown input"),
        (OUTPUT.replace("1.1.0", "1.0.0"), JOB_LAYOUT, "__version__"),
        (OUTPUT, JOB_LAYOUT.replace("<job>", "<unknown>"), "slot <unknown>"),
    ],
)
def test_invalid_generated_slots(feature: str, layout: str, problem: str) -> None:
    """Reject invalid slots before a generated result can be bound."""
    result = check_scenario_text(feature, layout, vocabulary=_job_vocabulary())
    assert result.scenario is None
    assert any(problem in d.message for d in result.diagnostics), result.diagnostics


def test_output_contract_requires_known_unique_argument_names() -> None:
    """Require each output argument to be known and listed once."""
    vocabulary = default_vocabulary()

    for outputs in (("unknown",), ("job", "job"), ("",)):
        with pytest.raises(ValueError, match="output"):
            vocabulary.define('created "{job}"', "created(job={job})", outputs=outputs)
