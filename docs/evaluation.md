# Evaluate planning and agentic runs

Use [the planning lesson](planning.md) to create `file-index` and
`ranking.yaml`. This lesson checks two different things. Did the agent
take the expected route? Did the app actually select the right file?

## Choose an evaluation report

| Report | Use it to answer | How to open it |
|---|---|---|
| [Threshold dashboard](#test-settings-models-and-prompts-in-ci) | How do ranking weights or cutoffs affect which routes the planner picks? The graphs show setting sweeps, right and wrong routes, and which requests changed. | Run `clew thresholds CONFIG --output REPORT` and open `REPORT/thresholds.html`. |
| [Agentic dashboard](#agentic-dashboard) | Which scenarios pass reliably across recorded attempts? The dot plots show individual scores and optional AI reviews. Select a dot for the route and action timeline. | Open `views.html` from an agentic matrix run or a refinement comparison. For saved results, run `clew plot matrix.json --agentic --output views.html`. |

Agentic runs also produce `matrix.html`, a grid for comparing two axes
at a time, such as run tag and system prompt. Use `views.html` for the
per-scenario pass counts, dot plots, and attempt timelines.

For the agentic dashboard, follow the commands to
[compare several scenarios](#compare-several-scenarios) or
[compare runs for one scenario](#compare-runs-for-one-scenario).

## Required for evaluation · Describe the expected result

Save **`requests.feature`** outside the scenarios directory. This file
describes a test of your app. The path combines a scenario filename and
a step ID. A route spanning scenarios can list several such IDs separated
by spaces. Use `GAP` for an uncovered part.

```gherkin requests.feature
Feature: Requests
  Scenario: Select a specific file
    Given visible file_list
    When request open file doc040 in the file list
    And intents open file in the file list
    Then path open_file/pick-file
    And end-fact selected(file=doc040)
```

## Optional · Connect an agent and record what happened

Save **`evaluate_files.py`**. The first call runs only the planner.
The second uses a tiny deterministic stand-in for an agent. It reads the
request and operates the file list. The adapter maps the observed action to
a route ID. It never reads the expected path to produce the answer.

```python evaluate_files.py
"""Measure planning and agent runs against the request cases."""

from collections.abc import Sequence
from pathlib import Path

from clew import Planner, RankingConfig, Step, Target
from clew.config import weight_grid
from clew.evaluation import AgentRun, Case, Guidance, evaluate, load_cases, sweep, write_json
from clew.run_scoring import RunRecord, record_state
from files import FileList

config = RankingConfig.load("ranking.yaml")
planner = Planner.from_paths("scenarios", "file-index", config=config)
cases = load_cases(Path("requests.feature"))
baseline = evaluate(cases, planner)
assert baseline[0]["distance"] == 0


def run_agent(case: Case, context: Sequence[object]) -> AgentRun:
    """Act as an agent that opens the requested file."""
    app = FileList()
    before = record_state(app.observe())
    key = next(word for word in case.request.split() if word.startswith("doc0"))
    target = Target.parse(f"file_list/row[{key}]")
    app.execute(Step("click", action_target=target))
    after = record_state(app.observe())
    record: RunRecord = {
        "start": before,
        "events": [{"action": "select", "target": str(target), "ok": True, "after": after}],
        "end": after,
    }
    path = ("open_file/pick-file",) if app.selected != before["selection"].get("file") else ()
    return AgentRun(path, record=record)


results = evaluate(
    cases,
    planner,
    agent=run_agent,
    guidance=[Guidance.ACTION, Guidance.EXPLANATION],
    repeats=2,
    min_route_score=1.0,
    label={"agent": "local", "model": "example"},
)
assert len(results) == 4
assert all(row["grade"]["passed"] for row in results)
write_json(Path("runs.json"), results)
grid = weight_grid(config, factors=["keyword", "ui"], step=0.5)
write_json(Path("weights.json"), sweep(results, grid))
```

Run `uv run python evaluate_files.py`. Inspect `runs.json` for the four
attempts and `weights.json` for cached comparisons. Change only the expected
end fact to `doc050` to see a correct route fail the final-state check.
Restore it before continuing.

For a real agent, reset the app to `case.state` for every attempt. Send
`case.request` and the supplied `context` to the agent. Record actual calls,
failures and observations as they happen. Return the observed route and
record. Set `min_route_score` to request grading, including end checks.
The stand-in ignores context, so these runs check the wiring only.

## Optional · Compare models and draw charts

Repeat evaluation with each model selected by your host and give each run
its own label. Use `levels` for the five information levels or `guidance`
for named variants. For generated gaps, return `gap_outputs` and supply a
`gap_judge` that scores each output between zero and one.

A sweep reuses cached candidates. It cannot predict how a different agent
would act. Reserve cases with `@holdout` and rerun promising settings live.
Install `clewkit[ci]` for charts and run `clew plot --help` for the report
options. For prompt comparisons see [the promptfoo provider](../promptfoo/provider.mjs).

## Test settings, models and prompts in CI

`clew thresholds` tests every ranking setting, AI model and system prompt from
one file. It plans each request the way your app would and runs no steps. Every
graded result is `right`, `missed` (the route differs without adding unrequested
actions) or `wrong` (an unrequested action or an extra execution of one).
The test compares the ordered route, including any explicit `GAP` steps.

A loose threshold looks good until someone asks for something your app cannot
do. Include such requests and end them with `reject request`.

```gherkin refusals.feature
Feature: Requests the app cannot do
  Scenario: Another app's job
    Given visible file_list
    When request email the weather report to finance
    Then reject request
```

```yaml thresholds.yaml
scenarios: scenarios
embeddings: false
cases: [requests.feature]
holdout: [refusals.feature]
sweeps:
  min_coverage: [0.25, 0.5, 0.75, 1]
  weights.ui: [0, 0.167, 0.5]
candidates:
  strict: {min_coverage: 0.75, gap_score: 0.3}
limits: {max_wrong: 0}
```

Run `uv run clew thresholds thresholds.yaml --output report`, or call it from Python.

```python check_thresholds.py
"""Run the threshold tests and write their report."""

from pathlib import Path

from clew.thresholds import ThresholdTest, run_thresholds

if __name__ == "__main__":
    report = run_thresholds(ThresholdTest.load(Path("thresholds.yaml")), Path("report"))
    assert not report.problems
    assert Path("report/thresholds.html").is_file()
```

Open `report/thresholds.html` for the best completed tuning results, charts of
named candidates and model/prompt combinations, and searchable single-setting
sweeps. Choose **View requests** on a setup, or select a sweep point, to see
the settings and changed requests directly below that selection.
Put settings you want to vary together under one name in `candidates`. Each
candidate is scored as a single setup with those changes applied together.
`thresholds.json` holds every result,
`thresholds.md` a short summary and `thresholds.png` the charts, if
`clewkit[ci]` is installed.

| Key | Meaning | Default |
|---|---|---|
| `scenarios`, `cases` | Scenario folder and request files, relative to this file | Required |
| `holdout` | Request files reported separately. Do not choose settings from them. `@holdout` marks a single case. | None |
| `embeddings` | `false` tests without meaning search. ⚠ `true` **needs a [model file](offline.md)**, and a fastembed model name uses that model. | `false` |
| `settings` | Changes to the shipped settings that every setup starts from | None |
| `sweeps` | Setting name to values, tried one at a time. `weights.ui` names a weight. Any `RankingConfig` field works. | None |
| `candidates` | Name to a group of settings tried together | None |
| `models`, `prompts` | Model names and named system prompts to compare. The first of each is used for sweeps and candidates. | No model, empty prompt |
| `matching` | `classic`, `batched` or `ai`, the first used for sweeps | `classic` |
| `host` | `MODULE:ATTR` of your adapter | No AI |
| `replies` | File of saved AI answers | None |
| `limits` | `min_right` and `max_wrong` for the starting setup, as fractions of all requests | No limits |

### Connect your AI once, then replay it

Point `host` at a function returning a `clew.thresholds.ThresholdHost`. Its
`connect(model, prompt)` opens your itemizer, and your judge if you have one. Set
`judges=False` if you have only an itemizer. Its `observe(case)` returns the
state your app would really report when a case starts. Request files name only
a few facts, and without the rest your app's own checks can refuse good
requests. Pass the same `resolve_phrase`,
`text_slots` and `ui_surfaces` your app gives its planner.

Run with `--live` to ask the questions that have no saved answer. `--max-calls`
limits the cost and `--sessions` sets how many run at once. Commit the replies
file. Later runs replay it, so CI needs no AI provider or login. If answers are
missing, replay writes an incomplete report and exits 2 without checking the
limits. Affected requests are marked `unanswered`, and charts leave gaps for
setups without all their replies. An interrupted live run keeps the answers it
saved. Rerun it with `--live` to collect the rest.

A change to a prompt, request or scenario can introduce new questions. Change
`revision` in the host when your plugin's own wording changes. The replies file
contains the request texts, so keep private requests out of it.

In GitHub Actions, run the same command without `--live`. It exits 1 when a
limit is missed and 2 when the test could not run, and adds its summary to the
job page. Use `--only compare`, or `--only min_coverage`, to run one part. With `embeddings: true`, put the [model file](offline.md) in the job's cache
first. The test stops if it is missing and never downloads it. The same goes for
an [`example_model`](languages.md#optional--add-a-model) under `settings`,
`candidates` or `sweeps`. Put it under `candidates` to compare it with no model.
For a check with no model and no AI, keep `embeddings: false` and use a host without
`connect`. The host can still supply observations and resolve authored phrases.

## Choose ranking categories

Set `categories` in a ranking file or pass a tuple to `RankingConfig`. It is
the full list of signals to combine. Omit it to keep `keyword`, `meaning`,
`ui` and `followed`. For example, a JSON file can contain
`{"categories":["keyword","ui","selection_continuity"],"weights":{"keyword":2,"ui":1,"selection_continuity":0.25}}`.
Weights are relative. Changing a weight alone does not activate an experiment.
The optional host judge remains a separate tiebreaker. The planner still uses
keyword retrieval to find candidates and applies its normal hard constraints.
Omitting `meaning` skips embedding queries.

| Experimental category | What it measures |
| --- | --- |
| `ui_disruption` | Like `ui`, with costs for each required widget operation, including prerequisite steps. The defaults for `ui_show_cost`, `ui_hide_cost`, `ui_collapse_cost` and `ui_expand_cost` are 1, 3, 2 and 0.5. Use it in place of `ui` to avoid weighting screen changes twice. |
| `selection_continuity` | Fewer switches between known values of the same selection. First selections, wildcards and unresolved placeholders incur no cost. |
| `prerequisite_readiness` | Fraction of non-async requirements met before inserting prerequisite steps. A step with no such requirements is ready. Set `async_facts` to match the host tracker. |
| `chunk_continuity` | Fraction of steps that directly follow the preceding step within a shared authored chunk. |

Each experimental category starts with a relative weight of 1/6 when selected.
These are optional alternatives for host testing. None has demonstrated a
quality gain on the small host baseline. No extra inference is involved.
Use the same categories when collecting and reusing cached candidate scores.
Rebuild the cache after changing operation costs or asynchronous fact names.

## Sweep weights without an agent

`clew.evaluation.ranker_weight_effects` replans fixed case intents while varying
one factor's share of the active ranking weight. Other active factors keep their
relative proportions. The sweep calls no itemizer, judge, or gap filler. The
meaning factor uses local embeddings when available. A keyword-only index or
`RankingConfig(use_meaning=False)` runs without embeddings.

Each point reports mean route match and the total number of remaining plan gaps.
The per-case rows include the expected path, planned path, and missing facts.
An edited route can avoid a gap by taking a different step, so read gap counts
alongside route match. These are planning results from the supplied starting
states.

`remaining_gaps` and route grades include every planned gap, as in previous
reports. `guidance_gaps` counts unmatched requests and missing prerequisites
that waiting alone cannot resolve. `async_waits` counts planned stops that
need a background result, once per stop even when multiple results are needed.
A mixed stop counts in both categories. Pass the host's `TrackingConfig` as
`tracking=` to use its asynchronous fact names. `user_inputs` counts steps
marked `perform: user`. These are predictions. No wait or input penalty is added.

For larger sweeps use `ranker_weight_effects(cases, library, index, jobs=4)`.
The default `jobs=1` avoids process startup on small inputs. Put a parallel
call inside `if __name__ == "__main__":` in an importable Python script.
The caller embeds distinct intents once. Each process gets its own copy of
the search data and evaluates independent weight settings. The model stays
in the caller and rows keep their original order. Cases, scenarios and the
search data must be picklable. No extra dependencies are needed.

Save the results with `clew.evaluation.write_json` and use `clew plot` or
`clew.plotting.try_plot` to chart the results. Higher means a closer route match
and farther right means fewer gaps. The upper right represents a 100% route match
with zero gaps. Each line follows one factor from 0% to 100% share. Pass `case=`
to `try_plot` to chart one case. Plotting uses the optional `clewkit[ci]` extra.

## Compare selected axes

Recorded runs include an `assessment` with outcome coverage, ordered route
score, event explanations and per-turn points when the host supplies prompt
boundaries. A verified milestone earns credit once per attempt. Repeated
unchanged actions, wrong targets and regressions can lower the score. The
grading threshold still applies to the route and declared end requirements.

Supply `route_judge=` to `evaluate` or `run_matrix`, or pass
`--route-judge MODULE:ATTR` to `clew evaluate` or `clew grade`. The
callback receives a frozen evidence dictionary with the request, selected
guidance, reference, actual route and host observations. Ask the judge to
return a JSON object with `fulfillment` and `efficiency` from 0 to 1,
`summary` as a one-line verdict, `explanation` as short paragraphs, and
`events` as zero-based indices of supporting events. Put the observed
outcome first in the explanation, then describe efficiency and any
uncertainty that affected the scores.

    {"fulfillment": 0.92, "efficiency": 1, "summary": "The agent selected the playback control.", "explanation": "The click succeeded, but the trace contains no playback state.\n\nThe agent proceeded directly to the expected control.", "events": [0]}

If evidence is insufficient, return `abstain: true` with the same text fields
and omit the scores. The dashboard shows the summary, then a blank line and
the explanation. Existing judges can keep returning a `reason` string.
The report preserves the deterministic assessment when review fails.

### Agentic dashboard

Open `views.html` for the agentic dashboard. It reports passes over
attempts for each scenario and condition, plots the score for each
repeat, and opens the recorded route and action timeline when you select
a dot. An optional route judge adds the **Route score vs. review
fulfillment** plot. Use **Run tag** and **Condition** to compare batches
and prompt variants. Refinement comparisons open this same dashboard.

Under **All attempts**, choose a reference run tag or evaluator condition.
The change badges use the same metric names as the table columns.
**Pass rate** displays a percentage and a count, such as `100% (1/1)`.
Its badge shows the change in percentage points (`pp`). **Route score**
and **Review fulfillment** compare medians. Hover over a badge or focus it
with Tab to see the reference and both values. The corresponding cells use
the same green for gains and red for regressions. Each comparison holds
the scenario, guidance and other axis fixed. Select a table row to open
an attempt, or select a specific **Repeat** in that row.

Run `clew plot matrix.json --agentic --output views.html` to regenerate it
from saved attempts, including any existing judge results.

With `clewkit[ci]`, run `clew plot matrix.json --output matrix.png` to
regenerate a chart from saved results. The chart plots each attempted case
and condition, shows individual scores and means, and prints available
scores over total attempts. Matrix HTML offers selectable metrics and each
cell links to its recorded attempts.
Run `clew plot matrix.json --output matrix.html` to rebuild that grid.
Both HTML reports work without the plotting extra.

### Tag batches for comparison

Tag each batch when you run it and keep its saved JSON for later comparisons.
For a day-by-day history, use the run date in `YYYY-MM-DD` form, such as
`2026-12-22`. If you run several batches on one day, keep the date first
in tags such as `2026-12-22 batch 2`. For release comparisons, use the
version under test, such as `v0.1.0-beta.1` or `v0.2.1`.

Pass `--tag v0.2.1` to `clew evaluate`, or call
`evaluate(..., tag="v0.2.1")` or `run_matrix(..., tag="v0.2.1")` in Python.
The tag is saved as `label.tag` on each attempt. A tag supplied directly
takes precedence over a `tag` in the existing labels. Text labels such as
`batch 2` also work. Untagged attempts remain visible.

Compare multiple tagged reports with
`clew plot earlier.json later.json --output comparison.html`.
For a report saved without tags, use the repeatable
`--tagged TAG REPORT` option to label it for this plot. The original JSON
stays as saved. Choose **Run tag** as a filter or an axis. Dates come first
in chronological order, then versions in SemVer order, then text labels
in natural numeric order. Prerelease numbers sort numerically and
prereleases precede the matching final version. Untagged attempts come last.

Use `clew.matrix.conditions` to expand named weight, threshold and system-prompt
variants alongside guidance modes and pairs of agent and model names. Pass the
scenario cases and a host adapter to `clew.matrix.run_matrix`. The adapter receives
a condition's resolved ranking configuration, system prompt text and agent/model
labels. It starts a fresh session for each attempt with that configuration and
runs the standard route and end-state grading. The prompt text controls the
evaluation instructions supplied by the host. ACP may append those instructions
to its base system prompt or prepend them to the first user turn if system prompts
are unsupported.

The matrix specification accepts these optional maps.

| Key | Variant format | Omitted default |
|---|---|---|
| `prompts` | Name to system-prompt instructions | Empty instructions |
| `weights` | Name to partial ranking weight map | Base ranking weights |
| `thresholds` | Name to partial map of any numeric `RankingConfig` setting, such as `min_coverage` or `beam_width` | Base ranking thresholds |

Only the supplied choices are crossed. Use an empty entry to include the base.
The route pass cutoff is a separate, fixed grading input. Occlusion controls the
scenario guidance supplied by the evaluator. The runtime planner still searches
its scenario library and uses the condition's ranking configuration.

Preview writes `matrix-preview.json` with the resolved settings and attempt count.
Pass `jobs` to use independent workers with a picklable planner and adapter callbacks.
Live evaluation writes `matrix-plan.json` and `matrix.json`, including each attempt's
route, grade, duration, and observations when provided by the host. Open
`matrix.html` locally to compare any two axes. Open `views.html` for the
agentic dashboard with per-scenario pass counts, score dots, optional
review scores, and linked attempt details. With matplotlib installed, use `matrix.png` for a static
comparison by guidance.

The promptfoo provider accepts a `matrixCommand` array to use the host's scenario adapter. Configure
`agent` and `model` per provider and supply prompt variants through promptfoo.
The provider also accepts `guidance`, `weights`, and `thresholds`. Use the matrix
API or host command directly to collect all selected prompts in one report.

## Refine a scenario library

`clew refine` evaluates candidate scenario files against a fixed request
suite. Keep your request suite and grading rules outside the scenario
directory. If the host derives cases from scenario replay, freeze its
baseline cases before allowing edits. To try weight settings, configure
the same weight conditions for both baseline and candidate.

Create a JSON configuration with `scenarios` and `output` paths relative
to the configuration file. Point `scenarios` at the root of your scenario
library, typically the original Git-tracked directory. It can contain nested
folders. Put `output` outside that library. Evaluation uses snapshots under
`output` and leaves the original files untouched until you explicitly apply a run.
For several non-overlapping libraries, use a list such as
`"scenarios": ["apps/editor/scenarios", "apps/viewer/scenarios"]`.
Clew labels the snapshots `root-1`, `root-2`, and so on, in list order.
The edit key `root-1/open_file` identifies a pair in the first root.
Changing the paths or their order requires a fresh baseline and output directory.
Set `evaluator` to an argument list for your evaluator and, for an
automatic loop, `agent` to an argument list for your authoring adapter.
For example, `{"scenarios":"scenarios","output":".local/refinement","evaluator":["python","evaluate.py"],"agent":["python","author.py"]}`.

The evaluator gets JSON on standard input with the run ID, snapshot
directory, output directory, changed stems, optional `tag`, and the
`evaluation` configuration object. Commands run from the parent of the
scenario directory. Standalone `{scenarios}` and `{output}` arguments
are replaced with the corresponding absolute paths.
For a list of roots, `scenario_directories` maps each label to its saved copy and
`{scenarios:root-1}` can pass one directly. Commands for a list of roots run from
the configuration file's directory.

Return a JSON array
of Clew evaluation rows on standard output, or set `result_file` to a
relative path inside the output directory, such as `matrix.json`. A
file-producing evaluator may exit 1 to indicate graded failures. Include
a fixed `case` and `expected` route for each row, with `grade.passed`
and `grade.end_state_ok` for outcome comparisons. Runs record each edit,
the exact scenario bytes, outcome rows, and changes to discovery.
If the adapter calls `run_matrix`, pass through the requested `tag`
so the evaluator's own reports use it. Clew also labels its saved
attempts with that tag. Prompt, weight, threshold, and guidance labels
remain separate conditions. A changed batch tag does not change which
baseline attempt a candidate is compared against.

The authoring command gets JSON with `system_prompt`, project tutor
context, the candidate files, non-holdout results with weaker cases
first, and any recent static diagnostics. Return an object with an
`edits` map. Each key is a scenario stem relative to the library and
each value is `[feature_text, layout_text]` or `null` to delete the
pair. Return an empty map to stop. The adapter can pass the supplied
instructions to any model or agent. Set optional `catalog`,
`project_root` and `vocabulary_adapter` for project-specific checks.
`vocabulary_adapter` uses `MODULE:ATTR` and may be a vocabulary or a
factory. `ui_surfaces` can supply widget-to-surface names to the tutor.

- `clew refine tutor CONFIG` displays the authoring instructions.
- `clew refine start CONFIG --tag "01 Baseline"` saves the baseline and returns the tutor.
- `clew refine iterate CONFIG edits.json --parent baseline --tag "02 Candidate"` checks and
  evaluates an edit. Use a saved run ID to build on that candidate.
- `clew refine run CONFIG --iterations 3 --tag-prefix refined` runs up to
  three proposals and labels them `refined-01`, `refined-02`, and `refined-03`.
- `clew refine report CONFIG RUN` reads a saved report.
- `clew refine compare CONFIG baseline RUN_A RUN_B` writes the agentic
  dashboard, the matrix, and their evaluation JSON. Pass any two or more run IDs. Add
  `--tagged "Display name" RUN` to include a run with a different label.
  The export uses saved tags where available and leaves the runs intact.
  Open the returned `html` for the dashboard, or `matrix` to choose
  **Run tag** and **System prompt** as matrix axes. If the evaluator wrote
  matrix plans, expand the resolved settings section
  to read the original prompt texts and settings. Pass the returned
  `results` path to `clew plot` for a static chart.
- `clew refine apply CONFIG RUN` applies a reviewed snapshot to the
  original directories after checking affected pairs for intervening edits.

Edited pairs must declare `# __version__: 1.0.0` before the Feature and
`__version__: "1.0.0"` at the top level of the sidecar. Replace any old
sidecar `version: 1` when upgrading a pair. Legacy pairs remain readable
for existing hosts and as baseline inputs. Use
`clew lint path/to/example.feature` to check syntax and both declarations
without traversing the library. Pass multiple paths to check files and
directories together. During migration, pass `--allow-legacy`
to lint pairs that have neither declaration.

### Enable refinement over MCP

The local stdio server advertises `configure_refinement` even when
started without a refinement file. Call it with a `config` object using
the same keys as the JSON file above. Optional `directory` sets the base
for relative paths and defaults to the server's working directory. The
tool returns a `refinement_id` and the tutor without running the baseline.
The study stays available for the server process. Pass its
`refinement_id` to later refinement calls or omit it to use the most
recently configured study.

`--refinement-config CONFIG` optionally preconfigures an initial study
from a file for the life of the server. It defaults to unset.
`--no-inline-refinement` disables inline configuration for the server
process. Embedded hosts can use `build_server(refinement=...)` to
provide a study or opt into inline configuration with
`allow_inline_refinement=True`, which defaults to false for embedded hosts.

Call `start_refinement` to get the `clewkit-tutor` payload and the
baseline evidence. `clewkit_tutor` returns the instructions again on
demand. `refine_scenarios` evaluates an edit map against its parent
snapshot. `refinement_report` reads a saved run and `run_refinement`
drives the configured agent for the requested number of iterations.
The optional `tag` on `start_refinement` and `refine_scenarios` is a
nonblank string and applies to the individual run. The optional
`tag_prefix` on `run_refinement` labels its candidates in proposal order.
All three default to no explicit tag. Call `compare_refinement` with
`runs: [{"id": "baseline"}, {"id": "RUN_A"}, {"id": "RUN_B", "tag": "Revised"}]`
to export the same interactive matrix. The optional `tag` on a selected
run overrides its label for that export only.
Applying an evaluated snapshot is an explicit CLI operation.

## Collect agent attempts in pytest

Install `pip install "clewkit[pytest]"`. Save **`test_agents.py`** next to
`files.py` and build the index with `python build_index.py`. Enable the
plugin with `pytest_plugins = ["clew.pytest_plugin"]` in the test module
or the root `conftest.py`. Only marked tests expand.

This deterministic adapter gets the file code as task input because the
tutorial scenario title is just “Open a file”. It ignores hints. Use a fresh
agent session in its place for a real comparison. Pass the request and hints
to the agent and keep the expected steps and reference observations private.

```python test_agents.py
"""Run the agent cases as pytest tests."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from clew import Planner, Step, Target
from clew.evaluation import AgentRun, Case
from clew.pytest_plugin import AgentTest
from clew.run_scoring import record_state
from files import FileList

pytest_plugins = ["clew.pytest_plugin"]
root = Path(__file__).parent


@pytest.mark.clew_agentic(root / "scenarios", pattern="open_file")
def test_agent(clew_attempt: AgentTest) -> None:
    """Grade one agent attempt against the scenario."""
    scenario = clew_attempt.scenario
    reference = scenario.replay(FileList())
    planner = Planner.from_paths(root / "scenarios", root / "file-index")

    def agent(case: Case, hints: Sequence[object]) -> AgentRun:
        app = FileList()
        start = record_state(app.observe())
        file = scenario.example_bindings["file"]
        target = Target.parse(f"file_list/row[{file}]")
        app.execute(Step("click", action_target=target))
        end = record_state(app.observe())
        path = ("open_file/pick-file",) if app.selected == file else ()
        return AgentRun(path, record={
            "start": start,
            "events": [{"action": "select", "target": str(target), "ok": True, "after": end}],
            "end": end,
        })

    clew_attempt.run(planner, reference, agent)
```

Run `pytest --collect-only -q test_agents.py` to see 12 attempts without
starting a session. Run `pytest test_agents.py` for all of them or
`pytest "test_agents.py::test_agent[open_file-example-1-explanation-run-1]"`
for one. A failed replay, route score below `min_route_score` (default 1.0)
or missing expected end state fails that test. A passing `run` returns the
evaluation result.

For Python discovery, import `discover_agent_tests` from `clew.pytest_plugin`.
Calling `discover_agent_tests("scenarios")` returns the same attempts as the
marker with that directory. Both accept `pattern` (default `"*"`), `vocabulary`,
`repeats` (default 1) and `guidance` (default all six modes, in order
`intent`, `intent-outcome`, `intent-steps-outcome`, `action`, `explanation`, `action-explanation`).
For example, `guidance=["action", "explanation"], repeats=3` gives six attempts per row.
Alternatively pass `cells=` from [conditions](#compare-selected-axes), which
already includes guidance. Use `clew_attempt.condition` in your host to configure
the agent, model, prompt and ranking settings for that attempt.

## Worked agentic dashboard examples

Run these commands from your project root. Replace `my_host.evaluation:run_agent`
with your [host's agent adapter](#optional--connect-an-agent-and-record-what-happened).
Use the same evaluation cases and grading settings across runs you want to compare.

### Compare several scenarios

Use a `requests.feature` with several named evaluation cases. Leaving out
`--case` runs every case. This example runs three attempts per case with
one guidance setting and saves them under the `Baseline` tag.

    clew evaluate requests.feature scenarios --index file-index --agent my_host.evaluation:run_agent --guidance action --repeats 3 --min-route-score 0.8 --config ranking.yaml --tag Baseline --output matrix.json
    clew plot matrix.json --agentic --output scenario-reliability.html

Open `scenario-reliability.html` and compare the **Pass rate** column in
**All attempts** to see which scenarios completed most reliably. Select a row
or a dot to inspect an individual attempt.

### Compare runs for one scenario

Suppose `before/scenarios` and `after/scenarios` hold two versions of the
scenario library. Build an index for each version and run the same named
case against both. `--case` takes the name in `requests.feature`.

    clew index before/scenarios --output before/index
    clew index after/scenarios --output after/index
    clew evaluate requests.feature before/scenarios --index before/index --agent my_host.evaluation:run_agent --guidance action --repeats 3 --min-route-score 0.8 --case "Select a specific file" --config ranking.yaml --tag Before --output before.json
    clew evaluate requests.feature after/scenarios --index after/index --agent my_host.evaluation:run_agent --guidance action --repeats 3 --min-route-score 0.8 --case "Select a specific file" --config ranking.yaml --tag After --output after.json
    clew plot before.json after.json --case "Select a specific file" --agentic --output file-comparison.html

Open `file-comparison.html`. Under **All attempts**, choose `Before` as
the reference run tag to see the signed changes for `After`. Include more
tagged JSON files in the same `clew plot` command to compare additional runs.
If you already ran a [refinement study](#refine-a-scenario-library), its comparison
command and MCP tool open this same dashboard from the saved runs.

## Show progress while Clew tests edits

If your agent tries three edits, how can you tell whether it’s still
testing the original scenarios or has started checking the edits?

Ask your MCP client to include a progress token with `run_refinement`.
Clew reports **1** when it finishes testing the original scenarios,
**2** after checking the first edit, and so on. It leaves the total
open because the agent can stop early.

With a token, `propose_plan` and `revise_plan` report **0** when Clew
starts matching the request. `start_refinement` and `refine_scenarios`
report **0** when testing begins.

Without a token, Clew sends no progress messages. Updates stop when the
call ends. To follow a plan that’s waiting for someone to save a file
later, [subscribe to plan changes](responses.md#subscribe-to-plan-changes-over-mcp).
