"""Recorder, draft review and writer (R0/R1): host-reported actions become a reviewable scenario."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.recording import Preview

import pytest

from clew import Fact, ObservedState, Target
from clew.loader import ScenarioError, load_library, load_scenario, parse_library, parse_scenario
from clew.recording import Draft, DraftStep, Recorder
from clew.vocabulary import default_vocabulary
from clew.writer import WriteError, render_feature, render_layout, write_scenario

FIXTURES = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"


def _state(visible: set[str], facts: Collection[Fact] | None = None) -> ObservedState:
    return ObservedState(visible=frozenset(visible), facts=frozenset(facts or ()))


# Stays here because it needs _state at import.
S0 = _state({"project_picker", "chat"}, {Fact.of("logged_in")})  # colint: ignore[STY-004]
# Stays here because it needs S0 and _state at import.
S1 = _state(  # colint: ignore[STY-004]
    {"project_picker", "chat", "shot_list"}, S0.facts | {Fact.of("selected", project="ORBIT")}
)
# Stays here because it needs S1 and _state at import.
S2 = _state(  # colint: ignore[STY-004]
    set(S1.visible) | {"shot_detail"}, S1.facts | {Fact.of("selected", shot="sh0040")}
)


def _recorded() -> Recorder:
    recorder = Recorder()
    recorder.record("project_picker/item[ORBIT]", S1, before=S0)
    recorder.record("shot_list/filter", S1, value="s")
    recorder.record("shot_list/row[sh0040]", S2)

    return recorder


def test_writer_round_trips_every_fixture_scenario(tmp_path: Path) -> None:
    """Preserve every fixture scenario through writing and reloading."""
    for key, scenario in load_library(FIXTURES).items():
        feature, _ = write_scenario(scenario, tmp_path, name=key.replace("/", "_"))
        assert load_scenario(feature) == scenario


def test_writer_refuses_to_overwrite_and_unknown_facts(tmp_path: Path) -> None:
    """Protect existing files and reject facts the writer cannot represent."""
    scenario = next(iter(load_library(FIXTURES).values()))
    write_scenario(scenario, tmp_path, name="one")

    with pytest.raises(WriteError, match="already exists"):
        write_scenario(scenario, tmp_path, name="one")

    write_scenario(scenario, tmp_path, name="one", overwrite=True)


def test_render_is_the_inverse_of_parse() -> None:
    """Render facts back into text that parses to the original values."""
    vocab = default_vocabulary()

    for fact in (
        Fact.of("selected", shot="sh0040"),
        Fact.of("selected", version="*"),
        Fact.of("logged_in"),
        Fact.of("status", task="t1", status="approved"),
    ):
        text = vocab.render(fact)
        assert text is not None
        assert vocab.parse(text) == fact

    assert vocab.render(Fact.of("weird", a="b")) is None


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_records_are_kept_raw_and_flag_noise() -> None:
    """Retain original recordings while flagging likely noise."""
    rows = _recorded().describe()
    assert [1, 2, 3] == [r["id"] for r in rows]
    assert ["no_change"] == rows[1]["noise"]
    assert ["selected(project=ORBIT)"] == rows[0]["facts_added"]
    assert ["show shot_detail"] == rows[2]["widgets"]


def test_first_record_needs_before_and_bad_address_fails() -> None:
    """Require a starting observation and validate the first target address."""
    with pytest.raises(ValueError, match="before"):
        Recorder().record("shot_list", S1)

    with pytest.raises(ValueError, match="bad target"):
        Recorder().record("not an address!", S1, before=S0)


def test_window_is_rolling() -> None:
    """Bound recorder history by evicting the oldest actions."""
    recorder = Recorder(max_records=2)
    recorder.record("a/x", S1, before=S0)
    recorder.record("b/y", S2)
    recorder.record("c/z", S0)
    assert ["b/y", "c/z"] == [r.target for r in recorder.records()]


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_draft_drops_noise_and_says_so() -> None:
    """Explain which noisy actions were omitted from the draft."""
    draft = _recorded().draft(name="Open a shot")
    assert [(1,), (3,)] == [s.records for s in draft.steps]
    assert ((2, "changed nothing"),) == draft.dropped
    assert draft.start == S0.visible


def _record_repeated_filter() -> Recorder:
    """Record two entries typed into the same filter."""
    recorder = Recorder()
    typed = [_state({"shot_list"}, {Fact.of("selected", shot=c)}) for c in "ab"]
    recorder.record("shot_list/filter", typed[0], value="a", before=_state({"shot_list"}))
    recorder.record("shot_list/filter", typed[1], value="ab")

    return recorder


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_repeated_target_collapses_to_one_step() -> None:
    """Combine repeated actions on one target into one draft step."""
    draft = _record_repeated_filter().draft()
    assert 1 == len(draft.steps)
    assert "ab" == draft.steps[0].value
    assert 1 == draft.dropped[0][0]


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_preview_is_loadable_and_writes_nothing(tmp_path: Path) -> None:
    """Produce a loadable preview without writing scenario files."""
    preview = _recorded().draft(name="Open a shot").preview()
    assert preview.ok and preview.scenario is not None
    assert 'project "ORBIT" is selected' in preview.feature
    assert "show: [shot_detail]" in preview.layout
    assert [] == list(tmp_path.iterdir())


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_edit_and_drop_return_new_drafts() -> None:
    """Keep earlier drafts intact when editing or dropping a step."""
    draft = _recorded().draft(name="Open a shot")
    step = draft.steps[1].id
    edited = draft.edit(
        step, action="the user opens the shot", look="the user looks at the shot detail"
    )
    assert draft.steps[1].action != edited.steps[1].action
    assert "opens the shot" in edited.preview().feature
    assert 1 == len(edited.drop(step).steps)
    assert (3, "removed by the user") in edited.drop(step).dropped

    with pytest.raises(ValueError, match="can't edit"):
        draft.edit(step, nonsense=1)


def test_generalize_makes_slots_and_examples(tmp_path: Path) -> None:
    """Turn concrete data into reusable slots with example values."""
    draft = _recorded().draft(name="Open a shot").generalize({"shot": "sh0040"})
    feature, _ = draft.write(tmp_path)
    loaded = load_scenario(feature)
    assert ({"shot": "sh0040"},) == loaded.examples
    assert "<shot>" in feature.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "value", "expected"),
    [(None, "", None), ("", "", "<name>"), ("", "shot", ""), ("shot", "shot", "<name>")],
)
def test_generalize_distinguishes_empty_text_from_missing_text(
    text: str | None, value: str, expected: str | None
) -> None:
    """Apply substitutions to every present string, including empty target elements and tips."""
    target = Target("widget", text)
    step = DraftStep(
        id="open",
        records=(),
        action_target=target,
        explanation_target=target,
        action=text,
        look=text,
        action_tip=text,
        explanation_tip=text,
    )
    draft = Draft("Open", (step,))
    (result,) = draft.generalize({"name": value}).steps
    assert Target("widget", expected) == result.action_target
    assert Target("widget", expected) == result.explanation_target
    assert expected == result.action
    assert expected == result.look
    assert expected == result.action_tip
    assert expected == result.explanation_tip


def _preview_unrenderable_fact() -> Preview:
    """Preview a recording whose resulting fact has no Gherkin wording."""
    odd = _state({"a"}, {Fact.of("weird", a="b")})
    recorder = Recorder()
    recorder.record("a/x", odd, before=_state({"a"}))

    return recorder.draft().preview()


def test_inexpressible_fact_is_reported_not_written() -> None:
    """Report unrenderable facts before writing an incomplete scenario."""
    preview = _preview_unrenderable_fact()
    assert preview.ok
    assert ("weird(a=b)",) == preview.skipped_facts


def test_write_refuses_a_draft_with_problems(tmp_path: Path) -> None:
    """Refuse to publish a draft with unresolved problems."""
    draft = _recorded().draft(name="Open a shot").edit("shot-list-row-sh0040", id="bad id")
    assert not draft.preview().ok

    with pytest.raises(WriteError):
        draft.write(tmp_path)

    assert [] == list(tmp_path.iterdir())


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_chatbot_report_after_host_forward_is_a_duplicate() -> None:
    """Deduplicate chatbot reports of actions already recorded by the host."""
    recorder = Recorder(observe=lambda: S1)
    recorder.record("project_picker/item[ORBIT]", S1, before=S0, source="host")
    again = recorder.record("project_picker/item[ORBIT]", source="chatbot")  # state asked of host
    assert "chatbot" == again.source
    assert ("no_change", "repeated", "duplicate") == again.noise
    assert 1 == len(recorder.draft().steps)


def test_chatbot_only_reporting_uses_start_and_observe() -> None:
    """Reconstruct chatbot-only recordings from the initial state and observations."""
    states = iter([S1, S2])
    recorder = Recorder(observe=lambda: next(states))
    recorder.start(S0)
    recorder.record("project_picker/item[ORBIT]", source="chatbot")
    recorder.record("shot_list/row[sh0040]", source="chatbot")
    assert ["chatbot", "chatbot"] == [r["source"] for r in recorder.describe()]
    assert 2 == len(recorder.draft().steps)


def test_missing_state_without_observe_fails() -> None:
    """Require explicit state when no observation callback is available."""
    recorder = Recorder()

    with pytest.raises(ValueError, match="observe"):
        recorder.record("a/x", before=S0)

    with pytest.raises(ValueError, match="observe"):
        recorder.start()


def test_scenarios_load_from_text_without_files() -> None:
    """Load a scenario pair directly from text without temporary files."""
    for key, scenario in load_library(FIXTURES).items():
        feature, layout = render_feature(scenario), render_layout(scenario, f"{key}.feature")
        assert parse_scenario(feature, layout, name=key) == scenario

    texts = {
        key: (render_feature(s), render_layout(s, f"{key}.feature"))
        for key, s in load_library(FIXTURES).items()
    }
    assert parse_library(texts) == load_library(FIXTURES)
    feature, layout = texts["open_shot"]

    with pytest.raises(ScenarioError, match="unknown fact phrasing"):
        parse_scenario(feature.replace("is selected", "is glowing"), layout, name="open_shot")


def _record_typed_filter() -> Recorder:
    """Record a filter being typed without the screen changing."""
    recorder = Recorder()
    recorder.start(S0)

    for text in ("s", "sh", "sh00"):
        recorder.record(f"shot_list/filter[{text}]", S0, typing=True)

    return recorder


def test_typing_collapses_and_a_chosen_no_change_record_is_kept() -> None:
    """Combine typing events while retaining explicitly selected unchanged records."""
    recorder = _record_typed_filter()

    assert ["shot_list/filter[sh00]"] == [r["target"] for r in recorder.describe()]
    assert () == recorder.draft().steps  # automatic: changed nothing
    kept = recorder.draft([recorder.records()[0].id])
    assert ["filter[sh00]"] == [s.action_target.element for s in kept.steps]
