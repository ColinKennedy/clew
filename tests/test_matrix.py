import json

from clew.config import RankingConfig
from clew.evaluation import AgentRun, Case, Guidance
from clew.index import SearchIndex
from clew.matrix import conditions, run_matrix
from clew.model import Scenario, Step
from clew.planning import Planner


def test_matrix_crosses_selected_axes_and_holds_others_fixed():
    base = RankingConfig()
    weights = {"base": {}, "keyword": {"keyword": 0.9}}
    prompts = {"base": "", "concise": "Be concise"}
    thresholds = {"base": {}, "strict": {"min_coverage": 0.75}}
    models = [("fake", "a"), ("fake", "b")]
    assert len(conditions({"prompts": prompts}, base, models[:1])) == 2
    cells = conditions(
        dict(prompts=prompts, weights=weights, thresholds=thresholds), base, models,
        [Guidance.INTENT, Guidance.BOTH],
    )
    assert len(cells) == 32
    [variant] = [
        cell for cell in cells
        if cell.label == dict(
            agent="fake", model="b", prompt="concise", weights="keyword", thresholds="strict",
        ) and cell.guidance is Guidance.BOTH
    ]
    assert variant.prompt == "Be concise"
    assert variant.config.weights.keyword == 0.9
    assert variant.config.weights.ui == base.weights.ui
    assert variant.config.min_coverage == 0.75


def test_matrix_preview_and_reports_use_same_cases(tmp_path):
    library = {"sample": Scenario("Example", (Step("show", action="Show the example"),))}
    planner = Planner(library, SearchIndex.build(library))
    cells = conditions({"prompts": {"base": "", "variant": "</script>"}}, planner.config,
                       [("fake", "a")])
    cases = [Case("one", "Do something", ("do",), ("GAP",)),
             Case("two", "Do another thing", ("do",), ("GAP",), holdout=True)]
    attempts = []

    def adapter(cell):
        def act(case, hints):
            assert not hints
            attempts.append((cell.label["prompt"], case.name))
            if cell.prompt and case.holdout:
                raise RuntimeError("session failed")
            return AgentRun(case.expected)
        return act

    assert run_matrix(cases, planner, cells, adapter, tmp_path, preview=True) == []
    assert not attempts
    plan = json.loads((tmp_path / "matrix-preview.json").read_text(encoding="utf-8"))
    assert plan["attempts"] == 4
    rows = run_matrix(cases, planner, cells, adapter, tmp_path)
    assert len(rows) == len(attempts) == 4
    assert all("duration_seconds" in row for row in rows)
    assert all(row["grade"]["passed"] for row in rows[:3])
    assert rows[-1]["error"] == "session failed"
    assert json.loads((tmp_path / "matrix.json").read_text(encoding="utf-8")) == rows
    html = (tmp_path / "matrix.html").read_text(encoding="utf-8")
    data = html.split('id="data">')[1].split("</script>")[0]
    assert json.loads(data)["plan"]["conditions"][1]["prompt"] == "</script>"
