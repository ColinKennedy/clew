# Improve ACP v1 and MCP integrations

An artist reopens chat-42 in /studio. The correct cards appear. The agent
can tell which tool reads a card, identify a missing shot, ask for it once
and report progress while a long operation runs. A dropped reply never
causes a second submission.

Start with the [observed failures and SDK versions](../docs/design/protocol-review.md)
and the [existing session contracts](session-integrations.md). All eight changes
are implemented. Native ACP checklist publication and v2 synchronization remain in
[deferred work](../docs/design/protocol-review.md#future-work-for-acp-v2).
ClewKit response version 2 below refers to the planning payload, independent
of the ACP version.

See [which interface handles each step](../docs/design/protocol-review.md#how-much-can-acp-do-for-a-walkthrough).
Use the same ClewKit operations whether an agent calls them over MCP
or a host invokes them directly. ACP supplies the conversation surface.

## Verification

- [The ACP tests](../tests/test_acp.py) exercise both argument orders,
  the optional SDK at the transport boundary and a form request with
  explicit client support.
- [Protocol tests](../tests/test_protocol_integrations.py) exercise real
  MCP clients, both response formats, discovery, concurrent answers,
  revision checks, cancellation, progress and the configured app.
- [The tutorial](../docs/mapped-driver.md) uses a local stdio process.
  Reconnect by reopening the session. The application owns durable
  state. There is no background retry or automatic reconnection.
- [The design note](../docs/design/protocol-review.md) records the
  measurements, failed examples and limits. Live editor rendering and
  the ACP v2 preview are outside these checks.

## Delivery order

| Part | Change | Depends on | Release check |
|---|---|---|---|
| 1 | Correct ACP session routing | Independent, ship first | Agent and all callbacks agree on the chat |
| 2 | Annotate MCP tools | Independent | Discovery distinguishes reads from possible writes |
| 3 | Describe planning results | Independent | Actual successful replies validate against discovery |
| 4 | Describe durable commands | 3 for shared result tests | Advertised actions and runtime dispatch agree |
| 5 | Offer forms through an ACP v1 agent | Independent of MCP | One accepted form binds only the intended input |
| 6 | Offer forms over MCP | Reuse 5's input checks and 4's durable command tests | A retry cannot repeat work |
| 7 | Report MCP request progress | Independent, can ship alongside 2 | Each caller sees only its own active request |
| 8 | Configurable MCP driver | Independent | Run the shot tutorial with a mapping file |


## 1. Resolve the session ID by parameter name

- [x] First reproduce the bug in [test_acp.py](../tests/test_acp.py).
  Use a load double taking `cwd, session_id` and the existing ID-first
  fork and resume doubles. Include positional, keyword, mixed and
  keyword-only calls. In an optional SDK test, use the actual bound
  Python client methods and replace only the outbound transport.
- [x] In [acp.py](../src/clew/acp.py), inspect the wrapped callable's
  signature once and bind each call to find `session_id`. Preserve
  explicit keyword IDs on opaque callables. For an ambiguous positional
  call require a named argument or a host shim. Never guess from a path.
  Document this compatibility edge in the [host guide](../docs/forks.md#connect-an-acp-client)
  and show both arguments by keyword.
- [x] Verify the outgoing ID and the IDs received by `visible`,
  `on_resume` and `display` are all chat-42. Repeat with two chats in
  one workspace. Invalid IDs fail before dispatch. A failed or cancelled
  provider call triggers no callbacks. Successful load reads cards after
  replay, preserves the return object and runs no UI actions. Retrying
  a failed fork publication still calls the provider only once in total.

## 2. Publish conservative MCP tool annotations

- [x] Inventory every registration in [mcp_server.py](../src/clew/mcp_server.py),
  including optional view, refinement and book tools. Record each tool's
  possible effects under all configurations. Attach [MCP annotations](https://modelcontextprotocol.io/specification/2026-07-28/schema#toolannotations)
  at registration. Keep authorization and confirmation checks unchanged.
- [x] Mark verified reads such as `show_plan` and `plan_status` read-only.
  Check callbacks and storage effects before classifying previews and
  reports. Treat `plan_command`, approval, advance and auto-starting
  proposals as capable of writes. Claim idempotence only when every
  supported call guarantees it, including calls without operation IDs.
- [x] Extend [discovery tests](../tests/test_mcp_descriptions.py) with
  real SDK clients for standalone and embedded registration. Compare
  names, descriptions and input schemas before and after. Require a
  reviewed classification for new tools. Reproduce the baseline of
  0 annotated tools out of 31 with the review fixture and report the
  new count on that same fixture, separately from optional tools.

## 3. Make planning replies discoverable

- [x] Start with `plan_status` and `show_plan`, then cover commands in
  [the response contract](../src/clew/_plan_response.py). Select the
  output schema at registration using the configured response version.
  Keep v1 flat and describe the existing v2 fields `outcome`, `plan`,
  `issues`, `events` and `result`. Model null plans, questions, issue
  details, bindings, steps, revisions and operation-specific results
  where present. Preserve host-defined data and distinguish an absent
  field from a nullable one.
- [x] Use [contract fixtures](../tests/test_plan_response.py) to validate
  real `structuredContent` against the advertised schema. Include no plan,
  proposal, partial coverage, running, blocked, denied and completed
  states. Check summary versus full steps. Deliberately remove a required
  field and change a question ID's type to prove validation catches both.
- [x] Preserve existing text clients, tool errors and resource reads.
  Compare Python and MCP results for identical cases. Exclude interim
  input requests and error text from successful result validation.
  Reject a change that silently wraps or renames the existing payload.

## 4. Describe the actions inside plan_command

- [x] Compare [PlanTools.definitions](../src/clew/plan_tools.py) with
  [PlanBook.command](../src/clew/workflows.py). Derive discoverable actions
  from the supported definitions. Exclude `propose_plan`, which requires
  `create_plan`. Never load a private card to generate a public schema.
- [x] Declare common properties at the root, enumerate action names and
  describe each action's arguments using JSON Schema conditionals. For
  optional host features advertise only known guarantees and recheck
  availability on the addressed plan. Keep runtime validation authoritative.
  Preserve omitted arguments for reads, revision checks, state tokens,
  operation IDs and existing refusal guidance.
- [x] Exercise a read, a valid answer, missing and mismatched arguments,
  unavailable features, stale cards and lost replies. Compare direct
  and SDK calls. Check that an invalid command never reaches the driver.
  If SDK validation hides a useful refusal, retain the compatible schema
  for that branch and record the failing case before tightening it.

## 5. Ask for missing inputs through ACP v1

- [x] Start with a missing shot on a proposal. Let a cooperating agent
  request a flat [ACP form](https://agentclientprotocol.com/protocol/v1/elicitation)
  only when the host opts in and the client advertises `elicitation.form`.
  An empty ACP capability object is insufficient. Keep the SDK optional.
  If no agent can issue the request, document the host example and keep
  the current question flow. A client wrapper cannot originate this call.
- [x] Share only the input rules with MCP. Offer authorized options from
  the host, validate the response against current choices and recheck
  ownership, plan ID, revision, state and pending field before binding.
  Wait outside the session lock and validate again under the lock. Refuse
  a stale answer and direct the host to refresh the card. Discard declined or cancelled forms.
  Never collect secrets or interpret a form as authorization to run.
- [x] Verify the proposal stays under review after `set_slots`. Check
  changed choices, a different active plan and duplicate replies.
  Then cover ambiguous choices, gap text and resume questions separately.
  Running-plan `set_slots`, `supply_gap_input` and `answer_plan` can advance
  execution. Require an exact pending decision and the host's execution
  policy before enabling each. Keep repeat, retry and consequential
  approvals on the existing explicit confirmation path.

## 6. Ask for the same inputs over MCP

- [x] Verify support in the minimum MCP SDK and an in-process client.
  Start with an opt-in operation for an existing proposal. Keep the
  existing `set_slots` signature and direct calls working. Check the
  negotiated MCP form capability using the SDK's MCP rules. If unavailable,
  return the ordinary missing-input guidance without starting a form.
- [x] Use the [tools/call input-required exchange](https://modelcontextprotocol.io/specification/2026-07-28/server/tools).
  Return `inputRequests` before any mutation. On retry expect a new
  JSON-RPC ID, `inputResponses` and the returned `requestState` if issued.
  Correlate an opaque expiring handle with the authorized conversation,
  original arguments, plan, version and operation. Recheck access on retry.
  Never trust client state to select a different target.
- [x] Consume the answer once. Use the existing operation ID for durable
  retries. On lost state after restart refresh the card before asking again.
  Test simultaneous replies, expired handles, a mismatched presenter
  and a lost final response. Count bindings and driver calls.
  A successful proposal case binds once and dispatches zero actions.
  Never restart `propose_plan` or `advance_plan` to collect an answer.
- [x] When both protocols are available, let the host select one presenter
  per pending input. Test that a forwarded MCP form does not also trigger
  an independent ACP question. A declined form must not trigger a second
  prompt through the other transport.

## 7. Report progress only during an active MCP call

- [x] Start in [Refinement.run_loop](../src/clew/refinement.py) with a
  protocol-independent callback after baseline evaluation and each
  completed iteration. Forward worker events to the requesting event loop.
  Use [MCP progress](https://modelcontextprotocol.io/specification/2026-07-28/basic/utilities/progress)
  only with a supplied token, including integer zero. Increase the count
  strictly. Omit a total if early stopping makes the final count unknown.
- [x] Exercise two concurrent clients, no token, early finish,
  cancellation and disconnect. Check token isolation and no notifications
  after termination. Compare the final report with progress disabled.
  Stopping notifications cannot certify cancellation of an external job.
- [x] Extend to long planning, indexing and evaluation work only where
  there is an active MCP request and an observable milestone. Indexing
  runs outside a request in the configured driver. Keep CLI
  work independent. A wait that outlives the call continues through
  [resource updates](../docs/responses.md#subscribe-to-plan-changes-over-mcp).
  Verify a late save refreshes the card without reusing the old token.

## 8. Configurable MCP driver

[Design and sample mapping](../docs/design/protocol-review.md#configurable-mcp-driver).
This work is independent of the agent-facing discovery and form changes.
Deliver it in three reviewable parts. The first complete example must
work from the command line without writing a Python host adapter.

### 8a. Validate the mapping without executing actions

- [x] Build a local MCP test app with `select_shot` and `get_ui_state`.
  Run the same shot scenario with a direct driver as a reference. Save
  expected observations, driver calls and tracker outcomes for each case.
- [x] Define a versioned, host-owned mapping for a local app connection,
  scenario library, target patterns, typed arguments and structured state
  paths. Include facts, selections, visibility, collapsed widgets and
  scoped pins. Keep credentials outside the file. Support only declared
  fields, constants and bound values. Reject executable expressions,
  ambiguous targets, unknown versions and arbitrary tool forwarding.
- [x] Provide a validation command that checks the mapping against the
  scenario library and the app's discovered tools without dispatching
  actions. Report the target, tool and offending field. Check required
  inputs and compatible types. Check that every required and resulting
  fact has a compatible observation mapping, including the kind of record
  in a selection. Validate actual state at read time even
  when an output schema is available. Reject missing observation support,
  unmapped widget changes and non-repeatable actions before execution.

### 8b. Implement the optional driver and exercise it directly

- [x] Keep MCP imports in the optional adapter. Bridge synchronous
  `Driver.execute` and `Driver.observe` to a managed MCP client without
  blocking its event loop. Scope clients to authorized app sessions.
  Define startup, timeout, shutdown and reconnection behavior. Refresh
  tool discovery after reconnect and invalidate incompatible mappings.
- [x] Decode a fresh snapshot into `ObservedState`. Fail closed on
  malformed or incomplete state. Pass the effective step after adaptation
  to the mapped action. Check the whole step before any write. Preserve
  the normal tracker checks for requirements, pins and verified results.
  Never infer success from echoed arguments or an MCP success flag.
- [x] On timeout or disconnect after dispatch, surface the uncertain
  result and re-observe before any further action. Never retry a write
  automatically. Route tool errors through the driver error contract
  with actionable context and no credentials or raw payloads.

### 8c. Make the configuration usable without Python glue

- [x] Add an opt-in standalone launch path that loads the library and
  validated mapping, connects to the app, builds a planning session and
  registers planning tools. Preserve the unconfigured server's existing
  behavior. Keep the app connection separate from the agent transport.
  Expose only the intended planning surface. Retain review by default
  for this example and leave auto-run off.
- [x] Publish an executable offline tutorial with a sample mapping,
  local fixture, launch command, validation output and recovery example.
  Explain trusted configuration, process lifetime, unsupported cases and
  when to supply a custom driver. Update the capability table when this
  ships, distinguishing use of a mapping from registration of Python code.

### Acceptance checks

Run the same fixtures through the direct driver, the mapped driver from
Python and an MCP client calling the configured ClewKit server. Compare
final facts, plan progress and the exact action log. Count observation
reads separately from writes. Use no model or external service.

| Case | Required outcome |
|---|---|
| Approve selection of sh0040 | Exactly one selection call and a matching independent observation |
| The user already selected sh0040 | Zero writes and verified progress |
| Pin present or added during dispatch | No protected mutation, including when the app must reject the call |
| Tool reports success but sh0050 remains selected | Step stays unverified |
| Missing state, changed schema or unsupported action | Explain the problem before any write |
| App acts and drops the reply | Reconnect and observe without a second selection call |
| Two authorized workspaces select different shots | No cross-workspace reads, writes or reused state |
| No mapping or no MCP extra | Existing server defaults or core Python behavior remain unchanged |

## Before merging each change

- [x] Add deterministic offline tests at the affected boundary. Use real
  SDK clients where available and keep the base install working without
  either SDK. Run targeted tests, then `uv run --locked --extra mcp --extra pytest pytest -q`,
  `uv run --locked ruff check .` and `uv run --locked --extra mcp mypy --strict`.
  Run `privata` and `deadcode src --tach-config tach.toml` for public API changes.
- [x] Trace new callbacks and I/O using ClewKit telemetry. Test new span
  names and state changes in [test_telemetry.py](../tests/test_telemetry.py).
  Keep form answers, handles and credentials out of telemetry.
- [x] Update the host tutorial and design index with observed results.
  Document each new MCP setting's tool, purpose, accepted values, default
  and lifetime. Run `uv run pytest tests/test_docs.py`. Distinguish SDK
  tests from a live editor demonstration. Keep unsupported clients on the
  existing workflow and leave preview behavior disabled.
