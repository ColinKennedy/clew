![Clew • A green path winds through a maze and underlines Clew](https://raw.githubusercontent.com/ColinKennedy/clew/master/docs/images/maze.svg)

# Clew

Clew is a Python library for AI-driven UIs. Generating an interface on
demand is flexible, but it comes with a few problems.

- Rebuilding the UI for every request can be slow and expensive.
- Designers can’t predict exactly what users will see.
- When each run looks different, it’s hard to spot UX regressions.
- Users can lose their place or accidentally repeat an action.

## How Clew helps

Designers describe a workflow once in plain sentences. That’s a **scenario**.
They define the interactions and visual cues. Developers connect them to
the app’s controls, data and permissions.

Ask “Open the budget and share the latest version,” and Clew can combine
steps from several scenarios into one plan. It can match familiar requests
locally without a model call, [save your place](https://github.com/ColinKennedy/clew/blob/master/docs/storage.md) and
[ask before sharing twice](https://github.com/ColinKennedy/clew/blob/master/docs/getting_started.md#ask-before-repeating-an-action).

You can **view the plan and step through it in your live, interactive app**
with mocked or real data. [Walk through each step](https://github.com/ColinKennedy/clew/blob/master/docs/playback.md) to
see which controls light up, try the interactions and check what changes
on screen.

Reuse those same scenarios as [automated tests](https://github.com/ColinKennedy/clew/blob/master/docs/testing.md) in CI
with pytest or unittest. [Review UI changes](https://github.com/ColinKennedy/clew/blob/master/docs/getting_started.md#check-a-scenario-edit)
and [test AI agents](https://github.com/ColinKennedy/clew/blob/master/docs/evaluation.md) against the expected steps.
Reports show where agents went off course and how often they finished.
The [authoring tutor](https://github.com/ColinKennedy/clew/blob/master/docs/evaluation.md#refine-a-scenario-library) helps
you improve scenarios and compare results.

## How it works

Write a Gherkin file describing the steps and a YAML file identifying the
controls. Follow the [adopter guide](https://github.com/ColinKennedy/clew/blob/master/docs/README.md)
to connect them to your app.

<details>
<summary>Example · Open a file</summary>

**`open_file.feature`**

```gherkin
# __version__: 1.0.0
Feature: File browser
  Scenario Outline: Open a file
    # step: pick-file
    # example: open <file>
    When the user opens file "<file>" in the file list
    Then file "<file>" is selected

    Examples:
      | file   |
      | Budget |
```

**`open_file.layout.yaml`**

```yaml
__version__: "1.0.0"
feature: open_file.feature
scenario: Open a file
widgets:
  file_list: python:myapp.widgets.FileList
  # For QML, use this instead:
  # file_list: qml:src/FileList.qml#file_list
start: [file_list]
steps:
  pick-file:
    action: file_list/row[<file>]
```

Each row in `Examples` is a test case. The `file` column supplies a value
for `<file>`, so this case selects `file_list/row[Budget]` and checks that
`Budget` is selected. At runtime, your app can supply any valid file ID.

</details>

[Run the demo](https://github.com/ColinKennedy/clew#try-a-workflow-in-your-browser) · [Add Clew to your app](https://github.com/ColinKennedy/clew/blob/master/docs/README.md) · [See the benchmarks](https://github.com/ColinKennedy/clew#what-does-clew-save)

## How Clew adapts to the user

> Open the latest budget, compare it with last month’s, highlight the
> biggest changes and share the summary with the team.

Clew turns that request into a **plan** made up of **steps**. Your app
can display the plan with a **Next** button to guide you through it one
step at a time. Or just keep using the app as usual. As your app
[reports what changed](https://github.com/ColinKennedy/clew/blob/master/docs/progress.md#follow-work-done-outside-the-plan),
Clew automatically checks off the steps it can verify.

You can rearrange panels, revisit earlier steps or [pause the plan](https://github.com/ColinKennedy/clew/blob/master/docs/progress.md#pause-and-resume)
at any time. When you resume, Clew checks what’s on screen and adapts the next
step to your current layout, respecting pinned controls.

If three groups match “the team,” Clew can tell your app what’s missing
through the [`GapFiller` API](https://github.com/ColinKennedy/clew/blob/master/src/clew/plugins.py). Your app can use its
own picker or ask an AI assistant to create one with A2UI. Clew checks
your selection before continuing.

## What does Clew save?

In a [QML-test benchmark](https://github.com/ColinKennedy/clewkit/pull/58),
the user made three selections in a row to find the latest version of an item.

| Three selections | Time until chat control returned | Total model tokens |
|---|---:|---:|
| Full session generating A2UI JSON | 19.7–32.8 s | 626k–684k |
| Fastest A2UI setup, slim prompt and app-built UI | 4.3–6.1 s | 13k–14k |
| Clew using local scenarios | **0.6 s** | **0** |

These are ranges of medians across three models, with three attempts per
A2UI setup and model on one machine. Clew made no model call for these
selections. The [full results and method](https://github.com/ColinKennedy/clew/blob/master/BENCHMARKS.md#1c-optimized-a2ui-by-model)
also cover a fourth request to generate a list. Token counts show usage.
Actual charges depend on pricing and caching.

We also compared direct Python calls with a [YAML driver prototype](https://github.com/ColinKennedy/clew/blob/master/benchmarks/drivers/yaml-driver.md).
Python was faster in both apps. Both approaches saved model turns when
Clew ran two steps in one call.

## Try a workflow in your browser

Use Python 3.11 or newer, Git and [uv](https://docs.astral.sh/uv/).
From a terminal, run

```sh
git clone https://github.com/ColinKennedy/clewkit.git
cd clewkit
uv run --locked --no-default-groups python web/demo/serve.py
```

Open the URL printed in your terminal. Choose **Open a file**, click
**Start**, then use **Next** and **Previous** to see which control Clew
highlights at each step. The [demo](https://github.com/ColinKennedy/clew/blob/master/web/demo/serve.py) simulates the
actions in memory. Stop it with Ctrl+C.

## Add it to your app

Start with the **[adopter guide](https://github.com/ColinKennedy/clew/blob/master/docs/README.md)**. Its first example selects
a row, checks the result, then proves a pinned list stays unchanged. Then add
[chat and MCP](https://github.com/ColinKennedy/clew/blob/master/docs/chat.md) or [saved sessions](https://github.com/ColinKennedy/clew/blob/master/docs/storage.md).

From a uv project beside this checkout, run `uv add --editable ../clewkit`.
The package name is `clewkit`. Import it as `clew`. Local replay and
keyword planning work offline after installation. No model, GPU or hosted
service is required.

Clew fits apps where you can name controls, run actions and read back
their effects. Your app supplies those connections and controls permissions.
If all you need is a fixed walkthrough, stop after the replay example.

[Plan from a request](https://github.com/ColinKennedy/clew/blob/master/docs/planning.md) · [Test scenarios](https://github.com/ColinKennedy/clew/blob/master/docs/testing.md) ·
[Offline setup](https://github.com/ColinKennedy/clew/blob/master/docs/offline.md) · [Design and evidence](https://github.com/ColinKennedy/clew/blob/master/docs/design/README.md)
