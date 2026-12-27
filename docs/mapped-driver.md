# Connect a local MCP application

[Host reference](README.md#host-reference) · [Planning controls](chat.md#connect-mcp)

Use this adapter when your app exposes an action tool and a separate
state read. The agent calls Clew's planning server. Clew calls the app
through its own local stdio connection. An app that already implements
these tools needs only scenarios and a trusted YAML file.

## Try the shot browser

From the repository root, install the optional MCP dependencies with
`uv sync --extra mcp`. Copy [examples/mapped](../examples/mapped) into a
scratch directory. It contains a small local app, two shot IDs and one
scenario. Save this complete mapping beside `browser.py`.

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
  selection: {shot: selectedShot}
actions:
  shot_list/row:
    tool: select_shot
    key: shot_id
```

1. From that directory, run `python -m clew.mcp_server --check-driver driver.yaml`
   with the environment's Python. Expect “Mapping valid. Read app state
   without running actions.” This launches the app, checks the scenario
   targets and tool schemas, reads state once and exits.
2. Configure the agent's stdio server command as
   `python -m clew.mcp_server --driver driver.yaml` in the same directory.
   This mode exposes planning tools only. Omitting both flags keeps the
   usual authoring server. The flags are mutually exclusive and cannot be
   combined with `--save-to` or `--refinement-config`.
3. Call `propose_plan` with
   `{"request":"open shot in the shot list","bindings":{"shot":"sh0040"}}`.
   Check for full coverage. The example keeps auto-run off and starts in
   stepwise mode. Review the proposal before calling `approve_plan` with
   `{"run_through":true}`. Read `show_plan` and check that `selected.txt`
   contains sh0040.
4. Create an empty file named `pinned` beside the mapping. Request sh0050.
   The app must leave sh0040 selected. Remove the lock only at the user's
   request. Read the current state again before continuing.

## Map your app

Treat the mapping like an executable. Even validation starts the named
program and invokes its read tool. Use a host-controlled file and a
trusted app that enforces access and pins on every write. The MCP caller
cannot change the mapping. Keep secrets out of arguments and YAML.

| Setting | Values and defaults |
|---|---|
| `version`, `scenarios` | Required integer 1 and scenario directory relative to the mapping. Use a dedicated library of repeatable actions. |
| `command`, `args` | Required local executable and optional list of literal strings (default empty). `python` uses Clew's interpreter. The app starts in the mapping directory. |
| `timeout` | Request timeout in seconds, greater than zero and at most 600. Default 30. |
| `observe.tool` | Required read tool accepting no arguments. Return an object as structured content. |
| `observe.visible`, `observe.collapsed`, `observe.pins` | Required dot-separated field paths. Return lists of widget IDs and a list of locks with `target` and `scope` (`layout` or `all`). Collapsed widgets also appear in visible. |
| `observe.selection` | Required mapping from selection kinds to field paths. A string ID creates a selection and a selected fact. Explicit null clears it. Use an empty mapping for no selections. |
| `observe.facts` | Optional mapping of fact names to boolean paths. True adds a fact without arguments. Defaults to empty. |
| `actions` | Required mapping from `widget` or `widget/element` to a fixed `tool`. For a keyed row, `key` names the string argument receiving the bound row ID. Optional `arguments` supplies fixed scalar values and defaults to empty. |

Settings last for the process or the Python `with mapped_session(path)`
block from `clew.mcp_driver`. It yields a `PlanTools` instance. Restart
to change mappings or reconnect. The app must preserve its own state.
A restart creates a fresh planning session and checks the tools again.
After a timeout, inspect the actual result before requesting another
action. Never assume that a missing reply means the write failed.

Validation checks every requirement and result in the library. For
`selected(shot=sh0040)`, map `observe.selection.shot` to the field that
reports the selected ID. Map facts without arguments under `observe.facts`.
A missing mapping stops startup. Missing state fields stop verification. For layout changes, multi-call
actions, non-repeatable submissions or custom recovery, use a
[Python driver](README.md#connect-the-driver).
