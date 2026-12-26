# Getting started with ClewKit

ClewKit plans and checks paths through a UI using scenarios that people write.
Your app does the clicking and reports what it sees. ClewKit decides what
should happen next and checks that it did. This page is the map. Each section
says what to do and links to the page with the full steps.

## What you need

- Python 3.11 or newer and the `clewkit` package (imported as `clew`). In a
  uv project next to the checkout: `uv add --editable ../clewkit`.
- An app that can select things and report its state. Any toolkit works.
- No internet connection and no model files. The few optional features that
  need a model are listed in [Run without internet](offline.md).

## The pieces

| Piece | Who writes it | What it is |
|---|---|---|
| **Feature** (`.feature`) | a person | Gherkin: the task in plain words, with `When`, `Then` and `Examples` |
| **Layout** (`.layout.yaml`) | a person | Beside each feature. Names the widgets each step acts on, looks at, shows or hides |
| **Catalog** (`ui_catalog.yaml`) | the host | The widget ids and element names that exist |
| **Driver** | the host | Two methods: `execute(step)` acts, `observe()` reports the live UI |
| **Pins** | the user | Locks that stop automation moving or changing a widget |

ClewKit reads features, layouts and the catalog. It never draws UI. Your
driver turns widget ids into real controls, which is why the catalog and a
registry of default placements are part of adopting it. See
[Widgets and the catalog](widgets.md). The [glossary](../GLOSSARY.md) defines
every term.

## The path, in order

1. **Write one scenario and run it.** Create a feature and a layout file, write
   a driver, then `replay` the scenario and check the result. This needs no
   search index, agent or UI toolkit. Follow the
   [first lesson](README.md).
2. **Define your widgets.** Add the catalog, a registry with a default spot
   for each id, and hook ids to your real controls. Follow
   [Widgets and the catalog](widgets.md).
3. **Test every example.** Lint scenarios against the catalog and replay each
   `Examples` row in your normal test run. Follow
   [Scenario tests](testing.md).
4. **Let a request choose the workflow.** [Write alternative phrases](planning.md#write-alternative-phrases)
   for the same action. Test that “pull up sh0040” opens the right shot
   and “delete sh0040” leaves the screen alone. Follow [Planning and chat](planning.md)
   to build the index and handle gaps.
5. **Guide the user.** Add Next, Previous and autoplay
   ([Playback](playback.md)), then highlight controls in Qt or a browser
   ([overlays](overlays.md)).
6. **Measure and tune.** Compare agents, routes and ranking weights on recorded
   runs. Follow [Agent evaluation](evaluation.md).

You can stop after step 1 for a fixed workflow. Each later step is separate.

## Check that your install works

This script lists the scenarios in your `scenarios` folder with their steps
and the widgets visible after each one. It uses the files from the
[first lesson](README.md), so run those steps first. Then run
`uv run python list_scenarios.py`.

```python list_scenarios.py
from clew import load_library

library = load_library("scenarios")
for key, scenario in library.items():
    print(key, "-", scenario.name)
    for step, screen in zip(scenario.steps, scenario.screens()[1:], strict=True):
        target = step.action_target or step.explanation_target
        print("  ", step.id, "->", target, sorted(screen.visible))
```

Expected output for the first lesson:

    open_shot - Open a shot
       pick-shot -> shot_list/row[<shot>] ['shot_list']

A parse problem is reported for every file at once, with the file and line.

## Choose where a scenario appears

Add `@only:picker` above the Gherkin Feature or Scenario to make a walkthrough
appear only in the scenario picker. Use `@hide:search,agent` to keep it out of
search and agent test discovery while allowing other features to discover it.
Use one visibility tag per scenario file, either on the Feature or the
Scenario. Untagged scenarios are visible everywhere.

| Name | Where the scenario is discoverable |
| --- | --- |
| `search` | Keyword search, the vector index and alternate request phrases |
| `fill` | Curated steps that repair missing requirements in plans |
| `guide` | The task list in the planning prompt |
| `picker` | The playback scenario list and downstream scenario widgets |
| `test` | Pytest and unittest scenario replays |
| `agent` | Agent test discovery |
| `x-<name>` | A feature defined by the host, such as `x-docs` |
| `all` | All features. Use `@hide:all` for a draft |

Tag an individual Examples table with `test` or `agent` to narrow discovery
for its rows within the scenario's existing visibility. Explicitly loading a
scenario by name still works. Lint and comparison can inspect every scenario.
If a prebuilt index is missing a scenario you just made searchable, rebuild
it with `clew index`.

## Ask before repeating an action

Consider what a second execution would do. Posting to a third-party
service, submitting an asynchronous job or starting a subprocess that
publishes files can duplicate work. Protect the step that starts it.
A read-only lookup, status check or wait can run again safely.

For steps that can create duplicate work, put `# repeatable: false`
under the step anchor before the Gherkin lines. Use schema `1.1.0` on
both files so earlier readers reject the pair instead of silently
ignoring the protection. Ordinary `1.0.0` pairs still load.

```gherkin protected/render.feature
# __version__: 1.1.0
Feature: Render a shot
  Scenario Outline: Submit a render
    # step: submit
    # repeatable: false
    # repeat-message: Another render for <shot> could duplicate the job.
    # repeat-confirm: Submit another job
    # repeat-confirm-tip: Submit a new render for <shot> and leave the previous job intact.
    Given shot "<shot>" is selected
    When the user clicks Submit Render

    Examples:
      | shot   |
      | sh0010 |
```

```yaml protected/render.layout.yaml
__version__: "1.1.0"
start: [render_panel]
steps:
  submit:
    action: render_panel/submit
```

Omitting `repeatable` or setting it to `true` preserves ordinary replay.
Use lowercase `true` or `false`. On a protected action, supply the warning
and literal confirmation label together. Use `# repeat-confirm-tip:` to
explain what one more execution through the host driver does. The warning
and tooltip can use input placeholders. Keep ordinary tips in the action's
doc string.

ClewKit supplies the tooltips for **Keep paused** and **Review step**.
The confirmation button uses the authored tooltip as its accessible
description too. Without a tooltip, it explains that the action can run
once more.

![QML-test shows a completed review and the tooltip for submitting another job](images/repeat-help.png)

Run `clew lint --strict protected` to require all three lines on every
protected step for that invocation. Plain `clew lint` accepts the generic
prompt or a warning and label without a tooltip. Both modes reject incomplete
pairs, unknown input placeholders
and wording on an unprotected step. Run either command on a directory
or on either file of a pair. `--allow-legacy` permits unversioned older
scenarios but cannot waive the version required for a protected step.

### Declare a generated result

For an ID assigned by the application, the host can register
`vocabulary.define('render job "{id}" is created', "created(job={id})", outputs=("job",))`.
The output name identifies a **fact argument**. A result line such as
`Then render job "<ticket>" is created` now produces `<ticket>`.
Only later steps can consume that slot, for example in
`monitor/row[<ticket>]`. Keep generated slots out of Examples. Define
each output once and use schema `1.1.0` on both files. Supply the host
vocabulary to lint with `--vocabulary MODULE:ATTR` and use the same
vocabulary when loading and writing. The host must also provide verified
results. Naming an output alone cannot establish which job ran.

## Everyday commands

| Command | Use it to |
|---|---|
| `clew lint scenarios --catalog ui_catalog.yaml` | Check anchors, sidecars, widget ids and slots |
| `clew lint --strict scenarios` | Require authored wording on protected actions |
| `clew audit-duplicates scenarios extra/example.feature` | Print an AI review prompt for near-duplicate wording across the listed files and folders |
| `clew index` | Build the search index for planning ([Planning](planning.md)). ⚠ It no longer adds a model by default, see below. |
| `clew evaluate` | Score request fixtures ([Evaluation](evaluation.md)) |
| `clew sweep`, `clew plot` | Re-rank cached traces and draw charts |
| `uv run pytest tests/test_docs.py` | Check that every example in these docs still runs |

Run `clew --help` for the full list and each command's options.

> ⚠ **`clew index` changed.** It used to download an English model and add
> meaning search. Now it uses no model unless you ask for one. If your scenarios
> have no example phrases, English requests can match differently. To get the
> old behavior back, add `--model BAAI/bge-small-en-v1.5 --download`.
> [Details and test results](offline.md#upgrading--clew-index-no-longer-adds-a-model).

## Rules that matter in any host

- **Observe, never assume.** `observe()` must read the live UI. ClewKit
  trusts it to confirm a step worked.
- **Honor pins.** A pinned widget must not be moved or changed by anything
  automated, even in direct replay. The first lesson shows the check.
- **Never force the user's layout.** ClewKit scores how close a step's widgets
  are to what is on screen. It does not require a match.
- **AI fills gaps, not routes.** Steps an AI makes are low-confidence and are
  never saved as scenarios.

## When something goes wrong

| You see | Check |
|---|---|
| Lint says a widget or element is unknown | The id or element is missing from the catalog, or is misspelled |
| `replay` reports a problem for a step | Read `report.problems`. Usually `execute` did not change what `observe` reports |
| A step is refused as pinned | A pin covers that widget. Show the user and let them unpin |
| A request finds no route | See *uncovered requests* in [Planning and chat](planning.md) |
