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

## Everyday commands

| Command | Use it to |
|---|---|
| `clew lint scenarios --catalog ui_catalog.yaml` | Check anchors, sidecars, widget ids and slots |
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
