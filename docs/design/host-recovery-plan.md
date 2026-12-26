# How a chatbot should respond when a plan stops

**Implementation record.** The examples illustrate the design. See the
[implementation results](#implementation-results) for current behavior,
checks and limits. This plan
supersedes the ordering in the [original investigation](host-rejections.md#proposed-order-of-work).

The host needs to answer three questions before taking another action.
What prevented progress? Could the last action already have happened?
What can the host do without repeating work or overriding the user?

## Repeat protection decision

**Keep `reuse:` out of the initial design.** Put repeat protection and
its wording in Gherkin. [Strict lint](#strict-lint-for-repeat-prompts)
requires authored wording for protected actions. Default lint permits
the generic prompt.
The [offline results](#offline-experiment-results) support deriving
requirements from the scenario. They also show why settings alone cannot
prove which job was created. Use the host's verified result for that
occurrence or keep the guard in place. A host that supplies no such
evidence still gets the complete confirmation flow. The
[decision table](#when-would-an-author-need-to-say-more) records where
an explicit list adds information. Missing evidence must default to a
pause unless the host positively verifies equivalence.

1. On first execution, evaluate exact bound requirements. Repair missing
   facts as usual. A selected preset must be the requested value when
   it matters. An open panel, an unrelated later result or an older job
   with identical settings cannot satisfy a new protected write.
2. On revisit, check the previous attempt before restoring UI state.
   Reuse only when the original operation is unambiguous, its result
   still satisfies the requested outcome and the host confirms equivalent
   effective settings, including any settings implicit in the app.
   A queued job satisfies submission, not completion. A completed job
   need not reactivate its old preset just to open its output.
3. Otherwise pause. A confirmed prior action gets the generic or authored
   repeat question. An uncertain dispatch gets the uncertainty question.
   A changed target invalidates consent. Treat a deliberate second job
   as a separate occurrence with its own identity.
4. Apply this across the plan, including inserted repairs and gap filling.
   Never turn a blocked repeat into a free-form instruction to perform
   the same write. Keep the record through jumps, retained revisions and
   session restore. Expire answers when the question changes.

### Scope to preserve across revisions

Keep all six PR groups and their 18 cases below. Repeat protection,
generic and author-written prompts, QML controls, host diagnostics and
automatic target references remain in scope. Verified reuse adds an
optional path. It is independent of the choice of prompt. Keep this
document current as each decision or experiment changes.

| Situation | Without custom wording | With custom wording |
|---|---|---|
| First execution, requirements met | Run the authored step normally. | Same. |
| Revisit a saved view | Restore presentation only. | Same. |
| Protected repeat, no host evidence | Ask with the generic warning. | Show the authored warning and button. |
| Protected repeat, incomplete or unverifiable reuse evidence | Stay paused. Offer a recheck or the generic repeat decision. | Stay paused. Use authored wording only if its original values and claims are reliable. |
| Protected repeat, verified prior result | Reuse the result and show progress. | Same. No confirmation needed because nothing repeats. |
| Prior dispatch with unknown outcome | Show the uncertainty warning and offer a read-only check. | Same. Never display wording that asserts success. |
| User declines a repeat | Pause without dispatching or marking the action complete. | Same. |
| User authorizes a repeat | Recheck, then allow at most one dispatch for that decision. | Same. The label cannot alter the action. |

Unmarked steps retain ordinary replay after confirmed success. The
unknown-outcome guard applies regardless of the repeat flag. Keep the
base cases runnable without an output provider.
Exercise each row through the tool interface and the live plan card.

I recommend two narrow changes to execution in addition to better reporting.
Each is independently reviewable in its owning PR. Reporting alone leaves
the existing behavior available to clients that ignore the new fields.

### A job may already have been submitted

The [offline reproduction](host-rejections.md#offline-probes) dispatched a
selection twice when its result was withheld. Consider the same sequence
with a submit button. The job example is illustrative.

**Reporting only.** The first call warns the host. A subsequent
`advance_plan` can still send the action again.

```json examples/recovery/report-only.json
{"status":"error","issues":[{"code":"result_unverified","dispatch":"attempted","next":"recheck","guidance":"Check whether the job exists."}]}
```

**Recommended guard in PR 1.** The next advance may observe but cannot
repeat the pending action. If the result has appeared, mark it satisfied
and continue once. Otherwise, keep the failure and ask before replay.

```json examples/recovery/held.json
{"status":"asking","question":"The submit action ran but I cannot confirm the job. Submit again?","question_kind":"confirm_retry","issues":[{"code":"result_unverified","step":3,"dispatch":"attempted","next":"ask_user","yes_effect":"retry_once","guidance":"Check the job list first. A second submission could create a duplicate."}]}
```

A yes applies once to the same plan revision and tracked step. Re-observe
before dispatch, check pins and requirements again, and consume approval
before the driver call. A no pauses. A second failure requires a fresh
decision. Preserve the unresolved attempt through detours and saved state.
Do not let automated continuation, repair, jump or revision silently replay
the same unresolved step. Invalidate stale approvals on revision. A new
unrelated request is independent. A failed pre-action read can be retried
without permission to repeat a write. Normal async waits keep their existing
behavior. No new idempotency guarantee is possible across independent host
actions or a process crash without durable host evidence.

### What if the user goes back after a confirmed action?

PR 1 implements the repeat guard. A step can ask
the host driver to click Submit. The host runs the action and reports
what it observes. ClewKit decides whether to dispatch the step again.

- “Show me step 3” can use [saved views](plan-view-restore.md#continue-execution-or-revisit-a-view)
  when available. Restoring a view preserves progress. If unavailable,
  explain that limitation before offering to restart execution.
- “Continue at step 3” calls [PlanTracker.jump](../../src/clew/tracking.py).
  It resets completed steps from 3 onward to pending. The tracker can
  skip step 5 if its results still hold. If the job has left the visible
  queue, the same Submit action could run again. This is a code reading,
  distinct from the reproduced failed-verification retry.

#### Repeat policy in Gherkin

Use `# repeatable: false` after the step anchor to require explicit
consent before repeating a completed action. Omission or `true` preserves
ordinary replay. Neither value waives the unknown-outcome guard.

**Default prompt.** With only `# repeatable: false`, show the original
bound action as a separate line when available. Use translated UI strings
for the warning and controls. No model or author-written warning is needed.

> **Step 5 was already completed**
>
> Click Submit Render.
>
> Repeating this step may duplicate its effects.
>
> **[Keep paused]**   [Review step 5]   [Repeat step]

**Authored prompt.** For strict lint, include both lines after the policy.
The warning should describe the consequence and the label should name
the action the user would authorize.

```gherkin examples/recovery/repeat-policy.feature
# __version__: 1.1.0
Feature: Render a shot
  Scenario Outline: Submit a render
    # step: submit-render
    # repeatable: false
    # repeat-message: You already submitted a job for <shot>. Repeating this step could create another job.
    # repeat-confirm: Submit another job
    When the user clicks Submit Render for "<shot>"

    Examples:
      | shot   |
      | sh0010 |
```

These are ClewKit directives, like `# example:`. The
[loader](../../src/clew/loader.py) and [writer](../../src/clew/writer.py)
already handle anchored comments. The action's doc string remains its
ordinary tip. Keep confirmation text out of search and fact parsing.
Earlier proposals split the policy and wording across files or placed
both in YAML. Keeping them together beside the action makes the consequence
visible during scenario review. Leave layout targets in the sidecar.

At confirmed execution, retain the actual values used by that occurrence
for the referenced slots. For a repeat, bind the message once in ClewKit
and send plain text to both MCP and QML. Do not use an Examples row as
evidence of what ran. If the original binding is missing or the target
has changed, fall back to generic wording and avoid stale action details.
The button label is literal. Keep the safe choice and review controls
under host control. Never claim prior success for an unknown outcome.

#### Strict lint for repeat prompts

Proposed CLI flag `clew lint --strict` applies to that invocation only.
Default lint allows a protected action to use the generic prompt. Strict
lint fails if either required line is missing. It does not require a
repeat policy on ordinary steps or change runtime behavior.

| Gherkin on an action step | Default | Strict |
|---|---|---|
| No policy, or `# repeatable: true`, no wording | Pass | Pass |
| `# repeatable: false` alone | Pass, generic prompt | Fail, list both missing lines |
| False with both valid directives | Pass | Pass |
| False with only one wording directive | Fail, incomplete pair | Fail |
| Wording without false, blank text or invalid placeholder | Fail | Fail |

Both modes validate exact lowercase boolean literals, anchor placement,
an action for protected steps and unique directives. Reject misspelled
repeat directives. Require nonblank message and label when supplied.
Check message placeholders against available scenario inputs. Keep
the button label literal. Report file, line, step and expected syntax.

Example strict diagnostic for a step using only the generic prompt:

> render.feature:5: step 'submit-render' requires # repeat-message: and
> # repeat-confirm: when # repeatable: false is used with --strict.

Test both modes through the CLI on a feature, its sidecar and a directory.
Keep `--allow-legacy` independent. Check exit codes, diagnostics and a
second invocation without the flag. Round-trip through the writer and
editor. Test schema compatibility before release because older readers
can silently ignore new comments. Generic fallback remains available
when valid authored text cannot be safely bound at runtime.

```json examples/recovery/replay.json
{
  "status": "asking",
  "question_kind": "confirm_repeat",
  "question_id": "q17",
  "question": "You already submitted a job for sh0030. Repeating this step could create another job.",
  "confirm_label": "Submit another job",
  "issues": [{
    "code": "repeat_confirmation_required",
    "step": 5,
    "ref": "render_shot/submit-render",
    "next": "ask_user",
    "yes_effect": "repeat_once",
    "guidance": "Pause here unless the user explicitly requests another submission."
  }]
}
```

If approved, keep a record of confirmed executions independent of pending
progress. Track each occurrence within the plan, including across detours,
save and restore, and revisions that retain it. A skipped step has no
execution to repeat. A yes authorizes one dispatch after rechecking pins,
bindings and prerequisites. A no pauses without dispatch. Test the same
backward jump with the result present and absent, plus an unmarked step,
a skipped step and two separately authored submissions. Check loader,
lint and round-trip behavior before adopting the new layout field.
Ship the user controls and the execution guard together in PR 1.

### Reuse a verified result without a second input list

**Repeat protection is independent of reuse.** Ship the guard and QML
prompt in PR 1 even if output capture is deferred. A protected step with
no reusable data must still work. On a backward jump, pause before
dispatching it again. Never silently count the step as satisfied because
its history says it ran or a panel happens to be open.

The [tracker](../../src/clew/tracking.py) already skips the action when
all declared results hold. It may still show an essential panel. The
[render fixture](../../tests/fixtures/ranking/scenarios/render_shot.feature)
declares completion on the wait step but no submitted-job fact on the
click. Seeing a monitor or some completed job cannot identify this submission.
[Driver.execute](../../src/clew/plugins.py) returns no ID and
`GapFillResult` has no output bindings. A normal click need not involve
the filler at all. Never extract an ID from its free-text detail.

#### Who supplies the slot values?

**Today, the scenario names inputs and the host or request provides values.**
[Slot discovery](../../src/clew/binding.py) finds placeholders such as
`<shot>` in the step. A Scenario Outline's Examples table contains sample
rows. It does not read the UI. With ordinary input slots, the planner
can extract an ID from the request or use a host phrase resolver. The
host can also pass explicit bindings at proposal time. For example,
these are MCP arguments to `propose_plan` for an illustrative scenario
whose steps already use all three inputs.

```json examples/recovery/propose-inputs.json
{
  "request": "Render sh0030",
  "bindings": {"shot": "sh0030", "frames": "1001-1100", "preset": "preview"}
}
```

If the host still needs to ask for a value, inspect `unbound` and call
`Session.bind` or MCP `set_slots` with the answer. An input field changed
directly in the app needs a host adapter to read and supply the value.
For [deferred inputs](../planning.md#let-the-host-choose-a-record-during-the-plan),
the host's optional `resolve_slots` receives fresh observations and
returns validated bindings. The default session leaves sample defaults
off. A binding alone cannot prove which settings the app actually used.

**Proposed outputs come from the host.** In the example below,
the host's vocabulary would identify the job ID in the creation fact
as a generated value. A generic “is selected” result may simply restate
an input. Do not infer output ownership from the word Then or the first
appearance of a placeholder. Hosts without output support can still
author a simple protected step with no creation fact.

In this example, `submit-render` is the step ID. The other names are
data slots chosen by the scenario author. They are not reserved words.
The example assumes a scenario outline with input columns `shot`,
`frames` and `preset`, plus a host-provided output named `job`.
Use the same `<slot>` spelling in Gherkin and in YAML references.
Examples headers and runtime binding keys keep their existing bare names.
The following pair illustrates the new output rule. The
existing render fixture does not declare these slots.

```gherkin examples/recovery/reuse.feature
# __version__: 1.1.0
Feature: Render a shot
  Scenario Outline: Submit a render
    # step: submit-render
    # repeatable: false
    # repeat-message: You already submitted a job for <shot>. Repeating this step could create another job.
    # repeat-confirm: Submit another job
    Given shot "<shot>" is selected
    And frames "<frames>" is selected
    And preset "<preset>" is selected
    When the user clicks Submit Render
    Then render job "<job>" is created

    # step: inspect-job
    Then the user looks at job "<job>" in the job monitor

    Examples:
      | shot   | frames    | preset  |
      | sh0010 | 1001-1050 | preview |
```

With the proposal bindings above the preset must be preview and the
shot must be sh0030. The sample row is deliberately different. The later step uses `<job>` only after
the host has identified the job. Do not request it before submission.

| Slot | Example value | Where the value comes from |
|---|---|---|
| `<shot>` | `sh0030` | Shot selected for this submission |
| `<frames>` | `1001-1100` | Frame range entered before submitting |
| `<preset>` | `preview` | Render settings chosen before submitting |
| `<job>` | `4821` | ID assigned by the host's render system after submission |

The input column names describe what to compare. Compare the actual
bound values used for the original submission with the values requested
now. Never use the example row as a record of what ran. The output name
describes what the host must recover for that same submission. It does
not tell ClewKit where to find the ID.

```yaml examples/recovery/reuse.layout.yaml
__version__: "1.1.0"
start: [render]
steps:
  submit-render:
    action: render/submit
    show: [job_monitor]
  inspect-job:
    explanation: job_monitor/row[<job>]
```

If the user returns with `sh0030`, `1001-1100` and `preview`, and the
host verifies job `4821` belongs to that submission, follow job `4821`
without clicking Submit. Changing only `preset` to `final` prevents
reuse. So does a missing job ID. Keep repeat protection in both cases.
**Proposed host exchange, not an existing API.** Before an attempt,
ClewKit supplies an opaque attempt ID to an optional host adapter. The
host associates it with the actual operation, whether performed through
the driver, manually or by a filler. When the host learns the ID from
the submission response or a later job update, it can return a record
like this on a read-only lookup for that attempt.

```json examples/recovery/host-result.json
{
  "attempt_id": "a17",
  "inputs": {"shot": "sh0030", "frames": "1001-1100", "preset": "preview"},
  "outputs": {"job": "4821"},
  "status": "queued"
}
```

The host must verify the association and actual settings from app data.
ClewKit compares the original values with the current request and
checks the required outputs. Keep the result scoped to the occurrence.
Never guess from the latest job for a shot. Without a reliable link
or adapter, keep the repeat prompt. Use [ResultProvider and StepReceipt](../planning.md#verify-a-previous-result)
to bind verified outputs for later steps. The JSON above represents the
host record. The Python receipt carries the corresponding facts.

#### Could Gherkin supply the reuse inputs?

**Step order alone does not establish a dependency.** The chat plan
card's [continue_at_step](../../src/clew/plan_tools.py) skips earlier
pending steps when a jump is permitted. It rechecks the destination's
declared requirements. The separate [walkthrough player](../../src/clew/playback/player.py)
runs intervening steps on a forward jump. Three tests passed with
`pytest -q tests/test_plan_review.py tests/test_c8_player.py -k "continue_at_step or forward_jump_runs_every_intervening_step_in_order"`.

For a new submission that needs a particular preset, declare the selected
preset as a result of configuration and a requirement of submission using
matching host facts. The tracker can then repair a missing selection after
a jump or detour. Looking up a job by ID need not change the current
preset. To reuse that job for a requested render, compare its original
settings with the requested settings, independent of the current UI.

**Superseded alternatives.** We first proposed a YAML list of input
placeholders and a list of required outputs, then considered keeping
only the latter. Both duplicate information when the host's fact
definitions distinguish inputs from generated results. The comparison
below tested the input list, not a working output capture API. A previous
output-only proposal would have required all outputs to be used later.
That excludes a valid final write whose receipt only prevents a duplicate.

#### Lint inputs and outputs without a reuse section

- Keep angle brackets around slot references. Check ordinary inputs
  against Examples and confirmation placeholders against available
  inputs. A typo such as `<frams>` should identify the step, field,
  file, line and available placeholders.
- Use host vocabulary metadata for generated result arguments. Require a
  single producer, reject use before production and input collisions,
  and exempt only declared generated slots from Examples and initial
  input collection. Validate later references, including YAML targets.
  Unused receipts can still prove success. A missing runtime ID cannot
  authorize reuse when the ID is needed to identify the result.
- Check that the example uses a registered creation phrase. With no
  definition, report the unknown fact. Do not silently treat output
  placeholders as example inputs. Preserve existing ordinary Then facts
  and cover these cases in loader, lint, binding and round-trip tests.
- Reject the discarded `reuse` key. Keep booleans and prompt validation
  as described above. Do not require an output fact for repeat protection.

The loader now uses vocabulary output metadata. See [implementation
results](#implementation-results) for the end-to-end check.

Let the host associate verified outputs with
the original step occurrence through observation, immediately or after
a later update. Retain that association across a backward jump. Before
dispatch, recheck that the result belongs to this request, occurrence
and unchanged inputs. The host must be able to distinguish two jobs for
the same shot. Verify every declared input and output against fresh
host evidence. A missing value, stale record, failed lookup or ambiguous
association leaves the guard in place. Offer a read-only check or ask
for missing information. Never repeat or mark the step done by default.

| Host evidence | What the card shows | What runs |
|---|---|---|
| Known job ID without proof of ownership | “Check which job to use” | Keep paused until the host can identify the operation. |
| Host verifies original job 42 is queued | “Following job 42” | Skip submission and wait for 42. |
| Verified completion arrives later | “Job 42 finished” | Skip submission and the satisfied wait. Continue with the verified result. |
| Submission confirmed but required ID missing | “Which job should I follow?” | Keep paused. Resolve the ID or explicitly confirm a repeat. |
| Conflicting records or changed inputs | “Check which job to use” | Clarify before reusing a result or starting another job. |
| No reliable outcome after dispatch | “Result unknown” | Recheck or pause for the explicit retry decision. |

Illustrative event for a verified reuse. This is progress, so it clears
the repeat question instead of reporting a rejection.

```json examples/recovery/reused.json
{"issues":[],"events":[{"kind":"skipped","step":5,"message":"Reused job 42.","reason":"result_reused","outputs":{"job":"42"}}]}
```

`# repeat-confirm:` supplies only the affirmative button label. On click the
card sends `answer_plan` with `yes: true` and the question ID. ClewKit
rechecks the outcome and constraints before allowing the original
scenario step through the host driver once. If a late result resolved
the question, the old answer cannot trigger a second submission.
An explicit request for an additional job is a new occurrence. It must
not be satisfied by the first job or inferred from navigating backwards.
Test late completion between question and answer, two jobs for the same
shot and a manual submission with no filler call. Count submit actions
separately from observation and view restoration. Run the same backward
jump with the host evidence absent, with each required value missing in turn,
with a changed preset and with a fully verified match. Only the final
case should advance by reuse. None should click Submit automatically.

### How the plan card asks before repeating a step

[PlanCard.qml](../../src/clew/qt/qml/ClewKit/PlanCard.qml) already shows
a status badge and sends `answer_plan` from its question controls. Today
most questions get generic Yes and No buttons. For repeat decisions,
replace those controls with one persistent warning near the top of the
live card, above the step list. Keep it visible even when collapsed.

> **Step 5 · Submit render job — already completed**
>
> You already submitted a job for shot sh0030. Repeating this step
> could create another job.
>
> **[Keep paused]**   [Review step 5]   [Submit another job]

If the first result was uncertain, the warning must say so instead.

> **Step 5 · Submit render job — result unknown**
>
> The app hasn't confirmed whether the job was submitted. Check the job
> list before trying again. Trying again could create a duplicate.
>
> **[Keep paused]**   [Check again]   [Try submission again]

These labels illustrate a host that knows the action and record.
Use the authored step title and verified display values. Fall back to
“Repeat step 5” or “Try step 5 again” when action-specific wording is
unavailable. Keep Python and QML source references in diagnostic details.

| Interaction | Expected behavior |
|---|---|
| Warning arrives | Show the step number and title, a warning icon and text. Announce the message to assistive technology. Do not steal focus, rely on color, open a modal or auto-dismiss. |
| Step or card is offscreen | Mark the affected row. Review expands the card and scrolls to the row without calling the driver. Expose the pending decision to the host so it can show a “Review step 5” link outside an offscreen card. |
| Browsing an older version | Keep history read-only. Offer a link to the current decision without changing the version being read. Only the live version can answer. |
| Keep paused | Send a negative answer. Preserve progress and the repeat guard. A subsequent Next cannot count as consent. |
| Check again | Observe only. If the result is present, clear the warning and update progress. Otherwise retain the warning. Never send a positive answer to perform this check. |
| Explicit repeat | Send one affirmative answer tied to the displayed question ID. Disable controls in flight. Reject stale or duplicate answers in the session, including answers from another chat card. |
| Next, keyboard shortcuts or automatic continuation | Never activate repeat implicitly. Keep the safe choice first in keyboard order. Allow keyboard activation of the repeat control only when deliberately focused. |

Expose a stable question ID with both confirmation kinds. Require it
on answers to these new questions only. Refresh on a stale answer.
Use a read-only recheck operation for Check again. Keep existing
question behavior unchanged. The host owns scrolling outside the card.
The tracker enforces the guard for callers without QML as well.

Extend [plan card tests](../../tests/test_qml_plan_card.py) with a narrow
collapsed card, a long plan, an older version, keyboard navigation,
double clicks, a delayed result and two cards showing the same question.
Assert visible copy, accessible names, emitted calls and driver counts.
Review and Check again must produce zero extra executions. A confirmed
repeat may produce at most one. Verify a normal step still advances.

### A pin blocks the intended route

With only the shot list pinned, the ranking fixture proposed a render for
“open the shot in the shot list”. It did not auto-run.

**Reporting only.** A warning would still leave the render available for approval.

```json examples/recovery/route-warning.json
{"covered":true,"requires_review":true,"issues":[{"code":"unverified_route","cause":"goal_mismatch","next":"clarify","guidance":"This route submits a render. The request only asks to open a shot."}]}
```

**Recommended guard in PR 2.** Remove that route from executable candidates.
Offer a verified equivalent elsewhere if possible. Otherwise surface the
specific pin and leave the decision with the user.

```json examples/recovery/route-held.json
{"covered":false,"auto_started":false,"uncovered_intents":["open the shot in the shot list"],"issues":[{"code":"blocked_by_pin","pin":{"target":"shot_list","scope":"all"},"next":"ask_user","guidance":"The shot filter is pinned. Can you select the shot yourself?"}]}
```

Compare candidate actions and declared results against the requested
outcome before and after filtering. A common noun or prerequisite alone
cannot establish equivalent intent. Prefer an exact authored match or
matching requested results with verified bindings. If evidence is
insufficient, ask for clarification and withhold the uncertain action.
Do not infer a pin from the presence of unrelated locks or the ranker's
mixed rejection list. Record the blocker at the failed check. Establish
the exact equivalence rule with positive and negative offline fixtures
before enabling it. Broad changes to ranking thresholds are out of scope.

## Shared contract

PR 1 introduces the common shape and only its own reasons. Each later PR
adds its own codes, behavior, documentation and tests. Keep existing
`handoff`, `guidance`, `covered`, `gaps`, cancellation, revision and event
fields for compatibility. Derive them and the new fields from the same
state. Existing clients must still receive a useful explanation.

- Return `issues` as an array, empty when clear. Each entry has a stable
  `code`, a recommended `next` action and plain-language `guidance`.
  The examples below define initial values. Actions describe host decisions,
  not new MCP tool names. Unknown codes require inspection before acting.
- Include supporting evidence only when known. `step` and `intent_index`
  are one-based in tool results. Preserve repeated intents by position.
  `ref` identifies the curated step. `dispatch` describes the current attempt.
  An attempted call says nothing about whether a write committed.
- Return the most specific actionable cause first. A cancellation or denial
  ends work. An uncertain write takes precedence over a proposed retry.
  A pin blocks any route that would violate it. A specific record choice
  takes precedence over a generic gap. Avoid duplicate summary issues.
  Preserve unrelated remaining intents in order. Never delegate a whole
  mixed request after part of it ran.
- Persist active issues with the owning proposal or tracked step. Return
  the same facts on the initiating call, `show_plan` and `plan_status`.
  Clear them on resolution or replacement. Tool misuse and busy errors
  belong to one call. Cancellation belongs to its response. Denial belongs
  to the retained denied plan. Keep history separate from active issues.
- Expose question kind and effect on all responses with a question.
  Preserve explicit user consent. A choice asks for data, a pin requires
  a fresh observation, and a required personal action cannot be skipped.
  Keep existing resume, no-room and resume-offer questions distinct.
- Build evidence at the source in [planning](../../src/clew/planning.py),
  [tracking](../../src/clew/tracking.py) and [session](../../src/clew/session.py).
  Share serialization in [PlanTools](../../src/clew/plan_tools.py).
  Preserve Python exceptions and MCP error status for invalid calls.
  Test the [MCP adapter](../../src/clew/mcp_server.py) for structured error
  support. If only text survives, supply the same JSON in the error text
  with readable guidance. Keep raw plugin exceptions and secrets out.
  No parsing of logs, model calls or trace collection is required.

### Automatically include authored targets

Use the [sidecar mapping](target-schemes.md) already retained by
[Target.source](../../src/clew/model.py). Include the relevant action or
explanation target when the failed check identifies one. Preserve the
stable widget ID, element path and exact authored reference. Omit absent
fields. Never guess a target for an unmatched request, attach unrelated
catalog entries, or substitute an example ID for an unresolved slot.

```yaml examples/recovery/targets.layout.yaml
widgets:
  shot_list: qml:src/host/qml/ShotList.qml#shot_list
  render: host.widgets.RenderPanel
start: [shot_list, render]
steps:
  filter-shots:
    action: shot_list/filter
  submit-render:
    action: render/submit
```

PR 1 shows the Python reference and PR 2 the QML reference. These locate
a control for inspection through the host adapter. They do not identify a
callable method or authorize importing a class, clicking a control or
bypassing a pin. Target reporting itself requires no new setting or schema change. Test aliases,
inline sources, missing sources and two scenarios that reuse a short ID.

## PR stack

Six PRs, three cases each. PR 1 contains this plan, the investigation,
the shared contract and the first group. Branch each later worktree from
the previous PR under the owning Git directory's `.my_worktrees`. Keep
each case in a separate commit where feasible. No standalone planning
or infrastructure PR.

The following are **response excerpts**. Each shows the fields relevant
to that case. Some cases are normal pauses. Treating every pause as a
failed tool call would cause needless retries.

### PR 1 · Execution and verification

**Offline checks.** Hold back the expected selection, force a read failure before and after dispatch, and simulate a driver that writes and then raises. Count driver calls through refresh, advance, jump, resume, restore and late success.

#### `result_unverified`

A step returned but an expected fact is absent.

```json examples/recovery/result_unverified.json
{
  "issues": [
    {
      "code": "result_unverified",
      "step": 3,
      "ref": "render_shot/submit-render",
      "dispatch": "attempted",
      "missing_facts": [
        "job_submitted"
      ],
      "target": {
        "widget": "render",
        "element": "submit",
        "source": "host.widgets.RenderPanel"
      },
      "next": "recheck",
      "guidance": "Check the job list before submitting again."
    }
  ]
}
```

#### `observation_failed`

The screen could not be read before the step.

```json examples/recovery/observation_failed.json
{
  "issues": [
    {
      "code": "observation_failed",
      "step": 3,
      "dispatch": "not_attempted",
      "next": "observe",
      "guidance": "Reconnect to the app and read the screen again."
    }
  ]
}
```

#### `outcome_unknown`

Execution raised or the read immediately after it failed. A write may have succeeded.

```json examples/recovery/outcome_unknown.json
{
  "issues": [
    {
      "code": "outcome_unknown",
      "step": 3,
      "dispatch": "attempted",
      "failed_operation": "observe",
      "next": "recheck",
      "guidance": "Look for the submitted job. Ask before repeating the action if its outcome remains unknown."
    }
  ]
}
```

### PR 2 · Matching and pins

**Offline checks.** Run the same shot request with zero, one and three pins, then add a valid alternative surface. Include explicit render requests, user bans and record mismatches as controls.

#### `blocked_by_pin`

A verified route needs a locked control and no equivalent route survived.

```json examples/recovery/blocked_by_pin.json
{
  "issues": [
    {
      "code": "blocked_by_pin",
      "pin": {
        "target": "shot_list",
        "scope": "all"
      },
      "target": {
        "widget": "shot_list",
        "element": "filter",
        "source": "qml:src/host/qml/ShotList.qml#shot_list"
      },
      "next": "ask_user",
      "guidance": "The shot filter is pinned. Would you like to change the filter yourself or unpin it?"
    }
  ]
}
```

#### `unverified_route`

The steps could not be verified on this screen, or the surviving route changes the goal.

```json examples/recovery/unverified_route.json
{
  "issues": [
    {
      "code": "unverified_route",
      "intent": "open the shot in the shot list",
      "cause": "goal_mismatch",
      "next": "observe",
      "guidance": "Check for another way to open the shot. Do not submit a render."
    }
  ]
}
```

#### `no_match`

No curated route was found and there is no more specific blocker.

```json examples/recovery/no_match.json
{
  "issues": [
    {
      "code": "no_match",
      "intent": "export a contact sheet",
      "next": "host_fallback",
      "guidance": "Check whether the app supports exporting a contact sheet. Preserve the requested scope and pins."
    }
  ]
}
```

### PR 3 · Wording, identity and choice

**Offline checks.** Use a conditional request, an unknown ID, a known ID under the wrong parent and two records with the same display name. Confirm no prefix executes and no example value is substituted.

#### `unverified_request`

The wording could not be interpreted in full.

```json examples/recovery/unverified_request.json
{
  "issues": [
    {
      "code": "unverified_request",
      "request": "Open A and B if approved",
      "next": "clarify",
      "guidance": "Does the approval condition apply to both shots?"
    }
  ]
}
```

#### `unverified_target`

The host could not verify the record or its relationship to the owner.

```json examples/recovery/unverified_target.json
{
  "issues": [
    {
      "code": "unverified_target",
      "slot": "shot",
      "value": "sh0030",
      "parent": {
        "project": "A"
      },
      "next": "verify_target",
      "guidance": "Check whether sh0030 belongs to Project A before opening it."
    }
  ]
}
```

#### `ambiguous_target`

A specific choice is pending. Only include options the host has verified and authorized for display.

```json examples/recovery/ambiguous_target.json
{
  "issues": [
    {
      "code": "ambiguous_target",
      "step": 2,
      "slot": "project",
      "choices": [
        "A",
        "B"
      ],
      "next": "supply_choice",
      "guidance": "Which project should I use for sh0030?"
    }
  ]
}
```

### PR 4 · Coverage, prerequisites and gaps

**Offline checks.** Split a request into supported and unsupported parts. Fail the filler, then resolve the gap after a detour. Test a required personal action, a deferred slot and an ordinary skippable gap separately.

#### `partial_coverage`

Only part of the request has guided steps.

```json examples/recovery/partial_coverage.json
{
  "issues": [
    {
      "code": "partial_coverage",
      "intent_index": 2,
      "intent": "export a contact sheet",
      "step": 4,
      "next": "handle_gap",
      "guidance": "Keep the opened shot. Handle only the contact sheet export."
    }
  ]
}
```

#### `missing_requirement`

A fact or binding is missing after checking for a curated repair.

```json examples/recovery/missing_requirement.json
{
  "issues": [
    {
      "code": "missing_requirement",
      "step": 4,
      "missing_facts": [
        "selected(version=*)"
      ],
      "slots": [
        "version"
      ],
      "next": "supply_input",
      "guidance": "Select a version before continuing."
    }
  ]
}
```

#### `gap_unverified`

The filler could not establish success. Show the actual effect of answering yes.

```json examples/recovery/gap_unverified.json
{
  "issues": [
    {
      "code": "gap_unverified",
      "step": 4,
      "question_kind": "gap_unverified",
      "yes_effect": "skip_if_still_unverified",
      "next": "ask_user",
      "guidance": "I could not confirm the export. Do you want to skip it?"
    }
  ]
}
```

### PR 5 · User decisions and revision

**Offline checks.** Test a withdrawn compound request, a rejected completed step and a denied running plan. Verify retained progress, request-scoped bans and the step numbering on both outcomes of a revision.

#### `cancelled`

The user withdrew the request.

```json examples/recovery/cancelled.json
{
  "cancelled": true,
  "issues": [
    {
      "code": "cancelled",
      "next": "stop",
      "guidance": "Stop here. Do not delegate the request."
    }
  ]
}
```

#### `step_rejected`

A correction needs more detail. Keep the original numbering until the revision applies.

```json examples/recovery/step_rejected.json
{
  "revision_applied": false,
  "issues": [
    {
      "code": "step_rejected",
      "rejected_steps": [
        3
      ],
      "next": "revise",
      "guidance": "What should replace step 3? Keep the first two steps."
    }
  ]
}
```

#### `plan_denied`

The user stopped an approved plan.

```json examples/recovery/plan_denied.json
{
  "denied_plan": 7,
  "issues": [
    {
      "code": "plan_denied",
      "next": "stop",
      "guidance": "Keep this plan stopped until the user explicitly asks to resume it."
    }
  ]
}
```

### PR 6 · Waiting and tool failures

**Offline checks.** Check a delayed result after a detour, a plugin calling back into the session and an invalid step number through both Python and MCP. Verify that no retry spins or changes the plan.

#### `waiting`

A declared asynchronous result is still pending. This is normal progress.

```json examples/recovery/waiting.json
{
  "issues": [
    {
      "code": "waiting",
      "step": 5,
      "waiting_for": [
        "finished(job=42)"
      ],
      "next": "wait",
      "guidance": "Wait for the existing render job to finish."
    }
  ]
}
```

For manual submission the host associates the user's click with this
attempt. Recheck when the receipt arrives. Never dispatch a second click.

```json examples/recovery/manual-wait.json
{
  "issues": [{
    "code": "waiting",
    "step": 5,
    "ref": "render/submit",
    "attempt_id": "a17",
    "target": {"widget": "render", "element": "submit", "source": "app.Render"},
    "next": "wait",
    "guidance": "Wait for the user's action and check its receipt. Do not run it."
  }]
}
```

#### `planning_busy`

The session is waiting for host code.

```json examples/recovery/planning_busy.json
{
  "issues": [
    {
      "code": "planning_busy",
      "operation": "gap_filler",
      "next": "finish_plugin",
      "guidance": "Finish the current gap fill with the host tools before calling planning tools again."
    }
  ]
}
```

#### `invalid_input`

A tool argument is invalid for the current plan.

```json examples/recovery/invalid_input.json
{
  "issues": [
    {
      "code": "invalid_input",
      "tool": "continue_at_step",
      "argument": "step",
      "received": 8,
      "allowed_range": [
        1,
        4
      ],
      "next": "correct_input",
      "guidance": "Refresh the plan and choose an existing step."
    }
  ]
}
```

## How to decide whether to ship each group

For every case, exercise a real public call and its subsequent status
read where applicable. Compare the same inputs on the parent branch and
the PR. Assert the issue, suggested action, legacy fields, executed step
IDs and actual side effects. Include one successful recovery and one
case that stays blocked. Check the Python and MCP representations.
Update this record with results and any rejected approach in each PR.

Run the relevant offline suites plus `uv run pytest tests/test_docs.py`.
The docs runner excludes design notes, so validate these JSON snippets
separately against the implemented responses as each group lands. Run
the [request regressions](../../tests/test_request_regressions.py) for
route changes. Preserve working alternatives, ordinary waits and the
ability to resume after a detour. A new wrong action or duplicate
dispatch blocks release even if overall coverage improves.

## Offline experiment results

The question was whether a second YAML input list could prevent an
incorrect repeat or wrong-job reuse that exact requirements and host
verification could not. We also checked whether an unrelated old result
could suppress a legitimate new action. These probes ran on `90f000d`
in an isolated worktree with no production changes.

### First attempt — current runtime

The [offline experiment](../../benchmarks/recovery/test_reuse.py) uses
the actual feature loader, custom fact vocabulary, tracker and an in-memory
driver. A direct jump to Submit varied the actual preset (right, wrong,
absent), pin, stepwise mode, detour and state serialization. Each row uses
the same 48 states. Correct means exactly one dispatch with the requested
settings. A block is desirable when a pin prevents repair.

| Preset requirement | Correct | Wrong settings | Blocked |
|---|---:|---:|---:|
| None | 16 | 32 | 0 |
| Any preset | 24 | 16 | 8 |
| Exact bound preset | 32 | 0 | 16 |

Next, the driver accepted the first write but initially reported no
result. Revisit Submit with late evidence of this attempt, another attempt
with identical settings or no evidence. Vary the current preset, state
serialization and stepwise mode. Each row covers the same 24 states.
A false skip means the tracker completed on another job's evidence.

| Declared result | Correctly verified | False skip | Duplicate dispatch |
|---|---:|---:|---:|
| None | 0 | 0 | 24 |
| Any job | 8 | 8 | 8 |
| Matching settings | 8 | 8 | 8 |
| Exact attempt | 8 | 0 | 16 |

The exact attempt was a fixed fact in this fixture, not a generated ID.
The current loader rejected a generated job placeholder missing from
Examples. Exact requirements fixed the forward jump. No result pattern
alone protected against missing evidence. Keep a separate dispatch guard.

### Same inputs, different decisions

On 48 further backward jumps after confirmed success, matching settings
skipped all eight unrelated jobs. An attempt-specific result avoided
those false skips but dispatched again in all 16 cases with another job
or missing evidence. In a separate fresh request a matching old job
suppressed a legitimate new action. Track occurrence identity separately
from scenario and step names.

The comparison model used 27 input combinations (each field unchanged,
changed or unknown), seven evidence states, three occurrence scopes and
three original presets (including missing). Each requirement variant
therefore has 1,701 states, two of which should reuse (queued or finished).
An explicit three-key list and exact Given inputs both produced two
valid reuses and zero unsafe ones. A wildcard or absent preset gave 16
unsafe reuses per variant with inference alone. Comparing the host's
effective settings as well reduced those to zero. All rules in this
comparison already required a linked live job. These are enumerated
model decisions, not real job executions or different user utterances.

The first compatibility run passed 2,290 tests, skipping 25. Adding
the cached MCP extra gave 2,305 passes, 10 optional host skips and two
passing subtests. The configured QML host still uses blue/orange keys.
Collection failed against it unchanged. In a temporary copy, migrating
the sidecar keys made the 28 loader and binding tests pass after copying
the project metadata. Replay then exposed old step.blue and blue_tip
attributes. Mapping those integration references to action_target,
action_tip and explanation_tip gave 968 passes across test_c1, test_c2,
test_host_scenarios and test_host_requests. The suites overlap. The
copy is a compatibility probe, not evidence that the unchanged host
works. No live model or production render system was used.

### Additional stress cases and limits

An open panel alone suppressed a fresh write. A pre-dispatch read fault
followed by a tick led to one submission. A driver exception after the
click and a failed post-click observation each led to two. A tip and an
output were both included in the existing slot set, so using it as a
complete list of inputs is unreliable. A preset appeared in both the
action and its result, which rules out treating all Then slots as new IDs.

The isolated confirmation model enumerated 27,648 three-event sequences
across known and unknown outcomes, protected and ordinary steps, custom
and default wording, present and missing bindings, blocked and available
actions, and evidence arriving before any of three events or never.
Events included review, check, yes, no, stale answer and Next. It ended
with 8,256 reuses, 7,680 declines, 6,528 blocks, 2,752 attempts and
2,432 pauses. No sequence dispatched twice. This models serialized
answers and a truthful host. It does not test concurrent clients,
an actual QML warning, crash recovery or a dishonest host.

### Can a generated ID reach the next target?

An isolated host prototype used the real vocabulary parser and
`bind_step` to resolve `monitor/row[<job>]` to `monitor/row[42]`.
It checked immediate and delayed records, matching, missing and changed
settings, queued, finished and failed states, and five collections of
jobs. Of 90 combinations, four followed a queued job, four found a
completed job and 82 stayed held. An unrelated job did not obscure a
unique matching attempt. Two candidates for the same attempt blocked
reuse. The same 90 cases ran under driver, manual and filler labels.
Those labels share the same simulated evidence, not three integrations.
This verifies substitution after the host identifies an output. It
does not implement capture, vocabulary metadata or persistence.

**Decision.** Remove the proposed YAML lists. Keep the repeat guard
independent of output support. Reconsider if a real host can show a
case where a second list provides information unavailable from the
action, requirements and verified operation, and prove that the extra
configuration prevents a wrong decision without losing valid reuse.

Run `uv run --offline --extra mcp pytest -qs benchmarks/recovery` for
the 16 experimental checks. Counts represent repeated state combinations,
not independent tasks. These are diagnostic probes for the original
runtime, not regression assertions that unsafe behavior should persist.
At that stage the controls still needed implementation tests for each row in
the opening table, including concurrent cards, retained revisions,
manual and filler results, changed permissions and delayed callbacks.
The original experiments used simulations. The [implementation tests](../../tests/test_recovery_contract.py) now exercise output binding through the public API.

### Follow-up question — when would a list change the decision?

The first comparison always supplied three host input keys. A missing
value was represented by a present key with no value. That misses a
different failure where the host omits the key itself. Hold job identity
constant and vary which settings the scenario names and which the host
reports. Compare permissive inference, an explicit full list and a host
that accurately reports whether its evidence is complete. Also isolate
whether a list of output names can disambiguate two different results.

#### When would an author need to say more?

**Missing keys.** The [follow-up probes](../../benchmarks/recovery/test_reuse.py)
vary the preset requirement (exact, any, absent), the eight subsets of
three settings reported by the host and 27 combinations of requested
values (same, changed, unknown). All 648 cases have a linked result.
Each policy sees the same inputs. All three settings affect this job.

An explicit list stopped permissive inference in exactly six cases.
The host reported shot and frames but omitted preset. Shot and frames
matched. These are all six differences, with two possible requirements
per row. The explicit list and the host completeness check both paused.

| Preset requirement | Requested preset | Cases | Why permissive reuse is risky |
|---|---|---:|---|
| Any or absent | Unchanged | 2 | Correct by coincidence. The observed record lacks proof. |
| Any or absent | Changed | 2 | The old job uses the wrong preset. |
| Any or absent | Unknown | 2 | Equivalence cannot be checked. |

Across all 648 cases, comparing an explicit three-key list and requiring
the host to attest completeness before comparing inferred inputs made
identical decisions. The model supplies a truthful completeness flag.
Do not compute it from the presence of the returned keys themselves.
Prefer an exact Given when a preset is a prerequisite for the action.

**Which values matter?** A second model compared 16 possible sets of
relevant fields with 16 possible sets of changed values. It assumes
verified original and current values for shot, frames, preset and caption.
Imagine a caption that is sometimes a UI label and sometimes burned into
the output. A fixed three-field comparison reused incorrectly in eight
of 256 cases and paused unnecessarily in 57. Comparing all four fields
avoided wrong reuse but paused unnecessarily in 65. Supplying the exact
relevant set avoided both errors by construction. This is an upper bound
on what a correct declaration could achieve. It assumes perfect knowledge,
includes the empty set and does not test whether people author it correctly.

| Situation | Is more information needed? | Recommended source or fallback |
|---|---|---|
| Exact action inputs and requirements, verified result and complete effective settings | No | Reuse the matching occurrence. |
| A setting from an earlier step is required to execute | Yes, if missing on the action | Add an exact Given. A reuse list cannot repair a jump. |
| Original and current values are known, but which fields affect equivalence varies by scenario | Yes | Prefer host or fact-definition metadata. Consider an optional input list only if the author alone knows the distinction. Otherwise compare conservatively or pause. |
| A hidden default, changing permission or other important setting has no reliable recorded value | Yes | Ask the host for evidence or pause. Naming a field cannot recover the value. |
| Several results share a name or the same settings | Yes | Require an operation link and a unique verified result. An output list cannot identify a record. |
| An output is optional in one workflow and essential in another | Sometimes | Use declared results and downstream requirements. Consider an explicit output requirement only if neither can express the distinction. This variant remains untested. |
| No output support, a late reply or an unknown dispatch outcome | Yes | Keep the guard. Recheck or ask before repeating. Never require a YAML list just to get protection. |

The output-name probe compared zero, one and two records with the same
`job` field. Naming the field explicitly and reading it from the creation
fact returned identical candidates. Neither establishes ownership.

**Decision after the follow-up.** No tested case required a YAML section
specifically. Some cases require information beyond Gherkin. The choice
is where to put that knowledge. Keep the simple layout for now. If an
actual host cannot supply equivalence metadata, retain confirmation.
Revisit an optional declaration only with a paired success and failure
fixture that demonstrates the missing distinction. Do not enable reuse
merely because the known subset of values matches.

## Implementation results

### PR 1 — execution and verification

The [authoring tests](../../tests/test_repeat_authoring.py) cover
Gherkin-only policy, optional paired copy and per-invocation strict lint.
Both files use 1.1.0 for protected actions or generated results. Initially
the writer upgraded ordinary layouts too, breaking older pairs. It now
keeps ordinary scenarios at 1.0.0. See [authoring](../getting_started.md#ask-before-repeating-an-action).

[Tracker tests](../../tests/test_repeat_guard.py) and [host checks](../../tests/test_recovery_contract.py)
exercise late receipts, saved state, detours, lost observations, two clients,
stale answers and MCP. The first guard also stopped retries of read-only
explanations and failed three plan-review tests. Limiting uncertain
dispatch history to actual actions fixed those regressions. The focused
tracker and contract run passed 229 tests. The [QML suite](../../tests/test_qml_plan_card.py)
passed 38 tests. A host must still attest the complete inputs and exact
operation. The test host uses in-memory records. No guarantee survives
an unrecorded crash or an unrelated write outside the driver.

### PR 2 — route selection

The single shot-list pin now reports the blocked filter instead of
offering a render. The same request with three pins also stops. An
explicit render and a valid second surface still work. See [pinned
routes](pinned-route-recovery.md) and [host checks](../../tests/test_route_issues.py).
The combined route, handoff and receipt check passed 486 tests.
The guard checks authored terminal outcomes. Equivalent results do
not prove that all intermediate effects are equal.

### PR 3 — wording and identity

The [resolver tests](../../tests/test_request_issues.py) cover unverified
targets and host-approved choices. An ambiguous request neither binds a
sample nor starts an action. The first integration omitted the session
argument on the shared decision serializer. Ruff caught it. Passing the
session explicitly also lets status report just the current choice.
The combined route, choice and handoff run passed 538 tests.

### PR 4 — partial coverage and unmet requirements

[Gap tests](../../tests/test_gap_issues.py) keep two identical uncovered
requests distinct after approval, retain the active detail and retire
only the skipped occurrence. The first version read stepwise mode from
the state instead of the tracker. The required user action case caught
it. The integrated run passed 175 tests. After adding runtime pin and
question effects the focused run passed 122 tests. A failed plugin now
reports a safe description while its nested span records the exception.

### PR 5 — decisions and revisions

Cancellation stops the current request. Denial retains a one-use
plan ID. Failed revisions keep the rejected positions attached to the
original numbering. An archived correction cannot change another active
request. A mixed correction that did apply remains runnable. See
[revision tests](../../tests/test_plan_review.py). The combined run
with coverage and request evidence passed 537 tests.

### PR 6 — waits, busy sessions and invalid arguments

The [tool tests](../../tests/test_tool_issues.py) cover both status
readers, detours, re-entry and malformed arguments. The SDK initially
prefixed JSON errors with text, which prevented direct decoding. The
MCP adapter now returns JSON text for these failures. Bounds checks
reject negative positions before dispatch. The first wait test used
the derived look target as a constructor argument. Using the authored
explanation target verified that the issue includes the QML source.

A protected manual step could remain blocked after the user acted.
The tracker now associates the wait with an attempt and checks for
a receipt or a newly satisfied declared result. Generated IDs always
need a receipt. An old result still visible after confirmation cannot
prove a second action. The [manual tests](../../tests/test_recovery_contract.py)
exercise both paths without dispatching a click. All 19 focused tests
passed. The earlier broad run excluding documentation passed 3,885
tests with 15 skips before the two manual regressions were added.
Host-specific receipt verification remains the adapter's responsibility.
