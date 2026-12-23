# Refining scenario files with evaluation feedback

A consumer can sweep ranking weights but has no equivalent workflow for
testing changes to the scenario files. For example, a request to “get its
latest version” can stop before ranking. An author might try adding a
`# example:` phrase, then check whether the traversal opens the right
version and whether other requests still behave as expected.

[Scenario comparison](scenario-edits.md) reports changes to loaded
scenarios. The [evaluation matrix](../evaluation.md#compare-selected-axes)
compares ranking settings, prompts and agents using a supplied case set.
The refinement loop connects those capabilities by evaluating isolated
versions of the scenario library against the same cases.

## Editing and validation

The agent can change any part of the scenario library. It can add wording
examples, rewrite steps or tags, change layout and chunks, add scenario
pairs, or consolidate redundant scenarios. ClewKit supplies a system
prompt with authoring guidance and returns the weakest cases and their
diagnostics to the agent after each iteration.

Use the [draft system prompt](scenario-refinement-prompt.md) as the shared
authoring tutor. The CLI passes it to the selected authoring agent. On MCP,
the first response of each refinement session includes a `clewkit-tutor`
payload before accepting edits. The full-loop tool supplies the same
instructions to its authoring agent before its first proposal. Expose the
tutor on demand so a harness can read it again. Include the supported
schema version and available host vocabulary, target catalog, and
scenario roots alongside the shared instructions. Include the host's
widget-to-surface mapping so the agent can author equivalent routes for
the user's preferred surface and test them via `ui_preferences`.

The tutor follows [PR #8](https://github.com/ColinKennedy/clewkit/pull/8)
for discovery tags. Visibility can preserve a walkthrough in the picker
or a fixture in replay tests while excluding it from unrelated consumers.
Record changes in discovery by consumer and keep the original case set
when comparing candidates. A case disappearing from discovery is a
coverage change.

Use the existing `clew lint` and the same pair validation as the loader.
ClewKit already uses Cucumber's open-source
[`gherkin-official`](https://github.com/cucumber/gherkin) parser for Gherkin
syntax. ClewKit's lint checks cover the matching sidecar and the
relationships between the files. A second Gherkin linter would duplicate
syntax parsing and still leave those checks to ClewKit.

Require one schema declaration in each file, starting at `1.0.0`.
Use `# __version__: 1.0.0` as a file-level Gherkin comment and
`__version__: "1.0.0"` as a top-level sidecar key. The shared validator
must report missing, duplicate, mismatched, and unsupported declarations
with the file and line where available. Migrate the existing optional
sidecar `version: 1` and unversioned pairs to explicit declarations before
enabling required-version validation in the loader. Update authoring
templates and examples to generate both declarations.

Lint is a gate on every edit. Discover scenario roots with the normal
loader at startup and validate the baseline. During refinement, lint only
the affected pairs by path, including additions, renames and deletions.
Use the candidate's change list and scenario inventory to find those
pairs without another repository traversal. If shared validation inputs
change, revalidate the affected dependents. Preserve file and line
diagnostics and send them back for repair before running evaluation.
Keep lint local and static. It needs no host launch, model call, or
index rebuild. Measure full discovery separately from edit-time lint,
including timings for one changed pair in a large multi-root fixture.

## Evaluation and review

Compare a baseline and each candidate on the same requests, starting
states and grading criteria. Report changes by case in routes, verified
outcomes and unsupported actions.
When step IDs change, keep the original expected outcomes and record
explicit route correspondences for review. Hold weights fixed by
default and allow independent and combined scenario and weight trials.

Each run saves the exact discovered `.feature` and `.layout.yaml` files
it used, including unchanged files, alongside resolved settings,
validation diagnostics, results and changes from the previous run.
Applying a selected run is explicit and includes approved file removals
as well as additions and edits.

The CLI invokes a caller-selected agent command. Opt-in MCP exposes
operations for a harness to submit edits, evaluate a candidate and read
results, plus a single call to run the full loop. Both entry points use
the same validation, evaluation and artifact format. Document the opt-in
configuration and include offline tests for lint, snapshots, iteration
feedback and apply.

Freeze replay-derived cases from the baseline or use explicit request
cases that stay fixed across iterations. Host code can
also branch on step IDs, as the [external-save example](../../examples/external_save/host.py)
does. A syntactically valid rename still needs to pass host replay.

The existing loader, scenario comparison, and external-save tests passed
with `python -m pytest -q tests/test_c1.py tests/test_comparison.py tests/test_external_save_host.py`
(25 passed, 1 skipped because the optional `host/scenarios` checkout was
absent, and 3 subtests passed). The tutor's example parsed with the current
pair validator after omitting the proposed YAML version field. Both version
declarations were checked in the draft. The implementation now requires
them in changed pairs and in `clew lint` unless `--allow-legacy` is
specified. The core loader and baseline setup still accept legacy pairs
to keep existing projects runnable during migration.

The [existing UI preference contract](../planning.md#prefer-a-ui-route)
scores mapped widget IDs from action and look targets. The tutor explains
how to author equivalent routes with host-specific target names and check
both new and revised preferences. Six focused core tests passed
with `python -m pytest -q tests/test_plan_review.py tests/test_batch_matching.py -k "ui_preference or preferred_surface or surface_preferences"`.

## Implementation and measurements

The [refinement tests](../../tests/test_refinement.py) cover a failed lint
followed by a repaired edit, exact bytes in the baseline, loss of agent
discovery, explicit apply, and conflicts with intervening source edits.
The [evaluation guide](../evaluation.md#refine-a-scenario-library) describes
the command protocol and MCP opt-in.

On the same synthetic tree of 300 valid pairs in 300 nested package
folders, full CLI-library lint took a median of 1,527.82 ms over three
repeats. Passing one edited pair by path took 5.66 ms over 25 repeats.
Both timings run in an already-started interpreter and include validation
without a host, index or model. Full lint covers 300 pairs, while the
second measurement covers one pair.

The CLI now accepts a mix of directories and scenario files in one lint
invocation. Refinement accepts either one scenario directory or a list
of directories. The roots remain separate in snapshots and apply routes
each retained, edited, or deleted pair back to its original directory.
ClewKit assigns root labels from the list order and verifies the original
roots and their order before evaluating or applying a saved run.
Separate `report` and `apply` subcommands distinguish reading a run from
writing its changes. The named-root regression test verifies a change in
one directory and a deletion in another.

The per-run evaluator reports are useful for inspecting a single
candidate. The `compare` subcommand and `compare_refinement` MCP tool
write a separate evaluation JSON and use the existing matrix renderer.
The export accepts any number of distinct saved runs without rewriting
their evidence. It preserves each run's tag and each attempt's prompt
condition, so a reader can compare route scores by **Run tag** and
**System prompt**. Previously, native batch tags entered the attempt
identity and changed coverage even when only the batch label differed.
The [CLI and MCP tests](../../tests/test_refinement.py) pair attempts by
case and condition while ignoring the batch tag. A
[three-run MCP test](../../tests/test_refinement_mcp.py) checks that both
prompt conditions survive in every tagged batch.

The matrix alone did not provide the companion agentic report's
repeat-level plots, optional review scatter, or linked timelines.
Promote the [existing companion design](pytest-agentic.md#repeated-claude-runs-and-visual-comparisons)
to a shared renderer for saved attempts. Use it for agentic evaluations
and refinement comparisons, with the original matrix still available
for crossing two axes. Group pass counts and attempt identifiers by the
full evaluator condition so same-numbered repeats from different prompt
variants retain separate evidence.

The companion prototype showed the run-tag plot only when it had at
least two date tags. Refinement batches commonly use ordered text tags,
so the shared renderer shows the plot for any two visible tags. In
Chromium, three text-tagged runs with two prompt conditions retained
their review markers and timelines. Scenario and condition filtering
changed the attempt counts and the enabled marker selected its saved route.

The public guide previously named the threshold dashboard and the
evaluation matrix. The companion dashboard was described in design
history, where readers had no output filename or command to find it.
The [report chooser](../evaluation.md#choose-an-evaluation-report) now
names both dashboards, their inputs and outputs, and where each report
fits alongside the matrix grid.

The report chooser gives a rendering command for saved attempts. Readers
still have to piece together how to measure repeatability across cases or
compare one case across scenario edits. The public guide should link to a
complete command sequence for each workflow and show where to read the
comparison in the dashboard.

The chooser links to the [worked CLI examples](../evaluation.md#worked-agentic-dashboard-examples).
Running those commands with the tutorial's deterministic agent produced a
dashboard with three attempts each for two cases and another with three
attempts each for two versions of one case. The HTML contained the expected
case names and run tags, and `pytest -q tests/test_docs.py` passed all 30 tests.

The attempt table exposed aggregate scores without showing which groups
improved relative to a chosen run or prompt, and inspecting a repeat
required the selector above the table. The table now shows signed
changes against a reference under the same case and guidance. A run
reference holds the evaluator condition fixed, and a condition reference
holds the run tag fixed. Select a row to open an attempt or use its
repeat buttons to open an exact trace.
Chromium verification used tagged review results to check both reference
types, gain and regression badges, and selection by row. A separate
multi-repeat report verified keyboard selection of the second repeat.

The comparison badges compress the units and metric names. For example,
`+100 pp pass` leaves readers guessing whether the pass rate changed by
100 percentage points or whether 100 more attempts passed. Each badge
should explain its meaning on hover and keyboard focus. A comparison
badge should also show the reference and the values on both sides.

The dashboard now explains pass, route and review fulfillment changes
on hover and keyboard focus. A regression highlights the corresponding
metric in the same colors as the badge. Chromium verified matching
colors and comparison text for both reference types. One saved row
showed review fulfillment falling from 0.95 to 0.92 while the route and
pass rate held steady, so the tooltip and highlight point to fulfillment.

The badge labels still differed from the column headings. A reader
looking for `pp pass rate` saw a column called **Passed** with only a
count. The three badges and their columns should share the metric names,
and the pass-rate column should show the percentage used in comparisons.
Only regressions colored their corresponding cells. The same visual link
should apply to gains so a reader can find all changed values in a wide table.

The badges and columns now share **Pass rate**, **Route score**, and
**Review fulfillment**. The pass-rate cell shows both percentage and count.
Chromium checked the three headings, pass rates at zero and 100%, and
matching badge and cell colors for all three gains in a saved report.
Cells with an independent warning still retain their bold text and tooltip.

A local MCP harness can configure a study during an existing connection
through `configure_refinement`. Selecting a study by ID lets a harness
switch projects without restarting the server. The inline configuration
test verifies that connecting and configuring a study requires no
evaluation and that calls to one study do not create artifacts in another.

## Threshold report controls

In the threshold view, the combined setup rows looked like a static
chart. Selecting a row also jumped past the sweep charts to a single
details section at the bottom. The report should make each row's action
visible and show the changed requests immediately below the section
that opened them.

Setup rows now show a **View requests** action and an expanded state.
The same details panel follows the selected row or chart. Chromium
verification covered keyboard activation, switching setup categories,
filtering sweep charts, and a 360-pixel viewport. The threshold test
suite passed all 17 tests.
