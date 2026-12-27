# Connecting host sessions to ClewKit plans

## What the user should see

An artist submits job R-1234 in chat A, then forks at a message that
shows the pending job. Chat B opens with its own working plan card,
waiting on R-1234. Approving, revising or dismissing a card in B cannot
change A. Forking before submission shows the earlier step and retains
the shared protection against submitting twice. Signing back into A
instead reopens its existing IDs.

[Durable plans](durable-plans.md) covers the storage and execution contracts.
This plan covers the handoff between the chat service and those contracts.
The host authenticates users, controls which messages were copied, persists
chat records and decides retention. ClewKit never infers lineage from a
prompt, a transport connection, matching titles or a reused plan ID.

## Review units

Each change has its own PR. Neither protocol adapter requires the other.

1. **Adopter guide.** Show a Python fork between two chats with a shared
   store, retained message checkpoints, ID remapping and a lost-response
   retry. Document the existing same-chat scope of MCP `fork_plans`.
2. **Shared Python session hooks.** Offer one object the host registers at
   its session boundary. Resolve authorized books, link plans when messages
   become branchable, restore visible summaries on reconnect and complete a
   confirmed fork. Centralize selection, copying, remapping and retries.
   Keep the core free of protocol SDK dependencies. Publish the host
   integration checklist with this PR.
3. **ACP adapter.** Wrap the Python client's optional `fork_session` once.
   Preserve request options, response type and provider errors. After a
   successful response, use the source session ID and the returned child
   ID to complete the same host operation. Support clients passing IDs by
   keyword or position. Keep synchronous storage work off the event loop.
   A host using a different ACP transport can call the shared hooks itself.
4. **MCP adapter.** Register a separate, opt-in completion tool on a
   conversation-scoped server. Derive the source from the server and
   resolve the confirmed child through the host. The caller cannot submit
   an owner, source, arbitrary plan selection, or checkpoint override.
   Keep `fork_plans` unchanged. Test the published schema and real in-process
   tool calls, including unavailable destinations and retries.

## Integration contract

- Configure a resolver from trusted chat IDs to `PlanBook` instances.
  All source and child books share one authorized owner and one instance
  of a fork-capable store. Recheck access on use. Reject aliases to the
  same chat, mismatched identities and missing authorization.
- At a branchable message, retain the relevant plans with `PlanBook.link`.
  Reuse the same message ID on retry. Store the message-to-plan references
  with the chat. Link only changed cards when possible. Polling status,
  drawing a widget or replaying old messages never creates checkpoints.
- On reconnect, read summaries for visible IDs only. No visible cards
  means no plan loads. Load details, views and history on demand. Never
  invoke the planner, driver or gap filler to reconstruct history.
- On a confirmed fork, the host verifies the parent-child relationship
  and supplies the copied source references in chronological order.
  Collapse repeated appearances of a plan to its last included checkpoint.
  Do not include later plans. Empty history is valid. If the exact boundary
  is unknown, withhold interactive cards until the host can identify it.
  A missing checkpoint must never silently select current progress.
- Use the immutable source/child pair to identify a single fork. Copy the
  selected plans together via `PlanBook.fork`. Send the complete old-to-new
  ID mapping to one idempotent host callback. Update every copied card.
  Reload its new question and version before enabling controls. Preserve
  historical messages as read-only evidence.
- The chat service and plan store commit separately. The host retains
  the pending child, source references and operation identity durably.
  If a callback fails or the process dies, keep cards inactive and retry
  completion against that child. Never repeat the remote fork to repair
  an already created child. A lost provider response requires discovery
  or reconciliation by the host before any second request.
- Preserve receipt evidence, pins and repeat checks. An old message is
  not proof that a later external action never happened. The host checks
  live service state and permissions before continuing. A claim conflict
  requires reconciliation, never an automatic second submission.

## Other opt-in behavior to audit

| Host event or feature | Integration | Without it |
|---|---|---|
| Login, logout, account switch | Resolve the authorized conversation on each use and revoke stale access | Local sessions last only while retained by the host |
| Chat reopened on another worker | Store plans and chat references durably, load the visible page | A transcript can display old text only |
| New chat branch | Register the shared handler on every fork path, including native commands | Cards cannot safely continue from copied IDs |
| Multiple devices | Subscribe to changes or poll versions after reconnect and pass expected versions on writes | Stale views require explicit refresh |
| Previous screen or collapsed controls | Supply compatible view and host-state adapters | Progress can reopen without restoring host widgets |
| Protected actions and external results | Author repeat policy, supply receipts, reconnect waits and reconcile job IDs | Unknown submissions stay paused |
| Deletion, export and retention | Delegate to the authorized storage provider and account for other branches | Removing chat history alone leaves independent plan records |
| Models, AI choices and telemetry | Opt in per plugin or exporter, keep secrets out of traces | Local deterministic behavior and no remote export |

## Protocol boundaries

- [ACP session setup](https://agentclientprotocol.com/protocol/v2/session-setup)
  and [forking](https://agentclientprotocol.com/rfds/session-fork) transport
  chat history and optional cursor positions. Check advertised capabilities.
  Map cursors to source messages explicitly. A replay is for display only.
  [Session deletion](https://agentclientprotocol.com/protocol/v1/session-delete)
  cannot authorize a database purge.
- [MCP tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)
  take explicit plan IDs. Continue using version resources and subscriptions
  for refresh. A server does not see an independent chat fork automatically.
- A host with [MCP Apps](https://apps.extensions.modelcontextprotocol.io/api/interfaces/app.McpUiSetViewStateRequest.html)
  can remember presentation preferences such as expanded rows. Those values
  cannot authorize operations or establish plan progress. A provider using
  [MCP Tasks](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks)
  can save a job handle and query it after reconnect. Task expiry must not
  be treated as a failed submission or permission to retry.
- Keep optional Apps rendering and provider-specific job adapters separate
  from the session bridge. Evaluate each in its own PR when a host uses it.

## Acceptance checks

| Case | Required evidence |
|---|---|
| Reconnect, empty view and sparse page | Only requested summaries are read, no workflow creation or dispatch |
| Multiple plans and repeated references | One copy per selected plan, last included message wins, later work excluded |
| Missing checkpoint or denied child | No partial publication or parent mutation, no fallback to a newer revision |
| Empty chat or cancelled provider fork | No plan created and no external action |
| Crash after plan publication | Fresh worker recovers identical IDs and retries the host update only |
| Pending and completed jobs | Existing fork tests retain one shared claim and completed receipts |
| ACP success, rejection, post-fork failure | Provider called once, exact result preserved, failed completion exposes child ID |
| MCP disabled, enabled, wrong scope and retry | Default discovery unchanged, confirmed child only, no arbitrary target access |
| Installation without either SDK | Shared Python hooks and offline tests still run |
| Tool and adapter telemetry | Trace the operation and callbacks without recording chat text, snapshots or secrets |

Run the documentation examples, targeted adapter tests, strict type checks,
Ruff, public API checks and the full offline suite. A protocol mock can
verify request and callback ordering. Only a live provider test proves
that an individual application routes every fork entry point through it.
