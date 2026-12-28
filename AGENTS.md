# clewkit

Start with the [host tutorial](docs/README.md) to integrate ClewKit.
Run `uv run pytest tests/test_docs.py` to check the documentation. Each fenced
block in `docs/` names its language and project-relative filename on the opening
line, for example `python files.py` after the backticks. Use complete files. The tests extract them,
run the Python scripts, and check them with Ruff and mypy.

**Install name:** `clewkit` · **Import name:** `clew` · **Language:** Python

The current minimum is Python 3.11. Raising it to Python 3.12 is planned for a future release.

A *clew* is the ball of thread that leads you out of a labyrinth. clewkit plays that role for AI-driven UIs: it
recommends a path through a UI, keeps the user on it (or adapts it to where they wandered), and helps them avoid
pitfalls. It does this by stitching together **human-written scenarios** instead of letting an AI invent the UI.

## Contribution guidelines

Every pull request into `master` raises the version in `pyproject.toml` and runs `uv lock`,
because each merge is [released](docs/design/releases.md).

Use everyday examples throughout the documentation, such as choosing a file or opening a folder.
Avoid industry-specific terms in prose, sample data and runnable examples.

Run `uv run --locked --extra mcp mypy --strict` from the repository root.
Type every Python function, including fixtures, nested helpers, tests, benchmarks,
examples and scripts. Annotate test inputs and use `-> None` even on a test
without parameters. Keep the repository-wide check enabled for new files.

Run `uv run --locked colint .` for [colint](https://github.com/ColinKennedy/colint/tree/master/docs/rules),
which checks Python conventions that Ruff does not. `[tool.colint.lint]` in `pyproject.toml` lists
the enabled rules. Fix a finding when you can. To keep the code as it is, use the comment described
on that rule's page and give the reason.

Run `uv run --locked wanna-split .` for [wanna-split](https://github.com/ColinKennedy/wanna-split),
which finds statements that could become private helpers. It should print nothing. To keep a
function as it is, add `# wanna-split: ignore[WSxxx]` and give the reason.

Give every test, including benchmark tests and parametrized cases, a descriptive
name and a one-line docstring explaining what behavior it protects and why.
Describe the expected outcome in terms a reader can understand without reading
the test body.

When you add, change or remove a feature, update the
[ACP, MCP and Python comparison table](docs/design/protocol-review.md#planning-capabilities-by-interface)
in the same change. Add a row for each new feature. Check all three
columns and say what the app must provide. List only features that work today.

New features that do not rely on LLMs must include regression tests that run without an LLM.

ClewKit must work on computers with no internet connection. No feature may need a downloaded
model, and no code may download one unless the user asks for it explicitly. Prefer a solution
without a model. If a feature can use one, keep it optional and off by default, add it to the
table in [Run without internet](docs/offline.md), and put a notice where the docs describe the
feature. `tests/test_offline.py` runs with the network blocked.

Give each MCP tool an explicit nonempty `@mcp.tool(description=...)`.
Describe every parameter in the function docstring's `Args:` section,
including the injected context. Also document every
client argument with `Annotated[..., Field(description="...")]`, including optional
arguments and fields of nested input models. The SDK supplies `Context`.
Run `uv run --extra mcp pytest -q tests/test_mcp_descriptions.py` to check both
the declarations and the schemas clients receive.

Document every new or changed MCP configuration setting in the user-facing docs. Name the tool
and setting, explain what it changes, list its accepted values and default, and state how long
the setting applies.

### Describe current functionality

Start with the [design index](docs/design/README.md). Each feature design
in `docs/design/` explains what the feature does today, why it works that
way, its constraints and a concrete example. Use present tense. Mention
a rejected alternative only when its trade-off explains the current design.

When a feature changes, rewrite the affected sections, examples and index
entries in place. Remove obsolete guidance and conclusions that depend on
it. Keep proposals, scope, implementation tasks, PR sequences and release
criteria in plans outside `docs/design/`. Do not append corrections,
decision histories, experiment diaries or per-PR reports to designs.

Link to relevant tests or saved results. Keep experiment details with
their benchmarks. For comparisons, use the same inputs, define counts
and timing boundaries, and distinguish automated results from cases
requiring review or AI.

## The problem

When an AI generates UI on the fly (e.g. via A2UI), users can't get back to where they were, the experience isn't
reproducible, and nobody can art-direct how the AI moves through the app. clewkit replaces "let the AI decide" with
"pick and stitch curated steps, and only let the AI fill small, checked gaps".

## Hybrid, not modal

clewkit doesn't replace free AI-generated UI. It works alongside it, step by step:

- **High-confidence steps** (strong match, requirements met): clewkit drives them. They're reproducible and
  art-directed.
- **Low-confidence steps, or no match:** handed to the host app's free AI UI generation to fill
  the gap.
- **Strong match missing one requirement:** clewkit keeps the step and hands only the missing requirement to the
  AI (e.g. "select a file"), then continues.

A request with no usable matches is simply all free AI, which is where a host starts before clewkit is added. For
measurement, CI can run with clewkit switched off as a baseline. That's a test setting, not a user-facing mode.

## AI access

clewkit has no opinion on AI providers. Each AI job is its own plugin, and the host may supply, replace or omit
every one: `Itemizer` (split a request), `Judge` (tiebreaker), `TurnClassifier` (label a message sent during a
plan; unclear messages default to pause) and `GapFiller` (host-provided, normally a strong model). One object can
be both Itemizer and Judge. clewkit doesn't need to know about ACP. The host implements these
plugins using its ACP agent.

The optional `clewkit[local-llm]` extra provides `clew.local_llm.LocalLLM`, an Itemizer and Judge for a small local
model (any OpenAI-compatible server, or `llama-cpp-python` in-process). clewkit does not bundle or download
models. `clew bench` measures the speed and quality of any itemizer or judge. Results, the model comparison and
the recommended models are in [BENCHMARKS.md](BENCHMARKS.md).

## Two halves

1. **Runtime:** turns a user's request into a step-by-step plan made from scenario steps, then tracks that plan
   against what's actually on the user's screen.
2. **Agentic CI tooling:** agents run locally (not in hosted CI, which may replay saved answers). It measures how well an AI agent follows the expected
   path and tunes prompts and ranking weights. Results are written as JSON and graphed when the optional `ci` extra (matplotlib) is installed; promptfoo is optional.

For optional integration tests, see [host setup](docs/design/optional-host.md).

## Host boundary

The core plans, delivers and verifies guided paths against host-supplied scenarios and observed facts. The
public contracts use stable target identifiers, declared widget changes, placement hints, pins and progress
events. A host resolves those targets and decides how to execute actions, lay out and render controls,
collect user input, and present progress or questions. A host may use an embedded chat, a toolbar, a CLI,
or another entry point. Those choices belong to its adapters.

The host depends on ClewKit. The host's chat, docks, QML controls, A2UI surfaces, ACP agent and
MCP transport are examples of host implementations. Keep the core and its plugin contracts independently
installable and testable. Optional player overlays use those public contracts, and integration tests exercise
a test app as one consumer alongside toolkit-independent tests.

## Core concepts

- **Scenario:** a human-written, human-reviewed walkthrough of a task (e.g. "open a file"). Scenarios are always
  curated and checked into the git repo of the app they describe. clewkit never saves new scenarios by itself.
- **Chunk:** a tagged run of consecutive steps that make one unit of work (e.g. "update task", "view node data").
  Chunks let a strong multi-step match win even when its first step is a weaker match.
- **Step:** one move in a scenario. Each step has:
  - **requires:** exact things that must be true first, beyond which widgets are showing:
    - selection / focus (e.g. "a file is selected")
    - data state (e.g. "task assigned to me", "status is WIP")
    - app / session (e.g. "logged in")
    - waiting on a result (e.g. "the job finished")
  - **results in:** what becomes true after the step.
  - **action:** what the user does: click, type, drag.
  - **look (explanation):** where the user should look.
  - **tips:** explanatory text for the action and explanation parts.
  - **widget metadata:** which widgets are visible, expanded or collapsed, and where they sit.
  - **data slots:** named placeholders for the fake data (e.g. `<file>`) that get replaced with real data at runtime.

### Scenario format

Each scenario is two files side by side:

Declare the schema with `# __version__: 1.1.0` before the Gherkin Feature and
`__version__: "1.1.0"` at the top level of the layout for protected actions
or generated outputs. Ordinary scenario pairs can keep `1.0.0`. `clew lint` checks both
files when given either path. Use `--allow-legacy` when checking a pair that
has neither declaration during migration.

**`name.feature` (Gherkin): the words.** Holds everything people read and the search indexes.

- `@only:<features>` or `@hide:<features>` on the Feature or Scenario controls
  [scenario discovery](docs/getting_started.md#choose-where-a-scenario-appears).
  Examples tables can separately narrow discovery for `test` and `agent`.
- `# step: <id>` comment = step anchor. Gherkin can't tag single steps, but parsers keep comments with line numbers,
  so the anchor marks where a step starts and links it to the sidecar.
- Put `# repeatable: false` under the anchor of a `When` action whose replay
  could duplicate work, such as a third-party write, asynchronous submission
  or subprocess that publishes a file. Leave read-only checks and waits alone.
  Preserve `# repeat-message:`, `# repeat-confirm:` and `# repeat-confirm-tip:`.
  Strict lint requires all three. See [repeat protection](docs/getting_started.md#ask-before-repeating-an-action).
- `Given` = requires
- `When` = action. Its doc string (`"""`) is the action tip.
- `Then the user looks at ...` = look. Its doc string is the explanation tip.
- Other `Then` / `And` lines = results in
- `Scenario Outline` + `Examples` = data slots (`<file>`)
- **Every part is optional.** Gherkin doesn't require Given, When or Then, and steps are found by their anchors,
  not by keywords. Explanation-only steps have no `When`. Action-only steps (where you act is also where you
  look) have no "looks at" line. A step with no explanation target means "look at the action target".
- *requires* and *results in* lines are turned into structured facts by step definitions (patterns, as in
  behave or pytest-bdd), e.g. `file "<file>" is selected` → `selected(file=<file>)`. Keep a small, shared
  vocabulary.

**`name.layout.yaml` (sidecar): the screen.** Keyed by step id.

- `chunks`: named runs of consecutive step ids. They're here rather than in Gherkin because `Rule` can't split one
  scenario's steps.
- `start`: the widgets visible before the first step.
- per step, all optional: `action` and `explanation` targets (`widget` or `widget/element`, slots allowed), and the widget
  changes `show`, `hide`, `collapse`, `expand`.
- Optional placement hint for widgets the user may not have open: `show: {file_detail: {next_to: file_list}}`.
  Without one, the app uses the widget's default spot.
- **Deliberately minimal.** No docks, sizes, split trees or positions. The ranker only needs which widgets are visible
  or collapsed, and every extra field is authoring cost. Add more only when something concrete needs it.
- Authors write only the changes. The loader replays `start` + changes to get the visible set at each step.
- Widget ids come from the app's widget catalog.

**Keep the linter in sync.** Whenever you change Gherkin (`.feature`) or
`.layout.yaml` files, run `clew lint` on the affected pairs. Extend the linter
in the same change for every new or changed syntax, field or rule. Check that
required fields are present and optional fields may be omitted. Validate
types and allowed values whenever a field is present. Accept only the
specified boolean literals and enum members. Reject invalid values instead
of coercing them or silently using a default. Check dependencies between
fields and across the two files. Report the file, line, offending field and
expected values. Add offline regression tests for valid and invalid cases,
including omitted optional fields, missing required fields, wrong types and
unsupported values.

**Lint check** (`clew lint`): every anchor has a sidecar entry and every sidecar entry has an anchor; widget
ids exist in the catalog; a step has `action` exactly when it has a `When`, and `explanation` exactly when it has a "looks
at" line; slots match the `Examples` columns; chunk steps are consecutive; facts parse.

## Runtime pipeline

1. **Interpret the request.** Try the scenario's alternative phrases locally. In the default
   `classic` mode a configured Itemizer can split unmatched requests. The optional
   [batch modes](docs/settings.md#choose-matching-over-mcp) split locally.
2. **Retrieve** candidates at three levels: whole scenario, chunk, single step. Prefer the longest good match.
3. **Check requirements:** compare each candidate's *requires* with the previous step's *results in*.
   - Requirements met: the candidate is valid.
   - Requirements not met: that's a gap. First look for a curated step whose *results in* fills it, which needs
     no AI. Only if there isn't one, hand the gap to the host's gap-filler plugin with what must
     become true, the user's intent and any pins. Afterwards, check the observed state to confirm the gap was
     actually filled. AI-made steps are marked low-confidence and are never saved.
4. **Rank** valid candidates with weighted factors:
   - **Keyword match** (BM25) between intent step and step text.
   - **Meaning match** (small embedding model), which catches different words with the same meaning.
     Optional and off by default, because it needs a [model file](docs/offline.md).
   - **UI continuity:** how many widgets would need to show, hide, collapse or expand to go from the user's
     *actual* screen to the step's visible set. The user's layout is never forced to match a scenario's layout.
     Any change to a pinned widget is not allowed at all (see below).
   - **Followed-before / same-chunk bonus:** rewards staying inside a run that real scenarios contain.
   - **AI judge.** Classic can ask about close matches. `batched` groups uncertain choices
     into one call. `ai` includes confident choices in that call too.
5. **Reject weak matches** using raw scores *before* combining ranks. Rank fusion alone can't express "all bad".
6. **Score whole paths, not single steps:** keep the best few partial plans, extend each one step at a time, and keep
   the best few again (beam search). This avoids choosing a nearby step that blocks a much better run later.

Keyword and meaning indexes are built once per release and shipped as files. No GPU is needed, and it must run well on
small VMs. Keep AI calls few. Measure planning and host execution separately when diagnosing delays.

## Plan tracking and pauses

The chat is a sidecar. Users wander off mid-plan, especially while waiting on something slow. The plan tracks
**what must be true**, not a step counter. Each turn, compare the plan with the user's real UI state:

| Situation | Action |
|---|---|
| The user already did the next step themselves | Skip it, because its *results in* is already true |
| The next step's needs fit into the current view | Adapt in place: add only what's missing and keep their layout |
| The next step needs a very different screen | Ask ("Resume at step 4?"). Never force it |
| The next step is waiting on an async result | Pause. When the result arrives, notify and offer to resume, adapted to wherever the user is |

Choose between adapting and asking based on how many widgets would change.

**Resume from any screen.** A user may run a few steps, wander to any
other screen, and later say "continue at step 5" even though their view is not what step 4 left
behind. The plan must accept that from any state: it keeps its place, re-observes the screen, and
fixes only what step 5 needs (curated fill step first, then the host's gap-filler, or a question).
It never demands the user return to a "correct" screen. Every new plan-tracking feature
(propose/revise, jump, resume) must work after a screen change; add a test for that.

The host can pause a plan while handling unrelated requests independently. A pause never
invokes the gap filler. An external result can offer to resume a paused plan. Only the user
can restart it. Resume checks the current screen and repairs missing requirements.

## Plan review: propose, reject, retry

The first plan can be wrong, so `Session.propose` plans without running. The user sees the numbered
steps, marks bad ones and may add a note, and `Session.revise` plans again. Rules:

- Steps the user did not reject stay (locked by intent text). Rejected curated steps are
  **hard-banned for that request only** (`Plan.rejections`); nothing is remembered across requests.
- The note goes to `GuidedItemizer.itemize_guided` and `GuidedJudge.judge_guided` when the host's
  plugin has them (`clew.Feedback`). Without them only the bans apply.
- `Session.bind` supplies slot values (typed by the user or filled by AI). `Proposal.unbound` says
  which step first needs each missing slot; `Proposal.defaults` marks example-only values.
- `Session.approve` starts the plan. `Session.jump_to(i)` continues at any step from any screen.
- `clew.PlanTools` and `mcp_server.register_planning` expose all of it (1-based step numbers).
  Send rejected numbers and the user's correction together in `revise_plan`. A result with
  `outcome: rejected` lets the host retry against the same steps with its full ordered
  `revised_intents`.
- `Session.revise` works on running and completed plans. Accepted finished steps keep their progress.
  Rejecting a finished step lets the user review a correction from the current screen while previous
  actions stay applied. A ban also stops the tracker inserting that step as a repair step.
- A request no scenario covers is not an error: `propose_plan` reports `plan.coverage` of `none` and issue guidance
  telling the agent it is not a dead end (try another way, or ask the user).

## Pinned widgets (user locks)

**Pinning is opt-in and expected to be rare.** By default everything on screen is fair game: clewkit may show, hide,
collapse, expand and change any widget, and the design should stay optimized for that common case. Pins are the
exception. At runtime the user can **pin** a widget, or a part of one (same
`widget/element` addressing), so that nothing moves or changes it: not the planner, not gap-filling, not the AI. A
pinned widget can sit between movable ones, so this works per widget rather than by screen region.

- Pins are runtime user state, never part of scenarios. The driver reports them with the observed UI state, and
  the app can also set them from a chat command ("pin the task list").
- Pin scope: `layout` (can't be moved, resized, closed, collapsed, or have widgets tabbed into or split from it) or
  `all` (also no changes to its content, such as selection, filters or scrolling). Default is `all`.
  Hosts report active locks as `Pin` values in `ObservedState.pins`. Unpinning removes the lock from that set.
- **Hard constraint everywhere:**
  - A candidate step that would change a pinned widget is filtered out, or adapted (e.g. show the new widget
    elsewhere) if that's possible without touching the pin.
  - Pins are passed to AI gap-filling as constraints, and its output is checked against them.
  - Plan tracking never "snaps back" through a pin.
- If the only way forward needs a pinned widget changed, **ask the user** (unpin, or do that step themselves).
  Never override a pin.

## Traversal is pluggable

clewkit has **no opinion on how a step gets executed**. It uses dependency inversion: a traversal plugin (driver)
does the work, by MCP, direct calls, RPC, remote control or anything else. Two drivers are built from the start
(in-process calls and MCP), to prove the interface stays neutral. clewkit owns the scenario data, ranking,
planning and scoring. A driver must:

- execute a step (or an adapted step), and
- report the UI's current observed state: visible and collapsed widgets, pins, selection and relevant data, so
  clewkit can check *requires*, respect pins and measure drift.

## Headless scenario tests

`clew.testing.discover_scenario_tests` loads a scenario directory and yields one test per
plain scenario or Examples row. IDs use the relative file stem, with `-example-0` for the
first outline row. Pass `pattern=` to filter by stem. Supply a fresh app driver for each case
and assert the replay report. The testing API uses the same loader and fact checks as replay.

With pytest, parametrize a test with the discovered cases and use their IDs for selection:

```python
from pathlib import Path

import pytest

from clew.testing import ScenarioTest, discover_scenario_tests

cases = discover_scenario_tests(Path(__file__).resolve().parents[1] / "scenarios")

@pytest.mark.parametrize("case", cases, ids=[case.id for case in cases])
def test_scenario(case: ScenarioTest) -> None:
    """Replay each example against a fresh application state."""
    driver = make_driver(case)  # App fixture for the scenario's initial state.
    report = case.replay(driver)
    assert report.ok, str(report)
```

With built-in unittest discovery, expose a `load_tests` hook in a `test_*.py` module:

```python
import unittest

from clew.testing import unittest_suite

def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    tests.addTests(unittest_suite(cases, lambda case: case.replay(make_driver(case))))
    return tests
```

With the sibling `host` repository checked out, list the available examples from ClewKit
in an environment without Qt:

```powershell
uv run --isolated --no-default-groups --with pytest pytest --collect-only -q tests/test_host_scenarios.py
```

Omit `--collect-only -q` to test the whole host library, or run one case using one of
the listed IDs. This integration test delegates to the host's own `scenario_tests/` suite,
which also supports running directly from the host with built-in unittest.

## Agentic CI (local only)

### Grading a run

An evaluation case can specify its expected route with `Then path` and optionally add
`end-open`, `end-collapsed`, `end-hidden`, or `end-fact` requirements. For example,
`And end-open notes` requires the notes panel to be expanded, and
`And end-fact selected(file=*)` requires a selected file. When a case has no end
requirements, its grade uses the route threshold alone.

Use `clew evaluate --guidance` with one or more of `intent`, `intent-outcome`,
`intent-steps-outcome`, `action`, `explanation`, and `action-explanation`. The last three include the
request, steps, and configured outcome, and add the chosen targets and tips. Use
`--case "Case name"` to select one case. The numbered `--levels` remain available for older
evaluation runs.

An app's evaluator can return an `AgentRun` with the actual step path, starting and final
observations, and the observations after individual UI actions. With `--min-route-score`,
clewkit checks the path in order, penalizes actions on unrelated widgets, and checks the
configured end requirements. The JSON includes the route score, whether the end was reached
(or `null` for cases without one), and the final pass/fail result. Use
`clew grade cases.feature agent.json --min-route-score 0.8 --output graded.json` to grade a saved
record again without starting an agent or the host app.

### Threshold tests

`clew thresholds FILE` is the one tool for testing ranking settings, models and system prompts.
Hosts supply a YAML file and a `ThresholdHost` adapter. Extend `clew.thresholds` when something is
missing. Do not add a private script to a host. Live runs (`--live`) are local. They save each AI
answer to a file the host commits. Hosted CI replays that file with no AI and checks `limits`.
See [the evaluation guide](docs/evaluation.md).

### Ranking experiments

- **Information ladder:** run the same task giving the agent progressively more:
  1. intent only
  2. intent + expected output
  3. steps without action and explanation tips
  4. steps with action and explanation tips
  5. everything (tips, explanations, widget layouts)
- **Deviation score:** edit distance between the agent's step-ID sequence and the expected one. It's exact and free.
  Use an AI judge only for AI-generated steps.
- **Resume tests:** change screens mid-plan and check that the plan recovers sensibly.
- **Weight tuning:** save each factor's rankings to disk (a CI-only cache, never shipped or run in the user
  runtime). Sweep weight combinations over the cache with no new AI calls. Grade each step as if the earlier steps
  went the expected way. Then run full end-to-end agent tests on only the best few weight sets.
- **Hold-out set:** keep some test cases out of tuning so the weights don't just memorize the tests.
- Run several repeats per test, because AI runs vary.
- Graph results with matplotlib, which is opt-in (`clewkit[ci]`); JSON is always written. Use promptfoo for system-prompt variants.

## Observability (OpenTelemetry)

clewkit emits OpenTelemetry traces through `clew.telemetry`. The package depends only on
`opentelemetry-api`, so with no SDK installed every call is a no-op. The host owns the SDK and
exporter. For clewkit's own entry points (`clew` and `python -m clew.mcp_server`), set
`OTEL_EXPORTER_OTLP_ENDPOINT` and install `clewkit[otel]`; `configure_from_env()` does the rest.

**Helpers** (use these, never call the OpenTelemetry API directly):
- `span(name, **attrs)` is a context manager and `@traced(name)` is the decorator form. Use
  `annotate(**attrs)` to add attributes to the current span.
- `state_change(what, before, after)` records a state change as a `clew.state.change` span event
  and a log line on the `clew.state` logger. It ignores a change from a value to itself.
- `extract_context(carrier)` makes spans in the block children of a trace sent from another
  process (W3C `traceparent` in an MCP request's `_meta`).

**Naming:** spans are `clew.<area>.<action>` (`clew.load.feature`, `clew.tracker.tick`). MCP tool
calls follow the MCP convention, `tools/call <tool>`, with `mcp.method.name`, `gen_ai.tool.name` and
`gen_ai.operation.name`. Attribute keywords use `_` for `.` (`clew_path=...` sets `clew.path`).

**A span is required for:**
1. **Anything linked to a user's intent.** Each request, chat turn (continue, pause, resume, revise, new
   plan, abandon), answer to a question, user action on the bridge, MCP or agent tool call, and
   each plan, tick and step execution that follows from one. If a person or an agent asked for it,
   it gets a span, and the work it triggers nests under it.
2. **Every I/O operation.** Reading or writing a file or directory (scenarios, sidecars, index
   artifacts, configs, results JSON), walking a directory, parsing what was read, loading or running
   a model, network and HTTP calls, and driver `execute` / `observe` calls. Put the span around the
   I/O and the parse together when they are one step, as `clew.load.feature` does.
3. **Every plugin call.** `Itemizer`, `Judge`, `TurnClassifier`, `GapFiller`, drivers and local LLM
   backends. These are slow and can fail, so each gets its own span.
4. **Every state change.** Plan status and open question, step progress, the active plan or planner,
   drafts, files written, pins, and anything else that changes while clewkit runs. Call
   `state_change` at the point of change (or centrally, as `TrackerState` does for `status` and
   `question`), inside the span that caused it. Do not log only the end state.

**This list is not exhaustive.** Add a span whenever one would help someone diagnose a run: work
that is slow, can fail, crosses a boundary, or whose cause or timing a person may ask about later.
When unsure, add the span; an unused span costs nothing without an SDK.

**Rules:**
- Spans nest. Open a span inside the one that caused the work. Do not start a new trace.
- Exceptions propagate through `span`, which records them and marks the span as an error. Do not
  swallow an error without recording why on the span.
- Attributes are small values: ids, counts, paths, names. Text is cut at 200 characters. Never put
  secrets, API keys or whole scenario files in attributes. A user's request text is allowed, since
  intent is what these traces are for.
- Public hooks, tools and new I/O added later must come with their span in the same change, and a
  test in `tests/test_telemetry.py` (use its in-memory exporter) for any new span name that people
  will rely on.

## Changing `tach.toml`

Put a comment immediately above each `[[interfaces]]` section explaining what
the module provides to consumers. Keep it current when changing the section.

`tach.toml` lists clewkit's public API for its consumer, the host. Whenever you change it, run both checks
from the clewkit root before finishing:

```powershell
privata
deadcode src --tach-config tach.toml
```

Only skip them when a person explicitly says so, for example "it's okay to skip the linters". Say in your
reply that you skipped them.

## Later / maybe

- **Optional `render_state(state) -> text` plugin hook.** If an app provides it, CI failure reports show expected
  vs actual screen sketches side by side. If not, the report falls back to a plain list comparison ("expected
  visible: A, B, C / actual: A, C, D"). clewkit never draws widgets itself, because it doesn't know any app's
  layout. Sketches are for people and AI context only. Checking always compares state data, never ASCII.

## Non-goals

- Auto-saving emergent or synthesized scenarios.
- Moving the user's widgets without asking, or ever changing pinned ones.
- Dictating how steps are traversed.

## Build plan

See [PLAN.md](PLAN.md).
