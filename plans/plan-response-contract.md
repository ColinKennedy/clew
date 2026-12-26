# A consistent response for planning tools

The [version 2 contract](../docs/planning.md#choose-a-planning-response-version)
is the default. Hosts can opt into version 1 for compatibility. The
[recovery design](../docs/design/host-recovery-plan.md) describes the
behavior of both versions.

## Where callers have to guess today

A chatbot asks to replace step 3. Did the replacement take effect?
Which numbering is safe to use? Can the approved work continue?
Today the answers depend on both the method called and the result.

| Entry point | Current response | Problem for a consumer |
|---|---|---|
| `propose_plan` | A proposal includes coverage flags. Automatic execution merges a run and a snapshot. Withdrawal returns `phase: none`, `cancelled: true` and a stop issue. | Missing coverage can mean stop, delegate or only handle a gap. |
| `revise_plan` | Direct success can omit `phase`. Both applied and rejected changes can report `needs_guidance`. | Only an applied change permits switching to new step numbers. |
| `set_slots` | A proposal returns proposal fields. An approved plan returns execution fields. | The same operation has two formats. |
| `approve_plan`, `advance_plan`, `answer_plan`, `supply_gap_input`, `recheck_plan`, `continue_at_step`, `reapprove_plan` | Run results include events, status and compact step progress. | The consumer can lose full step details by replacing a cached plan. |
| `show_plan`, `plan_status` | One returns a snapshot. The other switches between a snapshot and a run result. Both can repeat old revision feedback. | A read can appear to have applied an edit. |
| `deny_plan`, `discard_plan` | Return the resulting snapshot. A denied plan can appear as no active plan plus an archive ID. Discarding a revision can expose a paused plan. | Empty active state alone cannot identify the decision. |
| View and explanation tools | Some return a snapshot, sometimes with an extra result such as `restored`. | Viewing a step must never imply dispatch. |
| Refused calls | Python exceptions can carry issues. MCP can return JSON error text or plain text. | The caller cannot reliably distinguish a refusal from an empty session. |

The relevant code is in [PlanTools](../src/clew/plan_tools.py),
[Session](../src/clew/session.py) and the [MCP adapter](../src/clew/mcp_server.py).
Configuration, layout preference utilities, recording tools and the
Python event callback have separate purposes. They do not return
plan snapshots and are outside this proposed contract.

## Proposed response

Every planning command and read has the same five top-level keys.
The host selects the version when constructing PlanTools.

| Key | Meaning |
|---|---|
| `outcome` | One value for this call. `read`, `applied`, `unchanged`, `rejected`, `cancelled`, `denied`, `discarded` or `failed`. |
| `plan` | Snapshot of the addressed work, or null when there is no such plan. Never substitute a different active request. |
| `issues` | Ordered unresolved problems and waits. Each has `code`, `next`, `guidance` and a typed `details` object. Empty when clear. |
| `events` | Effects observed during this call, in order. Reads return an empty array. |
| `result` | Operation-specific data such as the denied plan ID or restored view number. Empty object when unused. |

`applied` means the requested operation took effect. It says nothing
about whether a job finished. `unchanged` covers a successful check
with no change. `rejected` means the requested change did not take
effect. `failed` means the call failed and may have had effects.
An unknown write outcome always blocks automatic retry.

A read always reports `read`. A pending correction stays in `issues`
until resolved. The previous command's outcome never leaks into a read.
A cancellation or denial is an expected user decision. Neither needs
a second issue to tell the caller to stop.

### Snapshot rules

- `plan.phase` is `proposal`, `running` or `denied`. An approved plan
  can be paused, waiting or finished. `plan.status` carries the existing
  tracker value for approved work and is null without a tracker. A
  proposal can retain a paused tracker while the user reviews a change.
- Every snapshot includes `revision`, `steps`, `coverage`, `question`
  and `bindings`. Use one step representation with a stable occurrence
  key, display number, reference, progress and presentation details.
  Two occurrences can share a reference. Keep original numbering until
  the change applies.
- `coverage` describes scenario matches using `full`, `partial` or
  `none`. Outstanding work belongs in issues with intent positions.
  Completing a gap does not change which intents had authored matches.
- `question` is null or an object containing kind, ID, step, text,
  confirmation label and the effect of yes. A repeat decision requires
  the exact question ID. A pin answer only requests re-observation.
- Group matching metadata, handoff evidence, slot defaults, deferred
  inputs, layouts, review requirements and view capabilities under
  their owning snapshot fields. Keep real independent settings. Move
  automatic start to an event. Stop encoding outcomes as boolean flags.
- On successful calls null means no addressed plan. On error channels
  null means no trustworthy snapshot was returned. Keep the last good
  snapshot until refreshed. A rejected edit of a denied plan must
  identify the archive ID and leave unrelated work alone.

## Examples

Nested snapshots below are excerpts. The five response keys are complete.

### The original numbering still applies

```json
{
  "outcome": "rejected",
  "plan": {"phase": "proposal", "revision": 2, "status": null},
  "issues": [{
    "code": "step_rejected", "next": "revise",
    "guidance": "Ask what should replace step 3.",
    "details": {"rejected_steps": [3]}
  }],
  "events": [],
  "result": {}
}
```

### The edit applied and one intent still needs help

```json
{
  "outcome": "applied",
  "plan": {"phase": "proposal", "revision": 3, "status": null, "coverage": "partial"},
  "issues": [{
    "code": "partial_coverage", "next": "handle_gap",
    "guidance": "Handle only the contact sheet export.",
    "details": {"intent_index": 2, "intent": "export a contact sheet"}
  }],
  "events": [],
  "result": {}
}
```

A later status read returns `read` with the same snapshot and pending
issue. The accepted correction no longer appears as a rejection.

### The user withdrew the request

```json
{"outcome":"cancelled","plan":null,"issues":[],"events":[],"result":{}}
```

### The user stopped approved work

```json
{
  "outcome": "denied",
  "plan": {"phase": "denied", "revision": 3, "status": "paused"},
  "issues": [],
  "events": [],
  "result": {"denied_plan": 17}
}
```

The archived snapshot retains its ID for future reads. Reapproval
requires explicit consent. A status read cannot restore approval.

### A busy plugin prevented the call

```json
{
  "outcome": "rejected",
  "plan": null,
  "issues": [{
    "code": "planning_busy", "next": "finish_plugin",
    "guidance": "Finish the current gap fill before calling planning tools again.",
    "details": {"operation": "gap_filler"}
  }],
  "events": [],
  "result": {}
}
```

This last response travels on the error channel. It cannot clear an
active plan. Preserve Python exceptions and MCP error status and expose
the same sanitized payload on both. A rejected revision that needs
clarification remains a normal tool response.

## Compatibility and verification

1. Build one typed response model and serialize it through the Python
   and MCP boundaries. Use version 2 by default and allow
   existing clients to select version 1 explicitly.
2. Test each command followed by both reads. Compare snapshots, current
   issues, question IDs, step numbers and actual driver calls. Check
   cancellation, mixed coverage, detours, denied-plan isolation, stale
   answers, repeat confirmation and failures before and after dispatch.
3. Exercise the [QML card](../src/clew/qt/qml/ClewKit/PlanCard.qml)
   and [step controls](../src/clew/qt/qml/ClewKit/PlanStep.qml) through
   an adapter. A read or a view change must never repeat a write.
4. Measure serialized sizes on short and long plans before committing
   to full snapshots on every poll. If compact reads are needed, give
   them an explicit projection and a revision for safe merging.

The baseline audit ran 537 passing tests with
`pytest -q tests/test_plan_review.py tests/test_conversation_handoff.py tests/test_gap_issues.py tests/test_tool_issues.py tests/test_recovery_contract.py`.
The [version 2 tests](../tests/test_plan_response.py) cover the new
response format. The [plan card tests](../tests/test_qml_plan_card.py)
exercise both formats.

### Snapshot size

A local comparison used the same completed test session for both versions
with one or 50 guided steps. Each step used the text “Open panel” and
a distinct ID. Counts are UTF-8 bytes of compact JSON including all
response fields, excluding transport framing. The in-memory driver ran
each step once. No model or human grading was involved.

| Steps | Version 1 show_plan | Version 1 plan_status | Version 2 either read |
|---|---:|---:|---:|
| 1 | 854 | 290 | 1,046 |
| 50 | 14,606 | 2,821 | 15,230 |

Asking for the full plan costs about the same in both versions.
For a 50-step plan, asking only for progress returns about 3 KB in
version 1 and 15 KB in version 2. Version 2 sends all the steps each
time, so the host can replace its previous copy. A host that checks
progress often receives the same step descriptions repeatedly.
