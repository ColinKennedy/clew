# Wait for data and recover from failures

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

[Missing records](#let-the-host-choose-a-record-during-the-plan) ·
[External results](#author-a-step-that-waits-for-external-results) ·
[Repeat protection](#recover-an-action-without-repeating-it) ·
[Partial plans](#recover-a-partially-covered-plan)

## Let the host choose a record during the plan

For requests such as “pick any file and open its latest version,” author an
example phrase for the delegated choice. A phrase resolver can return a
`PhraseResolution` with known `bindings`, curated prerequisite steps in
`before`, and `deferred_slots=frozenset({"file"})`. Use `<file>` in every step that
refers to that record, including the facts and control addresses. Mark a slot
as deferred only when the user has delegated the choice.

- If the host already knows the value, it can supply `bindings` to
  `Session.propose` or the MCP `propose_plan` tool. Example rows do not supply
  deferred values.
- Otherwise implement `resolve_slots(request)` on the session's GapFiller.
  Clew calls it when the plan reaches a step that needs the value, after
  checking the step's known prerequisites. The request includes the names,
  existing bindings, current step, original intent and fresh observed state
  with pins. Query the host data and return a `SlotFillResult` with validated
  values. Leave UI actions to the curated steps.
- If the data is still unavailable, return concrete `defer_until` facts,
  such as a particular list finishing loading. Clew retries the lookup when
  those facts are observed. The host can drive this with `Session.advance`
  or MCP `advance_plan`. If the lookup cannot produce a value, supply one
  with `Session.bind` and `Session.recheck_gap`, or MCP `set_slots`.

The API exposes the pending choice through `proposal.plan.deferred_slots`.
MCP exposes unresolved delegated slots as `deferred_slots`, and `unbound`
shows the first step that needs each value. Once resolved, the plan keeps
the same value across downstream steps, waits, detours and jumps. The
tracker verifies the concrete step's results against the observed UI.

## Bind records that will be created during the plan

An angle-bracket slot such as `<asset>` or `<version>` can refer to an existing
record or to one that a step will create. Use a stable host reference in the
scenario's targets and facts. For an existing record, the phrase resolver can
check the reference against live data. For a new asset, the reference can come
from the requested name. For
“create a new version,” the host can bind the known parent and allocate a
request-scoped reference for the future version. Allocating that reference
requires no row or path for the version.

Carry the same reference through the creation result and the downstream
requirements and targets. When the create action succeeds, the host
associates the reference with the actual ID assigned by storage. The
driver's observation should report the reference only after the record
exists and should verify the parent for a version. Downstream actions
resolve the same reference to the ID even if another version appears while
the plan is paused. This pattern uses host-side ID resolution through
`PhraseResolver` and the driver.

### Author a step that waits for external results

Give the wait its own step anchor and describe the observable facts with
`Then` and `And` lines. Set `perform: wait` on that step in the layout.

For example, a background process can select the exported file when it
finishes. This pair waits for that selection without clicking anything.

```gherkin waiting/export_ready.feature
# __version__: 1.0.0
Feature: Export status
  Scenario: Wait for the exported file
    # step: wait-for-export
    Then file "doc050" is selected
```

```yaml waiting/export_ready.layout.yaml
__version__: "1.0.0"
feature: export_ready.feature
scenario: Wait for the exported file
steps:
  wait-for-export:
    perform: wait
```

A wait entry contains only observable results. Once all its facts are true,
Clew can offer to resume. Jumping to a later step skips the wait entry.
Keep any required facts on the later step so the ordinary gap handling can
recover them or ask the host for help.

The [external-save reference host](../examples/external_save/README.md) shows
polling, SSE, and a Refresh button. Hosts with several plans on one UI can use
[`ExternalWaits`](design/external-wait-routing.md) to show readiness for each
plan and continue only the focused plan. Automatic continuation is opt-in.

Use `configure_auto_continue` with the boolean `auto_continue_after_wait`
to set the session's preference. `false` (the default) offers to resume after
the host observes an external result. `true` automatically accepts that offer
for the approved waiting plan. A detoured plan still asks before resuming.
The setting applies to current and future plans until changed or the session
ends. The plan card shows the same setting as a checkbox.

### Defer a gap until its data exists

A gap filler may need a record that a later step is going to create. Return
`GapFillResult(ok=False, defer_until=frozenset({Fact.of("exists", ref=version_ref)}))`
to say when the filler can retry. The fact must use concrete values from
the plan, such as the bound host reference for the future version. The
driver should report the exact fact once it can observe the record.

Clew records the deferral and emits `gap_deferred`. It can bring forward
pending guided steps whose declared results supply those facts or their
prerequisites. The original step numbers stay the same. A producer runs
only when its own requirements are met, and normal pin and layout checks
apply. When no producer is ready, the plan waits. If the record arrives
from outside the plan, call `Session.advance()` when the host observes the
change. After a detour, resume the plan to recheck from the current view.

Once the readiness facts are observed, the session retries the gap filler
with current pins and verifies the gap's requested facts against fresh
observations. Dependent steps can proceed once their requirements are
observed. The same flow applies to a planned prerequisite gap and to a gap
found during execution.

## Recover an action without repeating it

Read `issues` on a proposal, a running tool result, `plan_status` or
`show_plan`. Branch on `code` and `next`, use `guidance` for the
explanation and inspect `details` for `step`, `ref` and `target` evidence. Step numbers start at one. Targets include
the widget, element and authored Python or QML source when known.
These references locate controls. They do not grant permission to act.

| Code | Host response |
|---|---|
| `observation_failed` | Reconnect and read the screen. No action was dispatched on this attempt. |
| `outcome_unknown` | Execution or the subsequent observation failed. Check for a result before trying again. |
| `result_unverified` | The driver returned but required facts or generated outputs are missing. Inspect the indicated result. |
| `repeat_confirmation_required` | Display the prior action and request a decision before repeating it. |

Call `recheck_plan` for a read-only check. If the issue clears, use the
updated progress. For `confirm_retry` or `confirm_repeat` questions,
send the user's decision with the current `question_id` in `answer_plan`.
A negative response pauses. A positive response authorizes at most one
dispatch after fresh checks. Refresh after a stale answer. Never turn a
blocked retry into an instruction for another tool to perform the write.
Ordinary questions still accept just `yes`.

For `confirm_repeat`, use `plan.question.confirm_tip` as the confirmation
button tooltip and accessible description (`confirm_tip` in version 1).
If absent or null, explain that the step can run once more. For `confirm_retry`,
warn that the previous attempt may already have succeeded.

### Verify a previous result

A driver can implement `clew.ResultProvider` alongside `Driver`. Record
`step.attempt_id` with the actual operation when executing the step.
Implement `lookup_result(attempt_id, step, bindings)` as a read-only
lookup. It runs immediately after execution and when rechecking a prior
attempt. Return `None` if there is no unique verified match, if access
changed, or if you cannot verify every effective input, including app
defaults. Only use a manual action or gap filler result if the host
can associate it with that exact operation.

Return `clew.StepReceipt(attempt_id, inputs, facts, outputs)` for a
verified match. Include the actual bound inputs, a frozenset of resulting
facts and the generated slot values. For example, when a definition
produces the slot `<ticket>`, the outputs might be `{"ticket": "4821"}`
and the corresponding fact `Fact.of("created", job="4821")`.
Clew checks the attempt ID, bindings, facts and output names before
binding the ID for later steps. It never extracts IDs from free text.
Keep the provider available for generated IDs. Without it a protected
action can still use confirmation, but an unverified output blocks
progress. No YAML reuse fields are needed. See the
[authoring guide](getting_started.md#ask-before-repeating-an-action).

## Recover a partially covered plan

Keep the ordered `uncovered_intents` on the proposal and on running status
reads. Each `partial_coverage` issue identifies the one-based intent and
the step that needs host help. Two identical requests can occupy different
positions. Do not repeat the guided prefix. After a gap is resolved or
explicitly skipped, refresh the list before doing more work.

When a gap is active, use its more specific issue. A `missing_requirement`
lists the slots or facts to supply. A `gap_unverified` means success could
not be established. Check `plan.question.yes_effect` before calling `answer_plan`.
`skip_if_still_unverified` can skip unfinished work, while `recheck_only`
requires the actual choice or user action. A pin question asks for a
fresh check and does not grant permission to remove the lock.
