![Clew • A green path winds through a maze and underlines Clew](docs/images/maze.svg)

# Clew

Clew is a Python library for AI-driven UIs. Generating an interface on
demand is flexible, but it comes with a few problems.

- Rebuilding the UI for every request can be slow and expensive.
- Designers can’t predict exactly what users will see.
- When each run looks different, it’s hard to spot UX regressions.
- Users can lose their place or accidentally repeat an action.

With Clew, you write common workflows once as **scenarios**. For “Open
the budget and show me the latest version,” you choose which file list
opens, which row gets selected and which controls to highlight.
Clew can run those steps locally and let AI handle unfamiliar requests.

You can [review changes](docs/getting_started.md#check-a-scenario-edit)
and [replay scenarios in CI](docs/testing.md) to catch a click that
opens the wrong file. With [saved progress](docs/README.md#host-integration-checklist),
users can return to the budget and [confirm before sharing it again](docs/getting_started.md#ask-before-repeating-an-action).

[Run the demo](#try-a-workflow-in-your-browser) · [Add Clew to your app](docs/README.md) · [See the benchmarks](#what-does-it-save)

## What does it save?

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
