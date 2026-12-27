![Clew • A green path winds through a maze and underlines Clew](docs/images/maze.svg)

# Clew

Clew is a Python library for giving an AI assistant repeatable workflows
in your existing UI. **Describe the experience once. Run it from chat, a
button or a test.**

Say an artist asks, “Open shot sh0030 and show me the latest render.”
You want the shot list to select sh0030, the viewer to open the right
version and the review controls to be visible. Write those steps as a
scenario. Your app performs each action and reports what changed. Clew
checks the result before moving on.

[Run the demo](#try-a-workflow-in-your-browser) · [Add Clew to your app](docs/README.md) · [See the benchmarks](#what-does-it-save)

## Why use Clew?

- **Control what people see.** Specify the controls, what to highlight and
  what each step must accomplish. Match several phrasings to the same
  workflow while respecting the user's layout and pinned panels.
- **Catch UX regressions.** Review a [scenario diff](docs/getting_started.md#check-a-scenario-edit)
  when the UI changes. [Replay the examples](docs/testing.md) in CI to
  catch a click that still works but opens the wrong version.
- **Keep the user’s place.** When someone switches tasks during a render,
  check their current screen on return. With [storage and saved views](docs/README.md#host-integration-checklist),
  a reopened chat can restore progress and the relevant controls.
- **Avoid duplicate work.** Mark a submission as [nonrepeatable](docs/getting_started.md#ask-before-repeating-an-action).
  Reuse a verified result when possible. Ask before submitting again.
- **Handle new requests.** Combine steps from different scenarios. If only
  part of a request is covered, the host can ask a question, use app logic
  or delegate the missing part to AI.

## What does it save?

A2UI gives an assistant flexibility to build a new interface. For familiar
tasks, generating UI on every turn can add waiting time and model costs.
In a [QML-test benchmark](https://github.com/ColinKennedy/clewkit/pull/58),
the user selected a project, a shot and its latest version.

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
uv run --locked --no-default-groups python -m examples.external_save.host ./external-save-work
```

Open [localhost:8765](http://127.0.0.1:8765/). Select an asset and choose
**Open asset**. Save the model in the simulated Blender panel, then click
**Refresh** and **Continue**. Do the same for the texture in the Photoshop
panel. The [demo](examples/external_save/README.md) records both paths in
`external-save-work/assets.sqlite3`. Stop the server with Ctrl+C.

Try **Refresh** before saving. The workflow waits for the file. That check
is what lets you replace the simulated editor with a real one.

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
