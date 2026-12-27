# Durable plans and reopening a chat

**Acceptance criterion.** Log out during a workflow. Three days later sign in
on another computer, open the same conversation and see the same plans, step
identities, approvals, questions, history and restorable controls. No part of
opening the conversation may dispatch work, ask an AI to reconstruct the plan
or silently approve anything. A new application process and a different
server worker must work. Merely hiding and reopening a panel proves very little.

The first integration uses the QML-test desktop host. A web host supplies a
trusted owner and conversation ID after authenticating each request and a
shared backend reachable from every worker. A local database on computer A
cannot by itself make the plan available on computer B.

## Public Python API and MCP

Every storage milestone requires both public Python API and MCP coverage.
Implement workflow operations in the public Python API. MCP tools and
resources call that API so both paths enforce the same rules for access,
revision checks, recovery and repeat protection. A Python host can use
ClewKit without installing the MCP SDK, starting a server, calling tools
by name or reading private storage records.

### Public API and interoperability checks

- [x] Expose conversation creation and reopening, plan and revision listing,
  batched summaries, individual steps, attempts, view restoration, forking,
  execution, decisions and change notifications through documented Python
  methods. Support paging and sparse reads without loading full sessions.
  Keep backend configuration and administrative access under host control.
- [ ] Run the workflow suite through Python alone with MCP unavailable,
  then through MCP. Compare IDs, progress, outputs, pending questions,
  errors, allowed actions and observed effects across interfaces. Python
  callers can use typed values without parsing MCP response envelopes.
- [x] Start in Python and resume through MCP on a fresh worker. Repeat in
  reverse. Verify shared durable IDs and receipts with both persistent
  backends. In memory, share a live session across interfaces and verify
  that dropping it ends recovery.
- [x] Race a Python call against an MCP call answering the same question.
  Assert one committed decision and at most one dispatch. Confirm that
  observers on both interfaces see changes made through the other.

### Primary acceptance path through MCP

The first MCP end-to-end test uses two clients. A host calls tools directly
and an AI assistant uses the same tools in the same conversation. Either
client can start the workflow or pick it up. Neither needs direct database
access or a Python session object.

**First test.** A direct client proposes a review job. An assistant inspects
the same proposal and the host approves it. After the job runs, revisit the
submission to open a repeat warning. Stop the server, discard both clients,
start a fresh worker with the same backend and reconnect in the opposite
order. Verify the same plan, revision, occurrence, job and question IDs.
Choose **Keep paused** from the other client. Assert one job at the service,
including after a stale answer from the first client.

Run the test through the MCP transport with SQLite and an independent
host store. Run the live portion without storage and check that a new
in-memory server starts empty. Exercise direct-only, assistant-only and
mixed turns. Replay recorded assistant tool calls offline in CI. Keep
live model runs optional and local.

### MCP contract and release checks

- [ ] **Resolve each request.** The host configures the backend and supplies
  authenticated access to a conversation. Scope tool calls, resource reads
  and subscriptions to that access. Never expose database paths, credentials
  or an unrestricted owner selector as model arguments. Test two owners
  with identically named chats on one server, including access revocation.
- [ ] **Address plans explicitly.** Return plan and occurrence IDs even in
  memory. Keep the same response shape in all three modes. List plans and
  revisions with pagination, select by ID and target mutations to the
  expected revision and state version. Bind existing current-plan calls
  to an unambiguous selection per client. Ask for a selection when ambiguous.
  One client's selection must never redirect another client's command.
- [ ] **Support clients with tools alone.** Provide tool access to summary,
  history, detail, recovery and execution operations. Check that
  `plan_status` and `show_plan` agree with `clew://plan/status` and
  `clew://plan/current` for the selected plan. Test clients without resource
  subscriptions. Batch visible summaries and measure actual MCP response
  bytes. Keep snapshots, full history and unrelated plans out of status reads.
- [ ] **Reconnect safely.** Resume on another worker after a disconnect.
  Resubscribe and reread committed state. Verify changes made through a
  second worker, direct host UI and external job completion. Notify only
  authorized subscribers after commit. A missed update must be recoverable
  through a read without running a step.
- [ ] **Handle lost replies.** Drop the connection after committing an
  approval or automatic submission but before delivering the reply. Retry
  with the same operation ID across a fresh MCP connection. Return the
  recorded outcome or an unresolved attempt. Never use a transport request
  ID as durable proof. Race direct and assistant approval of the same step
  and verify a single dispatch.
- [ ] **Make errors actionable.** Return structured issues and safe next
  actions for stale state, unavailable storage, inaccessible plans, damaged
  records and unknown outcomes. Test both a widget renderer and a scripted
  assistant. Neither retries a side effect or treats restored text as fresh
  approval. Document and lint tool descriptions, argument schemas and
  settings, including defaults and lifetime.

Extend [MCP resource tests](../tests/test_mcp_plan_resources.py) and
[tool description checks](../tests/test_mcp_descriptions.py). The current
[registration code](../src/clew/mcp_server.py) binds one `PlanTools`
instance. Verify routing across independent plans and workers separately
from multiple clients attached to that same instance.

## Delivery order for the eight stacked PRs

Each PR targets its predecessor in a separate worktree. The numbered
milestones below group requirements by topic. This table sets merge order.
Use the prototype for reference and establish the baseline on the stack.

| PR | Scope | CLI deliverable and evidence |
|---|---|---|
| 1 | Stable IDs, multiple live plans, host view serialization and restoration, historical and interactive QML cards | Establish the public in-memory inspection data used by the CLI. Verify Python and MCP work without a database. |
| 2 | Storage contract, SQLite schema, custom backend and benchmark fixtures | Ship the [pluggable CLI](#1c-pluggable-storage-cli) with inspect, stats, validate and export against seeded records. Test provider flags, nested commands and callbacks. Record baseline measurements. |
| 3 | Durable plans, revisions, preferences, quiet runs and host UI restoration | Inspect and export saved revisions, progress and view references. Compare records before and after a fresh-process QML restart. |
| 4 | Dispatch safety, receipts, crash recovery and asynchronous waits | Inspect attempts and unresolved waits. Validate receipt links after forced exits without repeating work. |
| 5 | Sparse reads and writes, batching, paging, caching and parallel writers | Page and filter inspection results. Measure rows and bytes touched. Publish the before-and-after comparison in this PR. |
| 6 | Cross-device updates, subscriptions, concurrent clients and account isolation | Show state versions and current revision IDs. Verify scoped reads after a second worker updates a plan. |
| 7 | Conversation forks, independent progress and shared execution evidence | Trace fork ancestry and inherited outputs. Validate shared receipts and count shared data once in storage totals. |
| 8 | Schema upgrades, retention, cleanup, partial corruption and recovery widgets | Report compatibility, corruption and orphaned records. Preview cleanup and test safe recovery on damaged fixtures. |

Starting in PR 2, extend the CLI alongside each storage feature. Exercise
the affected commands against SQLite and a test provider through the public
API. Include command help, example output and regression tests in the same
PR. Inspection must never dispatch a step. The runtime remains usable
without invoking the CLI.

Every PR updates this checklist with evidence, the relevant user guide,
the design note and its index. Describe only behavior available at that
point in the stack in the design docs. Keep future work here. Include
Python and MCP tests, offline coverage and telemetry with each change.

## How to review the work

Start with the [feature comparison](../docs/design/durable-conversations.md#feature-support).
Keep storage optional. Run live workflows without a store as the baseline.
For restart safety, first verify the smallest durable path from a saved
attempt to a reopened decision. Test history browsing, parallel writes and
forks separately so basic recovery has no dependency on the CLI or a remote
database.

A checked item has local evidence. An unchecked item may have partial coverage.
The order below keeps the failure cases visible before enabling storage for a real chat.

1. Exercise the backend contract through Python and MCP. Create the same chat ID for two owners,
   race two writers, delete and recreate a chat, then simulate a failed save.
2. Check identity and history on a new worker with no old session objects.
   Compare a full plan read before and after each operation. Include repeated
   scenarios, a changed catalog and a revision that removes the second step.
3. Test automatic execution and interruptions before relying on retries.
   Verify the count at the external service independently of what the card says.
4. Reopen a real host. Compare the actual controls, click a pending decision
   and confirm that the host and plan agree about what happened.
5. Run the coverage matrix and capacity tests. Keep remote deployment gated on
   account isolation, supported schema upgrades, failure recovery, and a restore
   drill from backup. A passing desktop test alone does not cover a web login.

## Starting point and boundaries

- [TrackerState](../src/clew/tracking.py) already round-trips running steps,
  progress, observations, waits, decisions and attempts. Its JSON is one
  component of the saved conversation. It omits the proposal, parent revision,
  session preferences, driver and host snapshots.
- [Session](../src/clew/session.py) keeps denied plans, review state, preview
  identities and view handles in memory. A process-local object address cannot
  identify a step after restart.
- [PlanTools](../src/clew/plan_tools.py) exposes the current state. The compact
  status reply cannot reconstruct a plan. Neither an MCP connection nor an ACP
  session identifies the owner or conversation.
- QML-test already separates chat views from full playback checkpoints. Keep
  that distinction. The desktop layout file and personal scenario directory
  are independent of conversation storage.
- ClewKit owns plan data. The host owns authentication, transcript, widget
  rendering, application records, external services, credentials and access
  checks. A chat message may point to a plan. Deleting a message, disconnecting,
  abandoning a plan and erasing a conversation are different operations.

## Milestones and deliverables

### 1. Storage contract

The checked storage items cover the conversation-document prototype.
The production interface also needs the independent reads and writes below.
Keep the same backend contract tests for SQLite and a custom implementation.

- [x] No store by default. Preserve in-memory behavior without files, database
  setup, network calls or new dependencies. Make ephemeral mode explicit in
  host documentation. Never silently switch to it when a configured store fails.
- [x] Provide SQLite via the standard library. Accept a host-selected path.
  Create missing parent directories. Commit atomically and close connections
  on success and failure. Reopen from another process.
- [x] Provide a custom backend interface with create, read, conditional
  update, list by owner and conditional delete. Allow a host to call a service.
  Run the same backend tests against SQLite and an independent implementation.
- [x] Scope every operation by authenticated owner and conversation. Require
  a fresh write token on every commit. A second writer or stale delete must
  fail even after deletion and recreation. On conflict reload and review.
  A stale command cannot be transparently retried against a different step.
- [ ] Version persisted data separately from MCP response versions. Validate
  before modifying the live session. Keep previous data on failed migrations,
  reject unknown newer schemas and test corrupt data. Use plain values and a
  fixed schema. Never load executable objects from storage.
- [ ] Explain backup, retention, explicit deletion and recovery responsibilities.
  Exclude secrets, raw prompts, screenshots, search indexes and external files
  by default. Requests, tips, bindings and view data may be sensitive. Give
  the backend a place for access control, encryption and retention. Redacted
  values needed for execution must be supplied again, never guessed.

### 1a. Separate chat messages from plan storage

- [x] Give each linked message a stable reference to its conversation, plan
  and revision. Authorize every lookup, including batch reads. The host owns
  messages and ClewKit owns plan records. Keep quiet plans discoverable from
  the plan list without requiring a visible chat message.
- [ ] Use a stable operation ID across retries. Interrupt each side of a save
  independently. If only the plan survives, let the host repair the link
  or report the unlinked plan. If only the message survives, show an
  unavailable card and retry the lookup. Repairing a link must never
  synthesize another plan or execute a step.
- [ ] Test message deletion, conversation duplication and restoring the two
  stores from backups of different ages. Reconcile outstanding effects with
  the service before enabling retries. A missing receipt after a rollback
  cannot establish that a submission never happened.

### 1b. Record layout and independent writes

| Logical records | Responsibility |
|---|---|
| `conversations`, `plans` | Owner, chat membership, plan IDs, current revision per plan and summary fields |
| `plan_revisions` | Parent revision, approvals, feedback and fork origin |
| `plan_steps` | Immutable resolved definitions shared where identical |
| `revision_steps` | Occurrence ID, position, progress, bindings, outputs and `inherited_from_revision_step_id` |
| `execution_attempts` | Unique dispatch, originating revision step, inputs, outcome and external receipt |
| `questions`, `waits` | Decisions and outstanding conditions indexed by plan and external service identity |
| `events`, `view_snapshots` | Ordered changes and separately loadable host data or handles |

- [ ] Store progress on the revision step. Preserve distinct occurrences of
  the same definition, even twice in one revision. Verify that changing
  revision 2 leaves revision 1's statuses, outputs and receipt links intact.
- [x] Support row-level mutations through the plugin. Commit a changed step,
  its evidence, event and affected summary together. Preserve the separate
  durable reservation before dispatch. Never rewrite unrelated rows or
  require a conversation-wide token for every step update.
- [ ] Run concurrent writers on independent plans and independent steps.
  Verify both changes survive, counts remain correct and no events are lost.
  Competing claims on the same action must have one winner. Check prerequisites
  before dispatch. Parallel storage writes do not authorize parallel UI actions.
  SQLite serializes writers, so keep transactions short and test parallel
  commits on a backend that supports them.

### 1c. Pluggable storage CLI

Keep SQLite available without installing a provider. Support
`clew storage inspect plans.sqlite`, `clew storage stats plans.sqlite`,
`clew storage validate plans.sqlite` and
`clew storage export plans.sqlite --plan p-123`. Inspect lists scoped
summaries, stats counts records and bytes by category, validate reports
broken links and incompatible records, and export writes a selected plan
with version metadata. Default to read-only access and redact secrets.

- [x] Reserve a command namespace per registered provider. Let an installed,
  trusted provider register its own parser, flags, nested subcommands and
  callbacks. Accept registration through a host API and a Python package
  entry point. Never import code named by a saved conversation.
- [x] Exercise a test provider with
  `clew storage studio --profile local jobs inspect --job R-1234 --json`.
  Its registration callback receives the `studio` parser. It defines
  `--profile`, `jobs inspect`, `--job` and `--json`. Its selected handler
  receives parsed arguments equivalent to
  `{"profile":"local","job":"R-1234","json":true}` exactly once.
  Forward the handler's exit status. Core code must know none of these flags.
- [ ] Test help at each level, invalid arguments, conflicting provider names,
  missing dependencies, callback failures and two providers using identical
  flag names. Help and invalid input must never open storage. A broken plugin
  must leave SQLite and unrelated commands usable. Keep credentials out of
  logs and run the contract suite offline.

### 2. Identity and saved data

- [x] Assign a permanent ID to each plan and each occurrence of a step.
  Two uses of the same scenario step have different occurrence IDs. A repair
  inserted before a step changes its display number only. Preserve retained
  identities through revision. Give replacement steps fresh IDs.
- [ ] Store the original request, interpreted intents, resolved values, typed
  overrides, example defaults, deferred choices, outputs and parent record
  guards. Yesterday's "latest" remains v004 if v005 appears overnight.
- [ ] Store complete resolved steps including requirements, results, targets,
  tips, placement hints, changes, waits, repeat policy, source references and
  generated gaps. Retain enough provenance to detect an incompatible host.
  Do not depend on a current scenario to display a historical plan.
- [ ] Save proposal, approval, running state, revision feedback, rejected
  references, retained progress, parent revision, denied plans and the
  suspended run underneath a revision. Preserve previous revisions and
  completed plans when another request starts in the same conversation.
- [ ] Save question identity, text, confirmation label and tooltip, effects,
  pending gap input, wait conditions, verification evidence and failure
  guidance. Keep active issues separate from historical events.
- [x] Persist stepwise mode, automatic execution limit, run-on-approve,
  automatic continuation after waits, matching mode, navigation preference
  and explanation mode. Bind fresh drivers, models and policies on reopen.
  Current permissions and pins always win.
- [x] Expose a read-only representation that a renderer can inspect without
  invoking the planner or executing saved instructions. Maintain a small
  progress response. Include durable identity in full and compact reads.

### 2a. Multiple plans and historical cards

- [x] Model every conversation as a collection of zero or more plans.
  Exercise storage, sessions, subscriptions, MCP tools, QML cards, caches
  and background work with zero, one and several plans. Page the plan list.
  Scope commands to explicit plan and revision identities. Never pick the
  newest plan implicitly when routing a command.
- [ ] Reopen one chat with a waiting render, a paused review, a proposal and
  a running plan. Focus, visible cards, command destination and background
  waits are independent. Completing the render must not replace the focused
  plan, move widgets or answer another card's question.
- [ ] Show historical progress and outputs on expandable, read-only cards.
  Offer **View current revision**, **Restore view** and **Create revision**
  where available. A view restore changes only the permitted UI state.
  Reject stale execution controls at the backend even if a cached card
  still displays them. Require fresh review for a new revision.

### 2b. Fork a conversation and its plans

Copy the state of every included plan at the selected fork point. Give the
branch new plan IDs and independent mutable progress. Record the source
conversation, plan, revision and event position. Preserve immutable evidence
and output references without inventing an execution. Repeating the fork
request with the same operation ID must return the same branch.

| Fork boundary | Expected behavior in the new branch |
|---|---|
| After submission of R-1234 | Submission remains completed with the same job ID, attempt and receipt. No new job. |
| While waiting on R-1234 | Both branches can observe the same job. Notify each applicable wait once. Never submit twice to create separate waits. |
| After reservation, before acknowledgement | Retain the same unresolved attempt. Neither branch retries automatically. Reconcile the shared outcome. |
| Before submission | Keep the step pending. Never retroactively mark it completed. Check for a later matching submission in the shared history before allowing another. |
| During approval or repeat confirmation | Preserve the pending decision with a branch-specific question ID. An answer in one branch cannot authorize the other. |
| After a change to a material input | Keep the old receipt in history. Recheck whether its output applies to the new inputs. |

- [x] Fork while the source is advancing. Verify a consistent boundary,
  including plans introduced after the selected message being absent.
  Forking alone never dispatches work or starts automatic continuation.
- [x] Race two branches resuming the same inherited pending submission.
  Coordinate the claim by shared action origin and effective inputs across
  branches. Require an explicit decision for an intentional second dispatch.
  A branch-specific attempt ID alone cannot prevent this race.
- [ ] Revise, abandon or delete one branch. Preserve the other's records and
  receipts. Distinguish abandoning a local wait from cancelling the shared
  external job. Warn about the shared effect before cancellation and refresh
  all affected waits if the service confirms it.

### 3. Auto-run and crash safety

**Decision.** Persist automatic plans when a store is configured, even when
all steps are eligible and the inclusive step limit allows an immediate run.
The limit controls whether review is required. It is independent of storage.
A one-step submit can be the most expensive operation in the conversation.

| Situation | Save and reopen behavior |
|---|---|
| Auto-run disabled, over limit or review required | Preserve a proposal. Opening it never counts as approval. |
| One-step selection or short automatic read | Save the resolved plan and outcome. Preserve quiet presentation and expose it in history. |
| Automatic submission | Commit a unique attempt before the host sees the action. Record the receipt and output IDs. |
| Auto-run stops for input, a pin, a gap, a wait or a repeat | Show the pending card with the same question and completed prefix. |
| Run on approval or automatic continuation | Use the same persistence boundaries as manual execution. Reopening alone never triggers either. |
| Unsupported, rejected or cancelled request | Never record a successful execution or drop a previous approved plan. |
| No store | Use existing runtime safeguards. No recovery guarantee after restart. |

- [ ] Save before handing off an action, then record observed results, exact
  dispatch targets, receipts and progress. Record the difference between
  adaptation, manual completion, reuse, skip, denial and failure. Keep
  historical attempts even when a plan changes.
- [ ] Kill a subprocess before dispatch, after the durable intent, after
  the host accepts the job, and after the receipt commit. Use an external
  counter that survives process death. Refuse a second dispatch until the
  host verifies the attempt or the user explicitly authorizes another.
- [x] If persistence fails before dispatch, stop. If the action may have
  succeeded, keep an uncertain attempt. A fresh attempt requires a new ID.
  Use the existing driver attempt ID as an idempotency key where supported.
  SQLite alone cannot guarantee exactly-once behavior in a remote service.
- [ ] Race two devices on approval and on the same repeat confirmation.
  Exactly one may reserve the attempt. Disallow stale question IDs.
  Reject outdated writes even if two users picked an identical chat name.

### 3a. Signing in on a different device

- [ ] Authenticate on the new device, authorize membership in the conversation
  and derive the owner key server-side. Never accept an owner supplied by an
  agent or use a display name, plan number or MCP connection ID as a credential.
- [ ] Open the same record through a fresh worker. Read visible summaries
  with a change cursor and subscribe from that cursor. Test a change between
  reading and subscribing, missed notifications, reconnects and two tabs
  answering different revisions of the same question.
- [ ] Look up outstanding job IDs using current permissions. A job may still
  be running, have completed or failed, be missing, or be inaccessible. Show
  the current evidence. If the result cannot be verified, keep the attempt
  unresolved. A timeout cannot justify a second submission.
- [ ] Separate reading history from executing actions. When a widget or record
  disappears, keep the explanation readable and disable unsafe actions.
  Exercise access revocation while offline and account switching on one device.
- [ ] Verify a three-day gap with a controlled clock, including expired session
  credentials, retention expiry and a renamed or withdrawn scenario. Reconnect
  with fresh credentials. Never serialize an old login token in plan data.

### 3b. Refresh stale cards across devices

- [x] Track a state version for each independently cached record. Completing
  a step advances the state version within its revision. Revising a plan also
  changes its current revision ID. Keep both distinct from format versions.
- [ ] Computer A caches revision 4. Computer B completes a step, then creates
  revision 5. A refreshes changed visible summaries and marks unseen details
  stale. On expansion fetch only stale data. A card linked to revision 4
  stays on revision 4 with a link to revision 5. A live current-plan view
  follows revision 5. Never silently retarget an action.
- [ ] Revalidate on reconnect, on focus after missed updates and before
  mutation. Test duplicate and out-of-order notifications, an expired cursor
  and a delayed response arriving after a newer one. Reject stale commands
  atomically and show the current decision. Unchanged reads need no new body.

### 4. Host-defined visual storage

- [x] Let the host provide JSON data or durable references to its own backend.
  Keep the core independent of Qt. Test a host with no visual adapter too.
- [ ] Save the current screen and historical views separately. Preserve the
  starting view, views after steps, first previews, guidance, review edits,
  display mode and card history. Restore handle mappings without Python
  object IDs. Make unavailable views explicit.
- [ ] For QML-test, restore the selected records, filter, playback, dock area,
  tabs, scroll offsets, visibility and expanded/collapsed controls. Preserve
  user locks and validate records before changing any widgets. Do not restore
  an old copy of a database or job queue when visiting an earlier view.
- [ ] Persist the demo host's live simulated records separately from historical
  views. For real services query current records by stable ID. A completed
  job stays completed. Verify user-visible state with a fresh Qt application,
  not just equality of two JSON objects.
- [ ] Render the same chat card, decisions and available controls after a
  restart. Successful quiet commands stay quiet. A lost or inaccessible
  snapshot must leave readable plan history and a safe recovery action.
- [ ] Add desktop configuration, document defaults, and make clearing chat
  distinct from explicitly deleting durable data.

### 4a. Localize damage and show recovery in the UI

- [ ] Damage one field, step, snapshot, receipt, revision and plan in separate
  fixtures. Validate each independently. Retry a clean read or recover from
  a verified copy of the same record and version. Preserve damaged originals
  for diagnosis and never infer consent, outputs or success from missing data.
- [ ] If recovery fails, return a scoped diagnostic with stable identifiers,
  a reason and safe available actions. Render it in the affected QML card or
  step row. Verify the actual text, disabled controls and working navigation
  in a fresh process. Keep unrelated steps, plans and chat messages readable.

| Condition | Example widget text | Safe behavior |
|---|---|---|
| Corrupt plan | “We couldn't recover this plan because its saved data is damaged.” | Offer Retry and report details. Disable execution. |
| Corrupt step | “We couldn't recover step 4. Its saved data is damaged.” | Keep the row in place. Block actions depending on it. |
| Missing receipt | “We can't verify whether the job was submitted.” | Offer Check job. Never retry automatically. |
| Missing snapshot | “The saved view is unavailable.” | Disable that restore. Keep progress visible. |
| Damaged optional tip | “Tip unavailable.” | Preserve valid instructions and omit the broken tip. |
| Service offline | “Can't reach plan storage. Try again when connected.” | Keep ordinary chat usable. Avoid reporting corruption. |

### 4b. Retention, deletion and format compatibility

- [ ] Preserve summaries, definitions, revisions and safety evidence by default.
  Make snapshot and diagnostic retention host-configurable. Expire temporary
  previews and evict caches independently. Show a dry-run report with affected
  records and bytes. Test cleanup interrupted halfway and repeated safely.
- [ ] Delete one branch while another still references steps, views, receipts
  or waits. Remove shared data only after checking remaining references and
  retention rules. Test cleanup racing a fork and prevent delayed events or
  cached writes from recreating an erased chat.
- [ ] Persist independent major, minor and patch versions for the database,
  saved plan records, host snapshots and scenario sources. Record the MCP
  response version separately when storing a response. Preserve existing
  wire version numbers. Track which reader and writer versions are compatible.
- [ ] Test older records, additive fields, unknown required fields, unsupported
  major versions, mixed host versions and interrupted migrations. Back up
  before upgrading and verify rollback. Keep compatible history readable.
  Verify target and action compatibility before execution after an upgrade.

### 5. Integration and verification

For each row, checkpoint at the indicated boundary, discard all runtime
objects, open a fresh session and compare IDs, display state, live effects
and ability to continue. Keep the original tests as the no-store baseline.
Use actual process exits for dispatch and Qt recovery. No paid model or
network access is necessary.

| Existing coverage | Additional persistence cases |
|---|---|
| test_plan_review, test_deferred_slots | Unbound, example, typed and resolved slots, correction, approval, denied and reapproved plans, discard a revision and recover its parent |
| test_short_plan_auto_run | Zero, one, exact limit, over limit, uncertain match, completed quiet run, interruption and a second request |
| test_c3, test_c5, test_gap_issues | Skip, manual action, adaptation, inserted prerequisite, pending gap, missing input and broken requirements after a screen change |
| test_plan_views, test_render_history, test_step_layouts | Original and preview views, repeat restoration, deleted target, pin, layout choice, collapsed panel, revision and prior job |
| test_repeat_guard | Before/after dispatch, unknown outcome, same/different inputs, receipt reuse, stale decision, two workers and lost acknowledgement |
| test_external_waits, test_authored_wait_unittest | Completion while away, failed job, unrelated event, background plan, stale revision, no automatic dispatch on load |
| test_plan_response, test_mcp_plan_resources, test_tool_issues | Read and subscribe over a new connection, durable ID, compact/full agreement, no replay of old events |
| test_request_issues, test_route_issues | Uncovered intent, pin, invalid record, archived rejection and no prefix execution |
| test_qml_plan_card and QML-test test_plan_review | Render old revisions and pending controls, inspect tips, click Keep paused, prevent duplicate jobs |
| QML-test test_return_to_work, test_detours, test_visibility | Close and relaunch, restore actual controls, check live pins, selected IDs, expanded and collapsed widgets, resume after a pause |
| test_telemetry, test_offline | Trace storage and plugin calls without contents, no network, no downloads |
| New store contract tests | Isolation, concurrent writes, loss of storage, malformed data, migration, delete/recreate, no-store parity |

### 5a. Load only the plan data the chat needs

The host owns the transcript. Each plan message identifies a plan and the
revision shown in that message. Opening the chat should let the user read
and scroll recent messages before ClewKit loads any earlier workflow.
Displaying a card must never resume execution or restore a workspace.

Run these checks against SQLite and a separate host backend with a cold
cache. Count reads inside the backend as well as calls from the host.
Reading and decompressing an entire conversation to return a small summary
would fail these checks. The single-document prototype is the baseline.

- [ ] **Open a long chat.** Seed 1,000 historical plans with several revisions
  each. Opening the latest messages loads zero historical step definitions,
  execution histories or UI snapshots.
- [x] **Display five cards.** Load all five visible plan and revision summaries
  in one batched request. Verify titles, status, step counts, current position
  and pending-question indicators. Include two revisions of the same plan
  and check that each card shows its own progress.
- [x] **Expand one card.** Fetch only that revision's ordered step IDs, titles
  and statuses. Leave other revisions, detailed instructions, attempts and
  snapshots unloaded.
- [x] **Restore one step.** Fetch only the requested step's snapshot. Verify
  the displayed controls and that no other snapshot was read or restored.
- [ ] **Scroll through history.** Scroll to the oldest message and back
  twice. Verify that offscreen data is released as it leaves the configured
  cache, memory stays bounded and evicted cards reload correctly.
- [ ] **Finish a job offscreen.** Deliver a completion event while its plan
  is unloaded. Find the outstanding wait by owner and external job ID,
  update the correct revision and notify the host without scanning plan
  bodies. Verify readiness on the next display and no duplicate submission.
- [ ] **Resume safely without opening history.** Resume a revision that
  inherited a completed submission. Load the execution state and necessary
  evidence even if earlier cards were never displayed. Verify safe reuse
  when supported and a repeat prompt when the evidence is insufficient.
  Opening or resuming the plan alone must never submit a second job.
- [ ] **Isolate the selected chat.** Add unrelated conversations and owners,
  then repeat the same opening request. Verify it requires no enumeration
  of previous conversations, plans or revisions and reads no unrelated
  records. Keep the visible messages and cards identical for comparison.

Measure database queries and rows read, backend requests, bytes read and
transferred, and peak memory for each stage. Record memory after scrolling
and eviction. Time the first usable chat from selecting the conversation
until recent messages are visible and scrolling accepts input. Time the
first visible card summaries separately. Compare the same visible messages
with small and large histories and report host transcript costs separately
from ClewKit storage costs.

### 6. Measure rather than extrapolate

PR 2 introduces repeatable fixtures and counters. PRs 3 and 4 extend them
as real execution and recovery become available. For PR 5 run the same
workloads on its immediate parent and its head with the same backend,
data, cache conditions and machine. Include both commit IDs, commands,
absolute values and deltas in the PR description. Report regressions too.

| Workload | Required evidence |
|---|---|
| Open a chat with 1,000 plans, display five cards, expand one historical plan | Separate results per stage for first usable display, rows and bytes read, backend round trips, MCP bytes and peak memory |
| Complete steps 1 and 999 of a 1,000-step plan | Rows and bytes read and written, transaction retries and latency at each position |
| Revise one step of 1,000 | Changed rows, duplicated definitions and file growth |
| Restore one snapshot and browse 100 revisions | Snapshot fetches, backend requests, latency and memory after eviction |
| Accumulate 10,000 completed automatic plans | Storage growth, write volume and cost of opening the next chat |

Measure database I/O separately from serialized payloads and file growth.
Report unavailable counters explicitly. Add deterministic CI assertions
for records accessed, untouched rows and bounded requests. Run timing
comparisons locally without machine-dependent pass thresholds. Each later
PR includes evidence for any performance claims it introduces.

- [x] Measure 5, 20, 50 and 100 steps, plus a one-step quiet run. Compare
  no store, SQLite and a custom backend. Use the same commands and final
  outcomes, without model grading. Include a revision and a repeated read.
- [ ] Report bytes of uncompressed UTF-8 JSON, stored payload, whole database
  including page overhead, and host view data separately. Distinguish one
  new database from marginal cost across many conversations. Include both
  repeated controls and distinct values. Measure write count, time to save
  and reopen and any history growth. Keep MCP transport size separate.
- [x] Avoid saving a complete new permanent copy after every step. Preserve
  receipts and immutable revisions, share or compress repeated data and
  measure the cost of refreshing the current checkpoint. Never remove a
  safety-critical write to improve a benchmark.
- [ ] Compare completing steps 1 and 999 in the same 1,000-step workload.
  Revise one step, browse 100 revisions, restore one snapshot and accumulate
  10,000 completed automatic plans. Report rows and bytes changed per action,
  duplicated definitions, storage growth, peak memory and latency. Compare
  sequential and concurrent independent writers, including conflicts and
  transaction retries. Check that unrelated rows remain untouched.

Release evidence belongs with the tests and measured results. Keep this
checklist current and document only implemented behavior in the design guide.


### Stack check 1

Use tests/test_workflows.py to compare an in-memory plan with the same plan over MCP.

### Stack check 2

Run python -m benchmarks.storage_rows. The seeded full write of 1,000 records sent 48,884 uncompressed bytes including 999 unchanged rows. This measures inputs to commit, excluding SQLite page overhead.

### Stack check 3

tests/test_durable_plans.py opens two independent workflows from fresh MCP and Python clients against two stores. QML-test tests/test_saved_chat.py passed with a fresh application in each child process.

### Stack check 4

96 targeted tests passed, including process exits before and after a simulated submission and after committing the receipt. With src and tests on PYTHONPATH run python -m benchmarks.workflow_io for the 1,000-step write baseline.

### Stack check 5

Windows comparison with PR 4, src and tests from each checkout, same benchmark scripts.
A cold five-card page from 1,000 seeded one-step workflows read 22,165 vs 910
uncompressed payload bytes, took 41.35 vs 7.23 ms and peaked at 335,213 vs
75,171 traced Python bytes. Compact list response content grew from 1,096 to
1,181 bytes including state versions. Step 1 of 1,000 wrote 4,546,366 vs
5,416 logical bytes (224.1 vs 501.0 ms), step 999 wrote 4,542,168 vs 9,330
(222.1 vs 435.1 ms). Both used three commits, three vs eighteen payload
rows. These single runs exclude seeding, SQLite page writes, transport framing
and model calls. The sparse update reduces payload but regresses elapsed time.

### Stack check 6

85 tests passed including a second SQLite worker delivering a real resource update to an MCP client. The monitor polls a token map for the scoped chat.

### Stack check 7

Fork the current versions of explicit plan IDs. Arbitrary message-time rewind requires the host to retain the corresponding snapshot. Test branch independence and the shared claim guard in tests/test_durable_plans.py.

### Stack check 8

144 focused checks passed including real QML retry clicks, a Python and MCP race, a selective snapshot read with full hydration disabled, indexed waits and migration into a new file. Host login and retention policy require host-level verification.

## Local evidence and remaining work

[The persistence tests](../tests/test_durable_plans.py) exercise SQLite and
an independent in-memory implementation of the host interface. They cover
quiet completion, a stale repeat answer, retained IDs, denial and reapproval,
a removed scenario, schema rejection and storage failure. Two subprocesses
exit inside the driver on either side of the simulated external effect.
Both reopen with an unknown outcome and no automatic retry. An interrupted
driver also leaves that evidence intact across a later shutdown checkpoint.
A third child exits after committing the receipt. Reopening preserves completion.

QML-test's `tests/test_saved_chat.py` launches two desktop processes. The
second displays the original pending repeat question and collapsed notes
panel for the same selected shot. Choosing **Keep paused** leaves one job.
This uses simulated records and a local
database. A web service, a second physical device and arbitrary host
widgets remain outside this test.

### Storage measurements

Put src and tests on PYTHONPATH and run `python -m benchmarks.plan_storage`.
Each row uses one plan, different shots, a driver with no external effects
and no UI adapter or model. Elapsed times include execution and all saves.
The host backend is an in-process dictionary with conditional writes.
Reopen creates a fresh session and reads the whole plan. Each result is a
single Windows run. Short runs are sensitive to startup and disk latency.

| Steps | No store ms | Host ms | SQLite ms | SQLite reopen ms | Saves |
|---:|---:|---:|---:|---:|---:|
| 1 | 6.0 | 2.3 | 63.6 | 4.4 | 4 |
| 5 | 2.2 | 10.7 | 227.0 | 12.0 | 12 |
| 20 | 8.0 | 71.1 | 1,013.2 | 10.7 | 42 |
| 50 | 26.7 | 423.4 | 2,954.9 | 18.5 | 102 |
| 100 | 71.5 | 1,329.2 | 7,693.5 | 36.7 | 203 |

| Steps | UTF-8 JSON bytes | One compressed document | Compressed SQLite rows | New file bytes |
|---:|---:|---:|---:|---:|
| 1 | 4,126 | 1,358 | 3,316 | 73,728 |
| 5 | 13,018 | 1,977 | 10,533 | 73,728 |
| 20 | 46,404 | 4,097 | 37,521 | 122,880 |
| 50 | 113,214 | 9,418 | 91,664 | 200,704 |
| 100 | 224,707 | 17,419 | 181,547 | 327,680 |

Whole-document compression uses zlib level 3 on the same JSON for comparison.
Separate rows permit individual reads but compress less efficiently. Repeating
the same shot 50 times used 91,509 bytes of row payload. The new file includes
indexes and free pages. A separate card benchmark seeded 10,000 copies of a
completed plan in a 59,666,432-byte file. Five summaries took 40.24 ms, 910
uncompressed payload bytes and 75,975 peak traced Python bytes. These copies
measure paging only. They do not simulate 10,000 independent executions.

For a two-step proposal revised without rejections, revisions 1, 10 and 100
used 7,120, 38,209 and 349,342 JSON bytes. SQLite files were 73,728, 94,208
and 262,144 bytes. The corresponding revision calls took 19.5, 24.5 and
61.7 ms. Ten reads at each checkpoint left both backend tokens unchanged.
No remote network, physical page I/O or model latency is included.

Unchecked acceptance cases require further evidence or implementation.
In particular the desktop adapter uses a single saved session, server
authorization is supplied by the host, and document-only providers need
extra capabilities for sparse access and atomic forks. Full session restore
still loads the selected plan's archive. Sparse writes still scan that plan.

### Recovery checks on the combined stack

Run `python -m pytest tests/test_durable_plans.py tests/test_storage_cli.py`.
The tests use separate MCP connections, SQLite handles and Python workers.
They drop the result of a completed MCP create call and retry the same
operation from another worker. A controlled clock expires a login during
three days away. The host denies a former member access even after login.
Restoring membership recovers the same repeat question without a dispatch.
This models authorization through the host callback. It does not exercise
a live identity provider, automatic retention or a remote render service.

A concurrent source update during a two-plan fork leaves no partial branch.
Deleting a source after a successful fork preserves the branch receipt.
Parallel approvals share one external attempt. Damage to each of the plan,
revision, definition, progress, snapshot, event and attempt partitions blocks
execution. Readable summaries remain separately accessible. Recovery from
a backup still requires the host to verify the current external outcome.
