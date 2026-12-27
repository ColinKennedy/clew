# Help agents and editors use Clew plans

The seven changes below let people reopen the right plan, answer
questions without losing their place and see what an agent can do
before it acts. The app keeps its Python driver.

See [what each interface can do](../docs/design/protocol-review.md#planning-capabilities-by-interface)
and [how to connect chat](../docs/chat.md).

## What has to work

| Done | Change | How to tell it works |
|---|---|---|
| ✓ | 1. Open the right chat | Open two chats in the same folder. Each gets its own plans. |
| ✓ | 2. Say which tools can change the app | The agent can distinguish reading a plan from approving it before calling either tool. |
| ✓ | 3. Describe what each planning tool returns | A client knows where to find the current step and open question, even when it only asks for a summary. |
| ✓ | 4. Show what each saved plan command needs | A client can tell that reading a plan needs no answer and answering a question requires yes or no. |
| ✓ | 5. Ask a question in an ACP editor | The user can choose a file without approving the plan. Editors without forms keep the ordinary chat flow. |
| ✓ | 6. Ask the same question through MCP | One answer fills the field once. An old reply cannot change another plan. |
| ✓ | 7. Show progress during slow calls | The client sees when a check starts and which edits have been tested. Updates stop when the call ends. |

## How to verify the changes

Run these commands from the repository root.

### Check forms and progress

    uv run --locked --extra mcp pytest -q tests/test_protocol_integrations.py

The [tests](../tests/test_protocol_integrations.py) use an MCP client
and a simulated file picker. An old answer must leave a new proposal
unchanged. When two answers arrive together, only one can apply.
Cancelling a call must stop its progress messages.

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

## Tried and rejected

We tested an eighth idea, a YAML driver for existing MCP tools. It
required extra code in the independent app, ran more slowly and showed
no consistent advantage in token use or correctness. See the
[decision and conditions for reconsideration](../docs/design/protocol-review.md#why-we-rejected-the-yaml-driver)
and the [measurements](../benchmarks/drivers/yaml-driver.md).

## Future work

Publishing Clew checklists through ACP and testing the next version of
ACP remain [future work](../docs/design/protocol-review.md#future-work-for-acp-v2).
