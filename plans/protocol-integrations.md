# Run a walkthrough using tools the app already has

**Goal:** Let an artist ask for shot sh0040, review the steps and trust
that Clew will stop if the wrong shot opens. Let the app developer
connect two existing tools with a [settings file](../examples/mapped/driver.yaml)
instead of writing a new Python driver.

All eight changes are implemented. See [what each interface can do](../docs/design/protocol-review.md#planning-capabilities-by-interface)
or [try the local example](../docs/mapped-driver.md). The example works
offline without a model.

## What has to work

| Done | Change | How to tell it works |
|---|---|---|
| ✓ | 1. Open the right chat | Open two chats in the same folder. Each gets its own plans. |
| ✓ | 2. Say which tools can change the app | The agent can distinguish reading a plan from approving it before calling either tool. |
| ✓ | 3. Describe what each planning tool returns | A client knows where to find the current step and open question, even when it only asks for a summary. |
| ✓ | 4. Show what each saved plan command needs | A client can tell that reading a plan needs no answer and answering a question requires yes or no. |
| ✓ | 5. Ask a question in an ACP editor | The artist can choose a shot without approving the plan. Editors without forms keep the ordinary chat flow. |
| ✓ | 6. Ask the same question through MCP | One answer fills the field once. An old reply cannot change another plan. |
| ✓ | 7. Show progress during slow calls | The client sees when a check starts and which edits have been tested. Updates stop when the call ends. |
| ✓ | 8. Connect the app by configuration | The sample runs through Clew using the browser’s existing tools. A wrong selection keeps the step open. |

## How to verify the changes

Run these commands from the repository root.

### Check the connection without clicking anything

    uv run --locked --extra mcp python -m clew.mcp_server --check-driver examples/mapped/driver.yaml

Clew checks that the settings describe every condition in the walkthrough.
It then starts the local app, checks its tools and reads the screen once.
The command should report success without creating a selection.

### Check what happens when something goes wrong

    uv run --locked --extra mcp pytest -q tests/test_protocol_integrations.py

The [tests](../tests/test_protocol_integrations.py) start a local app in
a temporary folder. They check the actual selection and how many times
the app acted. The important cases are easy to miss in a successful demo.

- The user already chose sh0040. Clew skips the click.
- The user locks the list just before the click. The app refuses the change.
- The app accepts the click but still shows sh0050. Clew leaves the step unfinished.
- The app changes the selection and loses its reply. After restart, Clew sees sh0040 and skips a second click.
- Two workspaces select different shots. Each keeps its own selection.
- Two answers arrive together. Only one can change the proposal.

### Check existing integrations

    uv run --locked --extra mcp pytest -q tests/test_acp.py tests/test_mcp_descriptions.py tests/test_plan_response.py tests/test_telemetry.py tests/test_docs.py

The [ACP tests](../tests/test_acp.py) cover the different argument orders
for loading, resuming and forking a chat. The optional Python ACP library
test skips when that library is absent. The form test simulates the
editor’s reply. It doesn’t check how an editor displays the form.

The [response tests](../tests/test_plan_response.py) cover the old and
new reply formats. The [tool checks](../tests/test_mcp_descriptions.py)
require descriptions and a decision about whether each tool can make
changes. Existing apps can keep their Python drivers and leave forms off.

## Limits

The settings file covers local apps that can report their state and
perform a repeatable action in one call. Use a Python driver for layout
changes, generated IDs or jobs that must run only once. Restarting the
example opens a fresh session. The app saves its own selection.

Publishing Clew checklists through ACP and testing the next version of
ACP remain [future work](../docs/design/protocol-review.md#future-work-for-acp-v2).
