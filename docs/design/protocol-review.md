# ACP and MCP interoperability

A host can reopen chat-42 in /studio and refresh its cards without
repeating an action. How the agent contacts Clew is independent of how
Clew connects to the application.

## Planning capabilities by interface

**ACP native** describes what the [ACP v1 protocol](https://agentclientprotocol.com/protocol/v1/agent-plan)
lets a cooperating agent and client present. **Clew MCP** and **Python API**
describe what ClewKit exposes today. A dash means the interface has no
dedicated operation for that capability. An ACP agent can still call
ClewKit through MCP or Python on the user's behalf.

| Capability | ACP native | Clew MCP | Python API |
|---|---|---|---|
| Display steps and progress | Yes | Yes | Yes |
| Ask for missing information | Yes | Yes | Yes |
| Reject individual steps and replan | — | Yes | Yes |
| [Navigate from the current screen](../progress.md#resume-after-a-detour) | — | Yes | Yes |
| Restore saved UI layouts | — | Yes | Yes |
| Manage durable plan history | — | Yes | Yes |
| Execute and verify steps using the host's driver | — | Yes | Yes |
| [Use a configured app driver](../mapped-driver.md) | — | Yes, at launch | Yes |
| Implement and register a custom driver | — | — | Yes |
| Customize ranking and observation | — | Partial | Yes |
| Build custom interactive plan cards | Limited | Yes, with host UI | Yes |

A [custom driver](../README.md#connect-the-driver)
connects ClewKit to a specific app. For example, `execute(step)` asks a
shot browser to select sh0040. Then `observe()` reads the actual selection.
If sh0050 is still selected, ClewKit can detect that the step failed.
Both direct Python calls and MCP planning tools use the host's driver.
The host connects the driver to a session and exposes that session
through `PlanTools` and `register_planning`. For example, an agent calls
`advance_plan` over MCP. ClewKit checks the current state and, when the
step can run, asks the driver to act and checks the result. The agent
does not need to install a driver or know how the shot browser works.

The driver can call the app directly or use the app's own MCP tools.
That choice is independent of how the agent calls ClewKit. Running
`python -m clew.mcp_server` alone exposes authoring and optional refinement
tools. It does not connect a live app or register a planning session.

- **ACP** lets the client choose how to render a checklist or a supported
  [form](https://agentclientprotocol.com/protocol/v1/elicitation). The agent
  cannot prescribe custom card controls through the standard plan fields.
  The optional agent helper requests forms. Checklist publication is deferred.
- **MCP** provides plan data and commands for the host UI. An agent can
  relay a question and return the answer through tools such as `set_slots`
  and `answer_plan`. The host can expose `configure_ranking`, while custom
  observation logic stays with the driver.
- **MCP and Python** both rely on the [host's integrations](../chat.md#host-integration-checklist)
  for saved views and persistent history. The host supplies the view
  provider and storage and registers the corresponding MCP tools when
  remote access is needed.

## How much can ACP do for a walkthrough?

An editor can show “Review the saved version” using an
[ACP checklist](https://agentclientprotocol.com/protocol/v1/agent-plan).
The agent sends the list and the editor chooses how to display it.
The checklist has no standard command to reject just step 3, preserve
step 4 or jump back to a saved view. A user can still ask in chat.
The agent needs a way to carry out that request.

| User asks | What ACP can carry | Where ClewKit handles it |
|---|---|---|
| “How far along am I?” | A checklist or a message | `plan_status` summarizes progress. `show_plan` includes the steps and bindings. |
| “Replace step 3 and keep the rest.” | A prompt and a replacement checklist | `revise_plan` applies rejections and retains accepted work. |
| “Continue at step 5 from here.” | A prompt and a progress update | `continue_at_step` uses the current screen. The host driver reports observations and pins. |
| “Which shot?” | A [form](https://agentclientprotocol.com/protocol/v1/elicitation) when supported | The host supplies valid choices. `set_slots` binds the answer. |
| “Did my render go through?” | A tool status or agent message | ClewKit and the host reconcile the saved attempt against a receipt or observed result. |

For an existing editor, the smallest UI investment can be ordinary
ACP chat with an agent that already calls ClewKit over MCP. Native
checklists require agent support and a client that displays them.
ClewKit's current ACP wrappers alone provide neither. An app starting
with a Python driver can use `Session` directly without either protocol.

MCP exposes a broad set of planning operations to an external agent.
The Python API also lets an integrator supply drivers, observation
callbacks, storage, ranking plugins and custom review controls. A host
can offer those capabilities behind MCP without exposing arbitrary
callbacks to a remote agent. See the [host checklist](../chat.md#host-integration-checklist).

## Configurable MCP driver

The [shot browser](../../examples/mapped) exposes a selection tool and a
state read. A trusted [mapping file](../mapped-driver.md) translates
between those tools and the driver contract. The host needs no extra
Python adapter for this case.

There are two independent MCP connections. On one, ClewKit serves
planning tools to an agent. On the other, the driver acts as
a client of the application's tools. A Python caller could use the
same driver without running a ClewKit MCP server. The host chooses the
app, credentials, workspace and mappings. Neither a prompt nor a slot
value gets to choose a tool or change the connection.

### Example mapping

The sample maps these fields in a single app workspace.

| ClewKit needs | Host mapping | Example result |
|---|---|---|
| Select `shot_list/row[<shot>]` | Call `select_shot` with the bound row key as `shot_id` | One call with `{"shot_id":"sh0040"}` |
| Check the selection | Read `get_ui_state` and map `selectedShot` to the shot selection and `selected(shot=…)` fact | `sh0050` means the requested selection is still unverified |
| Check layout and locks | Map the same snapshot's `visible`, `collapsed` and `pins` to widget IDs, targets and pin scopes | An `all` pin on the shot list blocks selection |

Startup checks every requirement and result against the configured
observation fields. With `selection: {}` the [shot fixture](../../tests/test_protocol_integrations.py#L204)
previously passed validation even though it could never report
`selected(shot=sh0040)`. The same file now fails before launching the app.
The error identifies the step, the read tool and `observe.selection.shot`.
With that mapping present, the live read still has to supply the field.

The driver needs a fresh observation before acting and independent
evidence of the result afterwards. A successful tool reply alone cannot
complete this step. An already selected sh0040 lets the
tracker skip the click. A missing state field must be distinguishable
from an explicit empty selection or empty pin list.

### When configuration is enough

The first use case requires structured state reads and a single app
action that respects host locks. The app must enforce permissions and
pins when applying the action, including a pin added after observation.
If an app only offers clicks, returns prose, or needs several coordinated
writes, retain a custom driver or add a suitable operation in the app.
The adapter rejects non-repeatable steps, generated outputs and layout
changes. After a timeout a fresh session rediscovers the tools and
observes the app before acting.

The [offline tests](../../tests/test_protocol_integrations.py) run a client,
a Clew server and a local MCP app. An accepted call that leaves sh0050
selected fails verification for sh0040. After a timeout following a write,
reopening and approving the same request leaves the action count at one.
“Open shot sh0040” did not match the one-scenario fixture. The tutorial
uses “open shot in the shot list” with the explicit binding sh0040, which
reaches full coverage and completes on approval.

## ACP session identity

[The adapter](../../src/clew/acp.py) binds arguments by name. In
agent-client-protocol 1.1.0, load takes the working directory first.
Fork and resume take the session ID first. With the same positional
load of ("/studio", "chat-42"), master 7d7daf5 sent chat-42 to the
agent and /studio to the hooks. The wrapped call now uses chat-42 for
both. The [SDK test](../../tests/test_acp.py) replaces only the outbound
request. See the [host guide](../forks.md#connect-an-acp-client).
[ACP load](https://agentclientprotocol.com/protocol/v1/session-setup)
replays history before returning, so the wrapper reads visible cards
after the await.

## MCP discovery

On the same [authoring and planning fixture](../../tests/test_protocol_integrations.py)
with mcp 2.4.0, the SDK client reports annotations for **31 of 31** tools,
up from **0 of 31** at 7d7daf5. This count excludes optional forms, books
and refinement. Read-only hints describe effects. Hosts enforce permissions.
The [discovery middleware](../../src/clew/_mcp_discovery.py) describes
the selected planning response format and the actions for `plan_command`.
An individual card can lack an optional operation. Dispatch checks the
live card and its revision. The mixed command remains write-capable.

## Forms and progress

[PlanForms](../../src/clew/forms.py) keeps one pending input per authorized
session, shared by the ACP and MCP presenters. An answer must match the
original field, presenter, live decision, choices and snapshot. An optional
book adds the state token and operation ID to the commit. On restart the
host refreshes the card. The [MCP test](../../tests/test_protocol_integrations.py)
negotiates a form with an in-process client. The [ACP test](../../tests/test_acp.py)
uses a stand-in for the agent's authenticated send function. Neither test
checks the appearance of a particular editor.

[MCP request progress](https://modelcontextprotocol.io/specification/2026-07-28/basic/utilities/progress)
reports the baseline and evaluated iterations of `run_refinement`.
The first early-stop fixture omitted the required edits field and failed
before signaling a stop. With an empty edits object the client receives
one baseline update. A wait that outlives a call uses [resource updates](../responses.md#subscribe-to-plan-changes-over-mcp).
See the [implementation plan](../../plans/protocol-integrations.md) for
acceptance checks.

## Future work for ACP v2

**Deferred until ACP v2 is final.** These notes describe the preview
reviewed on 2026-12-27. ClewKit currently wraps host session calls and
refreshes its own cards. It does not publish ACP plans. Recheck the
released specification and SDK before deciding whether to add an adapter.

### What the client could show

An ACP plan is a checklist or Markdown document that an agent sends to
a client in a `session/update` notification. The client decides how to
display it. For example, an editor could show this checklist while a
ClewKit walkthrough waits for an artist to save a version.

| Step | ACP item status |
|---|---|
| Open shot sh0030 | `completed` |
| Wait for the artist to save a version | `in_progress` |
| Review the saved version | `pending` |

The checklist alone cannot tell ClewKit which version appeared or who
saved it. The host still supplies observations and handles approvals,
pins and execution. A client that only receives ACP messages needs the
agent's cooperation to publish this checklist. A useful first check is
whether the intended agent can send it and the intended editor displays it.

### What changes between versions

- [ACP v1](https://agentclientprotocol.com/protocol/v1/agent-plan)
  already supports multiple plans. With the client's `plan` capability,
  the agent can send `plan_update` and `plan_removed`. Without it, the
  agent uses the single `plan` checklist. Publishing two checklists that
  way would overwrite the first.
- [The v2 preview](https://agentclientprotocol.com/protocol/v2/agent-plan)
  requires clients to accept item lists, Markdown plans and removals
  without that capability check. Display remains optional. The preview
  also adds `cancelled` for individual entries.
- In both versions a `plan_update` replaces the entire plan identified
  by `planId` within the session. A revision can reuse the same ID.
  A second walkthrough needs its own ID. Removing an abandoned plan
  leaves the others alone. A finished checklist can stay visible.

### Checks to revisit after release

These are proposed tests. None has run against a v2 agent.

- [ ] **Two plans in one chat.** Revise the first checklist, finish the
  second, then abandon the first. Verify that the second stays visible
  and that a revision replaces all old entries. Check the v1 fallback
  with only one selected plan or keep the host's existing cards.
- [ ] **Resume an active session.** In the [resume preview](https://agentclientprotocol.com/protocol/v2/session-setup),
  work continues while the new MCP servers and workspace roots replace
  the old ones. Even a failed resume can change those settings. Test both
  outcomes. Recheck the authorized conversation and verify that only the
  current connection receives future plan changes.
- [ ] **Reconnect with and without replay.** By default resume synchronizes
  current activity and can omit prior plans. Recover visible cards from
  the host's saved links. With `replayFrom` set to `{"type":"start"}`,
  accept either retained updates or a snapshot per entity. Compare both
  paths against the same saved plan revision. Replaying a completed
  submission must cause zero driver calls to submit it again.
- [ ] **Lose a prompt reply.** The [prompt lifecycle](https://agentclientprotocol.com/protocol/v2/prompt-lifecycle)
  allows an agent to forget an `idempotencyKey`. A missing replayed
  message cannot prove the action failed. Check the stored operation
  and observed result before offering a retry.
- [ ] **Cancel during an external wait.** Cancel foreground work, then
  deliver the save event twice. Verify that neither cancellation nor
  an idle notification counts as proof of a save. Check that a cancelled
  walkthrough never advances and another waiting plan still receives
  the observation. Decide separately how the host distinguishes stopping
  a chat turn from abandoning the walkthrough.

Keep any experiment optional and outside the planner. The existing
[session hooks](../forks.md#register-host-session-hooks) and
[durable plan records](durable-conversations.md) supply the baseline
for comparing card identity, progress and actual driver calls.
