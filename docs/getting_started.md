# Author and check scenarios

[Start with the adopter guide](README.md) for installation, the file picker
and the driver. Use this page when editing a feature and its layout together.

## The pieces

| Piece | Who writes it | What it is |
|---|---|---|
| **Feature** (`.feature`) | a person | Gherkin: the task in plain words, with `When`, `Then` and `Examples` |
| **Layout** (`.layout.yaml`) | a person | Beside each feature. Names the widgets each step acts on, looks at, shows or hides |
| **Catalog** (`ui_catalog.yaml`) | the host | The widget ids and element names that exist |
| **Driver** | the host | Two methods: `execute(step)` acts, `observe()` reports the live UI |
| **Pins** | the user | Locks that stop automation moving or changing a widget |

## Inspect the loaded steps

Run `uv run python list_scenarios.py` in the file picker project to check
the step IDs, targets and visible widgets.

```python list_scenarios.py
"""Print each scenario's steps, targets and visible widgets."""

from clew import load_library

library = load_library("scenarios")
for key, scenario in library.items():
    print(key, "-", scenario.name)
    for step, screen in zip(scenario.steps, scenario.screens()[1:], strict=True):
        target = step.action_target or step.explanation_target
        print("  ", step.id, "->", target, sorted(screen.visible))
```

Expected output for the first lesson:

    open_file - Open a file
       pick-file -> file_list/row[<file>] ['file_list']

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

```gherkin protected/export.feature
# __version__: 1.1.0
Feature: Export a file
  Scenario Outline: Submit an export
    # step: submit
    # repeatable: false
    # repeat-message: Another export for <file> could duplicate the job.
    # repeat-confirm: Submit another job
    # repeat-confirm-tip: Submit a new export for <file> and leave the previous job intact.
    Given file "<file>" is selected
    When the user clicks Submit Export

    Examples:
      | file   |
      | doc010 |
```

```yaml protected/export.layout.yaml
__version__: "1.1.0"
start: [export_panel]
steps:
  submit:
    action: export_panel/submit
```

Omitting `repeatable` or setting it to `true` preserves ordinary replay.
Use lowercase `true` or `false`. On a protected action, supply the warning
and literal confirmation label together. Use `# repeat-confirm-tip:` to
explain what one more execution through the host driver does. The warning
and tooltip can use input placeholders. Keep ordinary tips in the action's
doc string.

Clew supplies the tooltips for **Keep paused** and **Review step**.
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
`vocabulary.define('export job "{id}" is created', "created(job={id})", outputs=("job",))`.
The output name identifies a **fact argument**. A result line such as
`Then export job "<ticket>" is created` now produces `<ticket>`.
Only later steps can consume that slot, for example in
`monitor/row[<ticket>]`. Keep generated slots out of Examples. Define
each output once and use schema `1.1.0` on both files. Supply the host
vocabulary to lint with `--vocabulary MODULE:ATTR` and use the same
vocabulary when loading and writing. The host must also provide verified
results. Naming an output alone cannot establish which job ran.

## Check a scenario edit

Run `clew compare original/scenarios edited/scenarios` with two directories.
Use `--vocabulary MODULE:ATTR` if both versions need a custom fact vocabulary.
The JSON report lists added and removed scenarios and shows old and new
values for changed fields. For example, changing the play button can affect
the action target even if the words people search for stay the same.

Exit code 0 means the loaded inputs match, 1 means they differ and 2 means
the comparison failed. Ordinary comments are ignored. The command reads
the files without running the app or calling a model. Replay changed steps
to check what happens on screen.

## Everyday commands

| Command | Use it to |
|---|---|
| `clew lint scenarios --catalog ui_catalog.yaml` | Check anchors, sidecars, widget ids and slots |
| `clew lint --strict scenarios` | Require authored wording on protected actions |
| `clew audit-duplicates scenarios extra/example.feature` | Print an AI review prompt for near-duplicate wording across the listed files and folders |
| `clew index` | Build a local keyword index for [planning](planning.md#build-the-index). [Meaning search](offline.md) is optional. |
| `clew evaluate` | Score request fixtures ([Evaluation](evaluation.md)) |
| `clew sweep`, `clew plot` | Re-rank cached traces and draw charts |
| `uv run pytest tests/test_docs.py` | Check that every example in these docs still runs |

## When something goes wrong

| You see | Check |
|---|---|
| Lint says a widget or element is unknown | The id or element is missing from the catalog, or is misspelled |
| `replay` reports a problem for a step | Read `report.problems`. Usually `execute` did not change what `observe` reports |
| A step is refused as pinned | A pin covers that widget. Show the user and let them unpin |
| A request finds no route | [Check the handoff and the record ID](planning.md#let-the-host-interpret-an-uncertain-request) |
