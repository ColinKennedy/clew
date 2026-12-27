![Clew • A green path winds through a maze and underlines Clew](docs/images/maze.svg)

# Clew

Clew is a Python library for AI-driven UIs. Generating an interface on
demand is flexible, but it comes with a few problems.

- Rebuilding the UI for every request can be slow and expensive.
- Designers can’t predict exactly what users will see.
- When each run looks different, it’s hard to spot UX regressions.
- Users can lose their place or accidentally repeat an action.

## How Clew helps

Designers describe a workflow once in plain sentences. That’s a **scenario**.
You can [step through it visually](docs/playback.md) in your running app
with mock or real data.

Ask “Open the budget and share the latest version,” and Clew can combine
steps from several scenarios into one plan. It can match familiar requests
locally without a model call. It can also [save your place](docs/README.md#host-integration-checklist)
and [ask before sharing twice](docs/getting_started.md#ask-before-repeating-an-action).

Run the same scenarios as [automated tests](docs/testing.md) with pytest or unittest
in CI. Use them to [review UI changes](docs/getting_started.md#check-a-scenario-edit)
and [test AI agents](docs/evaluation.md). Reports show where agents went
off course and how often they finished the task. The
[authoring tutor](docs/evaluation.md#refine-a-scenario-library) helps you
improve scenarios and compare results.

## How it works

Write a Gherkin file describing the steps and a YAML file identifying the
controls. Follow the [adopter guide](docs/README.md)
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
start: [file_list]
steps:
  pick-file:
    action: file_list/row[<file>]
```

Each row in `Examples` is a test case. The `file` column supplies a value
for `<file>`, so this case selects `file_list/row[Budget]` and checks that
`Budget` is selected. At runtime, your app can supply any valid file ID.

Here, `start` means the file list is already visible. If your app resolves
`file_list` directly, that ID is enough. To let Clew check the widget
definition, add a top-level `widgets` map to the layout with your own path.

```yaml
widgets:
  file_list: python:myapp.widgets.FileList
  # For QML, use this instead:
  # file_list: qml:src/FileList.qml#file_list
```

</details>

[Run the demo](#try-a-workflow-in-your-browser) · [Add Clew to your app](docs/README.md) · [See the benchmarks](#what-does-clew-save)

## How Clew works alongside A2UI

Designers decide how a workflow looks and feels. Developers connect it
to real controls, data and permissions. AI can use tools like A2UI to
create an interface for the parts nobody anticipated.

Suppose you open the budget yourself while the plan is active. When your
app [reports the change](docs/README.md#follow-work-done-outside-the-plan),
Clew can check off that step automatically, even if you never clicked
**Next**. You can use any layout and take a detour at any time. A detour
pauses tracking. When you resume, Clew checks what’s on screen and adapts
the next step to your layout, respecting pinned controls.

Say you ask to share the budget with “the team,” but three groups match.
Clew can report the missing recipient selection to your app through the
[`GapFiller` API](src/clew/plugins.py). Your AI assistant could use A2UI
to show a group picker. You choose the recipients, and Clew checks the
selection before continuing.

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
selections. The [full results and method](BENCHMARKS.md#1c-optimized-a2ui-by-model)
also cover a fourth request to generate a list. Token counts show usage.
Actual charges depend on pricing and caching.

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
highlights at each step. The [demo](web/demo/serve.py) simulates the
actions in memory. Stop it with Ctrl+C.

## Add it to your app

Start with the **[adopter guide](docs/README.md)**. Its first example selects
a row, checks the result, then proves a pinned list stays unchanged. The
same guide connects that action to chat, MCP and saved sessions.

From a uv project beside this checkout, run `uv add --editable ../clewkit`.
The package name is `clewkit`. Import it as `clew`. Local replay and
keyword planning work offline after installation. No model, GPU or hosted
service is required.

Clew fits apps where you can name controls, run actions and read back
their effects. Your app supplies those connections and controls permissions.
If all you need is a fixed walkthrough, stop after the replay example.

[Plan from a request](docs/planning.md) · [Test scenarios](docs/testing.md) ·
[Offline setup](docs/offline.md) · [Design and evidence](docs/design/README.md)
