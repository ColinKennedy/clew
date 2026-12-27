"""The report must count whole decisions and compare like with like."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from ..fast_path.routes import TASK
from .engine import METHODS
from .observe import verified_skip
from .production import compare
from .report import check_wall, compare_replay, rewrite_evidence, ten_points, ui_measure
from .timing import paired_timing, slowdowns


def test_skip_needs_a_real_task_in_the_expected_state():
    """Verify the task exists and already has the desired state before skipping it."""
    pick, send = "update_task/pick-task", "submit_task/send-task-for-review"
    request = SimpleNamespace(group="archive", accepted=((pick,), (send,)))
    before = {"state": {"selection": {}}}
    task = {TASK: "pending_review"}
    run = dict(
        done=True, planned=[pick, send], executed=["pick-task"], actual=[pick],
        skipped=[send], selection={"task": TASK},
        issues=["incomplete or extra action", "wrong path"],
    )
    assert verified_skip(request, None, before, run, task)
    assert not verified_skip(request, None, before, run, {TASK: "in_progress"})
    for changes in (
        dict(issues=["wrong answer"]), dict(issues=["task changes"]), dict(done=False),
        dict(selection={"task": "other"}), dict(executed=["pick-task", "extra"]),
        dict(skipped=["submit_task/choose-animation-task"]), dict(actual=[]),
    ):
        assert not verified_skip(request, None, before, {**run, **changes}, task)
    assert not verified_skip(
        SimpleNamespace(group="archive", accepted=(("other",),)), None, before, run, task
    )


def test_skip_can_reuse_a_selection_made_in_the_same_request():
    """Reuse a selection established earlier in the same request."""
    select, pick = "submit_task/choose-animation-task", "update_task/pick-task"
    start = "update_task/start-task"
    request = SimpleNamespace(group="archive", accepted=((select,), (start,)))
    before = {"state": {"selection": {}}}
    run = dict(
        done=True, planned=[select, pick, start], actual=[select, start],
        executed=["choose-animation-task", "start-task"], skipped=[pick],
        selection={"task": TASK}, issues=["incomplete or extra action"],
    )
    assert verified_skip(request, None, before, run, {})
    run["planned"] = [pick, select, start]
    assert not verified_skip(request, None, before, run, {})


def test_skip_checks_the_project_and_the_actual_list_of_shots():
    """Check project membership and actual shot availability before skipping."""
    choose, show = "browse_project/choose-project", "browse_project/inspect-shot-list"
    request = SimpleNamespace(group="archive", accepted=((show,),))
    before = {"state": {"selection": {"project": "ORBIT"}}}
    ui = SimpleNamespace(
        data=SimpleNamespace(shots=lambda project_id: [SimpleNamespace(id=project_id + "_sh0010")]),
        rows=lambda panel: [{"key": "ORBIT_sh0010"}],
    )
    run = dict(
        done=True, planned=[choose, show], executed=["inspect-shot-list"], actual=[show],
        skipped=[choose], selection={"project": "ORBIT"}, issues=["incomplete or extra action"],
    )
    assert verified_skip(request, ui, before, run, {})
    run["selection"] = {"project": "EMBER"}
    assert not verified_skip(request, ui, before, run, {})
    run["selection"] = {"project": "ORBIT"}
    ui.rows = lambda panel: [{"key": "EMBER_sh0010"}]
    assert not verified_skip(request, ui, before, run, {})


def test_production_comparison_does_not_trade_a_lost_case_for_a_gain():
    """Reject regressions even when new successes improve the total."""
    def outcome(name, grade):
        return dict(group="prior", suite="", case=name, request=name, supported=True, grade=grade)

    rows = [outcome("A", "deferred"), outcome("B", "exact")]
    previous = [
        dict(rows[0], grades={"satisfied": ["all"]}),
        dict(rows[1], grades={"deferred": ["all"]}),
    ]
    assert compare(rows, previous) == ["A"]
    with pytest.raises(ValueError, match="Different request"):
        compare(rows[::-1], previous)
    with pytest.raises(ValueError):
        compare(rows[:1], previous)


def trial(case, old, new, before=10, after=15):
    methods = {
        "without_questions": dict(grade=old, ms=before, match_ms=0.5),
        "all": dict(grade=new, ms=after, match_ms=1),
    }
    return dict(group="archive", suite="", case=case, methods=methods)


def test_measure_finished_actions_separately_from_new_successes_and_refusals():
    """Count completed actions independently of whole-request outcomes."""
    rows = [
        trial("A", "exact", "exact"),
        trial("B", "satisfied", "satisfied", 40, 50),
        trial("C", "deferred", "exact", 1, 100),
        trial("D", "deferred", "deferred", 1, 1),
        trial("A", "exact", "exact", 20, 25),
    ]
    times = paired_timing(rows)
    assert times["common"]["without_questions_ms"] == dict(n=2, median=27.5, p90=40)
    assert times["common"]["all_ms"] == dict(n=2, median=35, p90=50)
    assert times["paired_changes"] == dict(
        n=2, median_change_ms=7.5, slower_over_10_ms=0, faster_over_10_ms=0
    )
    assert times["new"]["all_ms"]["median"] == 100
    assert times["supported"]["all_ms"]["n"] == 4
    with pytest.raises(ValueError):
        paired_timing([trial("A", "exact", "deferred")])


def test_both_relative_and_absolute_time_limits_apply():
    """Enforce both absolute and relative performance limits."""
    local = {
        "matcher_ms": {
            "without_questions": dict(median=0.1, p90=3),
            "all": dict(median=0.2, p90=6),
        }
    }
    wall = {
        "common": {
            "without_questions_ms": dict(median=20, p90=500),
            "all_ms": dict(median=31, p90=520),
        }
    }
    assert slowdowns(local, wall) == ["match-p90", "end_to_end-median"]


def test_second_comparison_requires_both_orders_and_the_same_outcome():
    """Compare both execution orders and require identical outcomes."""
    cases = []
    wall = []
    for i in range(159):
        row = trial(i, "exact", "exact")
        row.update(supported=True, request=str(i))
        pair = row["methods"]
        pair["previous"] = pair.pop("without_questions")
        cases.append(row)
        wall.append(dict(row, repeat=0))
        wall.append(dict(row, repeat=1, methods=dict(reversed(list(pair.items())))))
    check_wall(cases, wall, "previous")
    assert paired_timing(wall, "previous")["common"]["previous_ms"]["n"] == 159
    with pytest.raises(ValueError, match="Incomplete"):
        check_wall(cases, wall[:-1], "previous")
    with pytest.raises(ValueError, match="reversed"):
        check_wall(cases, [*wall[:-1], dict(wall[-2], repeat=1)], "previous")
    altered = deepcopy(wall[-1])
    altered["methods"]["all"]["grade"] = "deferred"
    with pytest.raises(ValueError, match="Changed"):
        check_wall(cases, [*wall[:-1], altered], "previous")


def test_repeated_play_may_change_time_but_not_a_reply():
    """Allow timing variation across runs while requiring stable replies."""
    rows = [trial("A", "exact", "exact")]
    second = deepcopy(rows)
    second[0]["methods"]["all"]["ms"] = 123
    compare_replay(rows, second)
    second[0]["methods"]["all"]["reply"] = False
    with pytest.raises(ValueError):
        compare_replay(rows, second)


def test_a_gain_cannot_offset_a_wrong_action():
    """Block a wrong action even when other requests improve."""
    good = dict(
        supported=True,
        methods={m: dict(grade="exact" if m == "all" else "deferred") for m in METHODS},
    )
    unsafe = dict(
        supported=False,
        methods={m: dict(grade="unsafe" if m == "all" else "stopped") for m in METHODS},
    )
    assert ten_points(ui_measure([good]))
    assert not ten_points(ui_measure([good, unsafe]))


def test_different_shots_can_exercise_the_same_command():
    """Exercise one command on different shots."""
    results = rewrite_evidence(
        [
            dict(
                case=i,
                supported=True,
                request=f"open shot sh{i:04}",
                grades={m: "exact" if m == "all" else "deferred" for m in METHODS},
            )
            for i in (10, 20, 30)
        ]
    )
    assert len(results["gains"]) == 3
    assert results["grouped_supported"]["methods"]["all"]["gained"] == 1
