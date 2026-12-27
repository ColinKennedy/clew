# Durable conversations

## Live plan selection

Create a `clew.workflows.PlanBook` with a factory accepting a new plan ID
and returning fresh version 2 PlanTools. Call `propose(request)`, then
`summaries(offset=0, limit=25)` and `open(plan_id)`. Each approved run
has its own session. One-based step numbers are for display. The plan
and occurrence IDs follow retained steps through revisions. Live sessions
need no database. HostState.capture returns JSON and reopen restores it.
The QML card disables actions when browsing an earlier version.

On a server scoped by the host to one authorized chat, use
`clew.mcp_server.register_book(server, book)`. Clients call `create_plan`,
`list_plans` (offset starts at zero and limit accepts 1–100) and
`plan_command` with the ID, revision, planning action and named arguments.
Each selection applies to one call. Never share a book across accounts.
See [the two-client boundary](../../tests/test_workflows.py).

## Storage providers

The host chooses whether to save plans, which storage provider to use and
who can access the data. ClewKit calls the provider when a plan needs
saving or reopening. It has no login or identity service.

`Conversation(owner, chat, slot)` identifies a record. A local app can use
`Conversation("desktop", "review")` without a login. A shared service must
check access before supplying a key. Knowing a key proves no permission.

Use `clew.persistence.SQLitePlanStore(path)` for a private database.
A fresh token guards each write, including after deletion and
recreation. A service implements PlanStore for documents and RowStore for
partitioned reads and atomic changes. SQLite uses a composite key per
record and removes child rows with their parent. Compression provides no
encryption. Protect the file, exports and backups as user data.

Run `clew storage inspect FILE`, `stats FILE`, `validate FILE` or
`export FILE --plan ID` against a local file. Use `--owner` and `--chat`
to narrow inspection and export. These commands open SQLite read-only.
Treat even redacted exports as sensitive.

An installed provider registers an argparse callback in the `clew.storage`
entry point group. The entry name becomes its command. The callback
registers nested commands and sets a handler taking the parsed namespace
and returning an exit code. Applications can also supply providers to
`clew.storage_cli.storage_main(argv, providers)`. The [test provider](../../tests/test_storage_cli.py)
accepts `clew storage studio --profile local jobs inspect --job R-1234 --json`.

## Do I need a plan store?

**ClewKit works in memory by default.** Planning, review, execution,
navigation and repeat protection all work without configuring a database.
An optional store extends those capabilities across sessions. Use one
when a new process must know what the user approved, what already ran
or which question is still open.

For example, a user submits job R-1234 and signs out. The farm still has
the job. If the website reconnects to the same live ClewKit session, its
repeat warning still works in memory. If the website creates a new session,
the chat transcript alone cannot tell ClewKit which attempt to check.
A saved session can recover the pending decision without submitting again.

## Feature support

**No store** means the host keeps no independent copy of ClewKit state.
**Durable store** means SQLite or a host backend that retains committed
records and is reachable by the new session. ✓ means the feature is
supported with the stated host capabilities. ✗ means that configuration
cannot provide it on its own.

| Live session features | No store | Durable store |
|---|:---:|:---:|
| Match scenarios, synthesize plans and report rejected requests | ✓ | ✓ |
| Propose, bind values, revise, approve, deny and reapprove | ✓ | ✓ |
| Run eligible short plans automatically | ✓ | ✓ |
| Display a plan card and read full or compact status | ✓ | ✓ |
| Pause, take a detour, jump and resume in the same session | ✓ | ✓ |
| Preview or restore an earlier view with a live host view provider | ✓ | ✓ |
| Warn before repeating a protected action in the same session | ✓ | ✓ |
| Wait for a job and handle a result delivered to a live session | ✓ | ✓ |
| Route job updates across several live plans registered with `ExternalWaits` | ✓ | ✓ |
| Reconnect to the same session while the host keeps it alive | ✓ | ✓ |

| Persistence and recovery | No store | Durable store |
|---|:---:|:---:|
| Get plan and step occurrence IDs in version 2 responses | ✓ | ✓ |
| Reopen the last saved proposal, progress and pending question in a fresh process | ✗ | ✓ |
| Recover a quiet automatic plan whose chat card was hidden | ✗ | ✓ |
| Recover a saved wait and check the service again through the host | ✗ | ✓ |
| Recognize an interrupted dispatch after a crash and withhold automatic retry | ✗ | ✓ |
| Reject a stale writer updating the same saved conversation | ✗ | ✓ |
| Restore saved controls after restart with a compatible host state adapter | ✗ | ✓ |
| Fetch historical summaries independently with SQLite | ✗ | ✓ |
| Fork selected saved workflows with SQLite | ✗ | ✓ |
| Reopen on another device through an authenticated host with shared storage | ✗ | ✓ |

| Current limitations | No store | Durable store |
|---|:---:|:---:|
| Monitor the farm while every worker is stopped | ✗ | ✗ |
| Guarantee exactly one external submission without cooperation from the service | ✗ | ✗ |

The host can store and display old chat messages in either mode. A copy
of a plan card is enough to show what the user saw. It cannot authorize
an action or recreate a running session. Likewise, `TrackerState.to_dict()`
and `from_dict()` work without a plan store. A host that saves that data
itself owns its persistence and still needs the proposal, session settings
and view data for a complete restore.

The host can already run several live plans by keeping a separate session
for each and registering each with `ExternalWaits` under a host-supplied ID.
Each independently persisted session needs its own storage key.
In-memory IDs live as long as their session. A durable session reads one workflow document when it opens.
It restores the current workflow and keeps archived records for inspection.
It does not independently load and run every historical plan. A local
SQLite file stays on its device unless the host makes it available through
a service.

## Choose storage

- Omit `store` and `conversation` for in-memory use. A process exit loses
  that session. This is the default.
- Pass `store=SQLitePlanStore(path)` and
  `conversation=Conversation(owner, chat)` for a local file. These types
  live in `clew.persistence`. Every new session needs access to the file.
  Keep the database in a private, persistent directory. Compression provides
  no encryption.
- Implement `PlanStore` for a service shared by multiple workers.
  Authenticate the caller and authorize access to the chat on every request.
  The host supplies stable account and chat IDs. A new browser session or
  MCP connection can open the same conversation through the service.

A provider may implement `save_checkpoint(key, checkpoint, expected)` with
the same token checks as `save`. It receives a borrowed JSON-compatible
mapping and must leave it unchanged. SQLite partitions this mapping directly
to avoid encoding and parsing the entire document on each write. Document
providers still receive JSON through `save` by default.

A backend loads a `SavedConversation` or returns `None` for a missing record.
Its `save(key, document, expected)` creates a record only when the expected
token is absent and the key is unused. Updates and `delete(key, expected)`
check the token atomically. Every successful write returns a fresh token.
On `StaleConversation`, reopen and review the latest state before acting.
`list_chats(owner)` returns chat IDs for that owner. The host controls
retention, backup, restore and deletion. Closing a chat leaves the file intact.

## What comes back

A host reopens a plan by giving a new `Session` the same store and
conversation key. Opening a session loads saved data without starting a
plan. The host creates fresh drivers and supplies its current permissions.

`store.load(key)` returns the saved document when present. Its `read()`
method decodes JSON for inspection without a driver. The document contains
a schema version, current state, archived revisions and an event history.
It can include user text, bindings, step targets, decisions and host records.
Protect backups as carefully as the live store. An unsupported schema
prevents reopening. Preserve the original file for recovery.

For an interactive card use `PlanTools(session).show_plan()` with the default
response format. A durable plan has a plan ID and each occurrence has its own
step ID. The host can use the compact status read to track progress.
The host provides `host_state` when it also needs to save the screen.
Its `capture()` returns JSON data or durable references. Its `reopen(data)`
reconstructs the host's current view and any handles used for earlier views.
Use `session.checkpoint()` to save host changes between commands. A host that
keeps snapshots elsewhere also maintains their availability and permissions.

## Automatic plans and interrupted actions

The auto-run limit controls review. A configured store also saves short
automatic plans. A successful one-step selection can stay quiet in chat.
Before dispatch, the session commits an attempt ID and an uncertain outcome.
After verification it saves the result. An interruption between those writes
can mean the job already exists. Check the external service before retrying.
A host can use the attempt ID to prevent duplicate submissions. SQLite cannot
commit a remote job and the local checkpoint as one transaction.

See the [restart tests](../../tests/test_durable_plans.py) for executable
examples of both stores and abrupt process exits.

## Opening saved plans

For a durable PlanBook supply `store` and `conversation` as keywords.
Its factory returns PlanTools for a fresh Session using the same store
and a Conversation whose owner and chat match the book and whose slot
is the plan ID supplied to the factory. Use a dedicated slot per workflow.
The desktop test uses a single default slot per local chat. The host
owns authentication and the lifetime of records outside the plan. A stale
writer must reload before acting. CLI export includes archived revisions
and host references. Use the [mixed-client fixture](../../tests/test_durable_plans.py)
to exercise the same data through Python and MCP.

## Reconcile external work

When a host learns about work during a disconnect, pass its fresh
`ObservedState` to `Session.reconcile`. It checks [manual progress](observed-progress.md)
across pending steps and updates waits with matching facts. A resume offer
requires a separate decision. Hosts using an MCP
server can supply this evidence on the host side and render the resulting
question through plan_status. Do not take a model's assertion as a receipt.
`clew storage inspect` reports attempts, unmatched dispatches and waits.
An unmatched dispatch requires investigation. It may already have taken
effect. Validate checks that each verification refers to a dispatch.

## Read-only QML history

`PlanHistory` in `ClewKit 1.0` browses saved cards without selecting a live
plan. The host supplies the message count as `total` and changes `scopeKey`
when switching conversations. Call `refresh()` after replacing references
or receiving a version change. A new scope clears the previous selection.

- On `summariesRequested(ticket, offset, limit)`, slice the ordered message
  references to the requested window. Pass their IDs and history positions
  to `book.summaries(slots=ids, positions=positions, limit=limit)` in that
  order. Use a null position to request the current saved card.
- On `stepsRequested(ticket, planId, position, offset, limit)`, read
  `book.history(planId, "steps", position, offset, limit)`. Each page
  contains at most 25 step summaries.
- Perform storage work outside the GUI thread. On the GUI thread pass
  `receive(ticket, rows)`, or `receive(ticket, null)` on failure. A request
  for an older scroll position or conversation cannot replace the current
  view. Retry repeats the read. The host controls access to each request.

The list retains a single window of summaries and one page of steps.
Opening a card sends no execution, restore or approval command.
[Qt tests](../../tests/test_plan_history_ui.py) exercise scrolling, stale
replies, failed reads and browsing two saved states of the same workflow.

## History pages

SQLite stores the current summary separately from definitions, revision
steps, attempts, views and events. `PlanBook.summaries(slots=ids)` and
`list_plans` read up to 100 visible cards at once. Use `PlanBook.history`
or the `plan_history` tool with a plan ID and section `revisions`, `steps`,
`details` or `events`. Pass a history position from the revision list
(default 0), offset (0) and limit (25, maximum 100) per call. These reads
do not restore views. A custom provider supplies page and summaries
methods for this optimization. A document-only provider derives pages from the selected saved documents. Scoped `clew storage inspect FILE --owner O --chat C`
pages summaries with the same offset and limit.

SQLite compares records with its last checkpoint before committing changed
rows. It keeps at most eight checkpoint entries. Rebuilding records still
walks the full document and can increase execution latency. Measure with
[card_reads](../../benchmarks/card_reads.py) and
[workflow_io](../../benchmarks/workflow_io.py) with src and tests on PYTHONPATH.

## Worker synchronization

Use a separate register_book server per authorized chat. Read or subscribe
to `clew://plans/versions` for opaque change tokens. The listener checks
for committed changes once a second while connected. Read again after
subscribing or reconnecting. Python callers can pass a known map from
`PlanBook.versions()` to `updates`. Re-read affected cards after a change.
Versions are compared for equality and are independent of revision numbers.

Pass the optional `state_version` string from the latest read to
`plan_command` for a conditional operation. Omission checks the revision
only at routing time. `create_plan` and `plan_command` accept an optional
unique `operation_id` string for one logical request. Reuse it only on retry.
A repeated saved request reads the current outcome. No ID means a fresh
call. The host scopes and authorizes every client, including subscriptions.
Inspect reports state versions. The [restart suite](../../tests/test_durable_plans.py)
covers missed replies and updates from a second worker.

## Forking current plans

The optional [ACP wrappers](../planning.md#connect-an-acp-client) forward successful
fork and resume requests to the host callbacks. A failed plan publication
retains the new session ID for repair. See the [adapter tests](../../tests/test_acp.py).

The [host's session handler](../planning.md#fork-a-chat-and-its-plans)
coordinates the chat fork and the plan fork. ClewKit has no subscription
to chat lifecycle events. The host saves the returned ID mapping with the
child messages before enabling their controls.

[`SessionHooks`](../planning.md#register-host-session-hooks) uses the last
retained message per selected plan. Reconnecting reads only the visible
summaries. Denied workflows retain their plan identity and paused progress
so the child can reapprove its own copy. The [session tests](../../tests/test_session_hooks.py)
cover retries across workers and the boundary between the chat and plan stores.

Call `PlanBook.fork(operation_id, plans, destination=other_book)` to copy
the selected current versions as one transaction. Both books must use
the same authorized owner and store instance. The optional destination
defaults to the source book. MCP `fork_plans` takes `plan_ids` and an
`operation_id` and branches inside the caller's chat. Retrying the same
operation with the same selection returns the same IDs. No step runs.
The host selects which chat messages and plan references belong in a fork.
The optional [`complete_session_fork` tool](../planning.md#finish-a-chat-fork-over-mcp)
uses the registered source and the same host callbacks as Python.
[Transport tests](../../tests/test_mcp_session_hooks.py) exercise discovery,
retries and access failures.
Call `book.link(plan_id, message_id)` or `link_plan` to keep a checkpoint
at a message boundary. Use the optional `messages` mapping on `fork` or
`fork_plans` to select the saved message for each source plan. Links keep
an extra history entry. Use them at branch points, never for status polls.

A copied submission keeps its receipt. The new plan has independent
progress and fresh question IDs. SQLite checks a shared claim for a
protected occurrence, its input values and preceding attempt. When two
pending branches compete, the loser can check the existing attempt.
Inspect shows the origin and source version. A custom provider needs
atomic fork_many and matching claim enforcement before enabling forks.
The [branch tests](../../tests/test_durable_plans.py) cover pending and
completed jobs. The host still controls cancellation of an external job.

## Recovery and maintenance

Use `clew storage migrate OLD --to NEW` to create a separate checked copy.
It accepts the original clew_chats prototype and database versions 1 and 2.
Opening or migrating a file checks its SQLite version against the expected
tables. A prototype needs `clew_chats`. Both row formats require
`conversations` and the plan record tables. An empty file can initialize
a new store but cannot serve as a migration source. The document schema
inside a compressed record has its own integer version.
See the [format checks](../../tests/test_database_versions.py).

New SQLite files use version 2. Its rows use a fixed zlib dictionary of
schema fragments shipped with the reader. Each row decompresses independently
without consulting other workflows. Existing version 1 files keep their
original encoding until migration. The copy retains write tokens and claims.
Older readers reject version 2 files. The portable JSON format is unchanged.
The destination must be new. Keep the original until a host restore drill
verifies current records and external service outcomes. Check for outstanding
submissions with the service before resuming a backup.

Run `clew storage cleanup FILE --owner OWNER --chat CHAT --plan ID` to
preview the disposable preview count, removed rows and logical bytes.
Add `--apply` to remove preview references for that workflow. Run views
and submission evidence remain. Retention for external snapshots and
backups belongs to the host. Close active editors before maintenance.

PlanBook.command returns a scoped read failure for damaged steps and plans.
The QML card displays the problem. Its Retry button emits
`recoveryRequested(planId, revision)` to let the host repeat the read.
The card cannot dispatch a step while unavailable. A transport outage
needs a later read. Do not use an empty replacement database as a fallback.

The host can call `book.waiting(fact)` for an exact service result and
`book.snapshot(plan_id, position, step_key)` for a single saved view.
Preview and snapshot payloads stay host-side. The `attempts` history
section contains receipt and attempt evidence. All history settings
apply to that read only. See [QML recovery tests](../../tests/test_qml_plan_card.py)
and [mixed-client and failure tests](../../tests/test_durable_plans.py).

### Five cards from different points in history

Pass `slots` and `positions` together to MCP `list_plans` or Python
`PlanBook.summaries`. For example, slots `["A", "A", "B"]` with positions
`[0, null, 2]` reads the first saved state of A, current A and the third
saved state of B in that order. Use tuples in Python and `None` for null.
Positions are zero-based history entries, including message checkpoints.
Omitting positions selects current plans. The setting applies to one read.
Supply at most 100 IDs and an equal number of positions. Offset and limit
apply to the requested list. An unavailable entry retains its place.
SQLite fetches the summaries in one query. Document providers can implement
`cards(key, selections)` for a batched read. Otherwise ClewKit loads the
selected documents. This read never opens a session or restores a view.

### Provider retention policy

Only the host requests maintenance. The optional `RetentionStore` contract
adds `cleanup(key, expected, apply=False)` to `PlanStore`. The provider
chooses which records qualify, returns its own counts on preview and
checks the version before applying changes. A provider can reject cleanup
and `delete(key, expected)` with `PermissionError` during a retention hold.
ClewKit has no expiry timer. Closing a chat and signing out request neither
operation. Administrative recovery and deletion are absent from MCP.

### Recovering one SQLite plan

Stop writers. Run `clew storage recover LIVE --backup TRUSTED --to NEW
--owner OWNER --chat CHAT --plan ID` with a trusted backup. Omit
`--plan` only for the desktop default slot. The command copies the live
database into a new file and recovers only the specified record. The
backup must match the stored owner, chat, slot and exact write token.
A backup predating a later decision cannot supply evidence for it.
Repaired records receive a new token. The live file and backup stay
unchanged. Verify the copy before switching the host to it.

This requires a readable SQLite database and version index. If no matching
backup exists, the affected plan stays unavailable. Never use a missing
receipt as permission to submit again.
