# Use your app’s existing tools to run a walkthrough

Suppose a user asks to open file **doc040**. Your app already has a
tool that selects a file and another that tells you which file is selected.
You can connect both to Clew in one small settings file and skip writing
a Python driver.

Why does Clew need the second tool? A click can succeed while the wrong
file stays selected. Clew reads the selection after the click. If the
app reports **doc050**, the step stays unfinished. If the user already
selected **doc040** before the step began, Clew skips the click.

## Will this work with my app?

Use this guide if Clew can start your app’s local Model Context Protocol
(MCP) server and talk to it through standard input and output (stdio).
The app needs to return fields Clew can read, such as a selected ID.
Each action must be safe to repeat and take one tool call.

Use a [Python driver](README.md#connect-the-driver) if a step needs
several calls, rearranges panels, creates a new ID, or submits a job that
must run only once. If you already have a working Python driver, keep
it. You can [offer Clew tools to a chat agent](chat.md) without this
settings file. See [how to choose a driver](README.md#choose-how-clew-runs-a-step).

## Try the file picker

The [sample folder](../examples/mapped) includes the app, a walkthrough
and the settings file. Run these commands from the repository root with
[uv](https://docs.astral.sh/uv/) installed.

1. **Check the connection.** Run
   `uv run --locked --extra mcp python -m clew.mcp_server --check-driver examples/mapped/driver.yaml`.
   Clew starts the sample app, reads its state and exits without selecting
   a file. Expect “Mapping valid. Read app state without running actions.”
2. **Try the whole walkthrough without an agent.** Run
   `uv run --locked --extra mcp pytest -q tests/test_protocol_integrations.py::test_mapped_stdio`.
   The test uses a temporary copy. It asks for doc040, checks that nothing
   changed before approval, approves the plan and checks the selected file.

**Only run settings files you trust.** Even the connection check starts
the program named in the file. Keep passwords and tokens out of it.

## Read the settings file

Here is the complete [driver.yaml](../examples/mapped/driver.yaml).
Start with the last three lines. When a step targets a row in the file
list, Clew calls `select_file` with the row ID as `file_id`. The
`selection` line tells Clew where to find the answer in `get_ui_state`.

```yaml driver.yaml
version: 1
scenarios: scenarios
command: python
args: [browser.py]
observe:
  tool: get_ui_state
  visible: visible
  collapsed: collapsed
  pins: pins
  selection: {file: selectedFile}
actions:
  file_list/row:
    tool: select_file
    key: file_id
```

For doc040, Clew sends `{"file_id":"doc040"}` to `select_file`. It then
calls `get_ui_state` and checks that `selectedFile` is `"doc040"`.
If you remove the selection rule, Clew tells you which step it cannot
check and stops before starting the app.

## Try it with an agent

Set the agent’s working directory to the repository root. Give it this
command to start Clew as a local MCP server.

    uv run --locked --extra mcp python -m clew.mcp_server --driver examples/mapped/driver.yaml

The agent can now call Clew’s planning tools. Clew starts the file
picker for you.

| Try this | What to check |
|---|---|
| Call `propose_plan` with `{"request":"open file in the file list","bindings":{"file":"doc040"}}`. | Read the proposed step. It should name doc040. Nothing runs yet. |
| After the user approves, call `approve_plan` with `{"run_through":true}`. | `show_plan` reports the plan is done. The app writes doc040 to `examples/mapped/selected.txt`. |
| Create an empty file named `pinned` in `examples/mapped`. Repeat the request for doc050. | The file simulates a user locking the list. The app leaves doc040 selected. |

The sample remembers its selection on disk. Delete the sample’s
`pinned` and `selected.txt` files to reset the exercise.

## Connect your own app

Copy the settings file beside your scenarios. Replace the program,
tool names and field names with the ones your app uses. The user can
supply a file ID. Only the settings file chooses which tool to call.
Your app must check access and locks again when it acts, since someone
can lock a list between the last check and the click.

| Setting | What to put here |
|---|---|
| `version` | Use the number `1`. |
| `scenarios` | The folder of walkthroughs, relative to the settings file. Clew checks every step in this folder. |
| `command`, `args` | The local program and its list of arguments. The program starts in the settings file’s folder. `python` means the Python running Clew. Omit `args` for no arguments. |
| `timeout` | How many seconds to wait for a reply. Default 30. Use a number greater than 0 and at most 600. |
| `observe.tool` | A tool that takes no arguments and returns the current screen as an object in MCP’s `structuredContent` field. |
| `observe.visible`, `observe.collapsed` | Names of fields that list open and collapsed panels. Include collapsed panels in both lists. Use dots for nested fields, such as `screen.visible`. |
| `observe.pins` | The field listing user locks. Each entry needs a `target` and a `scope` of `layout` or `all`. Return `[]` for no locks. |
| `observe.selection` | Pair each kind of selection with the field that holds its ID. Return `null` for no selection. Use `{}` if no steps need a selection. |
| `observe.facts` | Optional. Pair a condition such as `logged_in` with a true/false field. Omit it if the walkthrough checks only selections. |
| `actions` | For each `widget` or `widget/element`, name the `tool`. For a row, `key` names the argument that receives its ID as text. Optional `arguments` adds fixed strings, numbers or booleans. |

## Restart or recover from a missed reply

If a call times out, check what the app actually did before trying again.
Restart Clew to reconnect or change the settings. Clew starts a new plan
session and reads the app again. The app is responsible for saving its
own state. In Python, `clew.mcp_driver.mapped_session(path)` provides the
same connection and a `PlanTools` object for the duration of the `with` block.

Use one of `--check-driver` and `--driver` at a time. Neither accepts
`--save-to` or `--refinement-config`. Omit both driver flags to use the
usual scenario authoring tools.
