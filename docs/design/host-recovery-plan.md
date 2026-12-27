# How a chatbot recovers when a plan stops

A request to submit a render can stop before the click, after the click
or while the job is running. The distinction matters. A read failure
before the click leaves the action pending. A lost reply after the click
can mean a job already exists. A running job only needs observation.

## How the host distinguishes calls from plan state

[Response version 2](../responses.md#choose-a-planning-response-version)
is the default. It separates the operation's outcome, the addressed plan, outstanding
issues, events from this call and operation-specific results. A revision
can apply while an intent remains uncovered. A status read can report a
pending correction without appearing to reject the request again.

Both reads report the same open question and issues. `show_plan` includes
every step. `plan_status` includes the count and only the active step.
The optional [status callback](../responses.md#check-progress-or-receive-updates)
sends that same short reply when progress changes, including after a
host reports that a job has finished.
[MCP subscribers](../responses.md#subscribe-to-plan-changes-over-mcp)
receive the URI of the changed read. They fetch its latest value before
acting. The server compares each watched reply once per operation, even
if several clients watch it. An unchanged observation sends nothing.
A step's `key` tracks its occurrence
within the revision even when a repair inserts steps and changes display
numbers. The host uses the current one-based number for navigation.
A denied plan keeps its archive ID. A failed correction of that archive
cannot replace a different active request.

Version 2 groups question fields in `plan.question` and issue evidence
in `issues[].details`. Cancellation and denial are outcomes. The
[contract tests](../../tests/test_plan_response.py) exercise the Python
and MCP boundaries. The examples below use the flat fields returned by
`PlanTools(session, response_version=1)`. In the default response,
read `plan.coverage`, `plan.matching.handoff` and `plan.gaps`.
Read issue evidence such as `target` under `issues[].details`.

## What the host receives

[PlanTools](../../src/clew/plan_tools.py) reports active problems in
`issues`. Each entry has a stable `code`, a recommended `next` action
and human-readable `guidance`. An empty array means there is no current
issue. The host can still use `covered`, `handoff`, `gaps` and progress
events. The [response examples](#response-examples) show excerpts.

- `step` and `intent_index` count from one. Two identical requests at
  different positions can have different outcomes. The host resumes
  only the outstanding work.
- `ref` identifies a curated step. `dispatch` describes an attempt.
  Dispatch alone cannot establish that a write succeeded.
- `question_kind` and `yes_effect` distinguish consent from a request
  for data, a fresh observation or permission to skip a gap.
- Active issues appear on status reads while their cause persists.
  A busy session or invalid argument affects the rejected call. A
  cancellation ends the request. Denial retains the plan ID for explicit
  reapproval.

Python callers can inspect `issues` on `ToolFailure` and `PlanningBusy`.
The [MCP adapter](../../src/clew/mcp_server.py) carries the diagnostic
as JSON error text. The host can handle the code without reading logs
or interpreting exception prose.

### Authored targets

When a check identifies a control, the issue can include its widget,
element and original [Python or QML source](target-schemes.md). For
example, two controls in a layout can refer to different kinds of source.

```yaml examples/recovery/targets.layout.yaml
__version__: "1.1.0"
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

The source helps the host locate a control. The host owns execution.
A reference grants no permission to click, import a class or bypass a
[pin](pinned-route-recovery.md). An unmatched request has no inferred
control.

## How repeat protection works

The tracker distinguishes a completed action from an attempt whose
outcome is unknown. A completed action with `# repeatable: false`
requires consent before another dispatch. An unknown outcome always
requires verification or a fresh decision, even on a repeatable step.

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

A saved view restores presentation only. A jump changes where execution
continues. The tracker keeps the attempt associated with the same step
occurrence through detours, saved state and revisions that retain it.
A fresh request has its own history. ClewKit cannot detect an external
write that the host never associates with an attempt.

### Inputs and generated results

A jump to Submit can start from any screen. The tracker checks the
action's own prerequisites. It cannot assume that an earlier step
configured the requested preset. An exact `Given` distinguishes the
requested preset from any selected preset.

```gherkin examples/recovery/reuse.feature
# __version__: 1.1.0
Feature: Render a shot
  Scenario Outline: Submit a render
    # step: submit-render
    # repeatable: false
    # repeat-message: You already submitted a job for <shot>. Repeating this step could create another job.
    # repeat-confirm: Submit another job
    # repeat-confirm-tip: Submit a new render for <shot> and leave the previous job intact.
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

The host supplies `<shot>`, `<frames>` and `<preset>` through proposal
bindings or a later binding call. The Examples row supplies sample
values. It provides no evidence of what the host submitted.

```json examples/recovery/propose-inputs.json
{
  "request": "Render sh0030",
  "bindings": {"shot": "sh0030", "frames": "1001-1100", "preset": "preview"}
}
```

The host's fact definition identifies `<job>` as a generated output.
The host associates the operation with `attempt_id`. Its read-only
`lookup_result` returns a [verified receipt](../recovery.md#verify-a-previous-result)
when it can identify a unique operation and verify all effective
settings, including hidden defaults. A verified ID of `4821` binds the
next target to `job_monitor/row[4821]` without another submission.

| Evidence | Consequence |
|---|---|
| Same occurrence, matching inputs and verified output | The tracker uses the result and continues. |
| A matching shot and frame range but an unknown preset | The host cannot verify equivalence. The repeat guard stays active. |
| Two jobs with identical settings | Only an operation link distinguishes the intended job. |
| A delayed response or changed permissions | The host can recheck without dispatching. Missing proof leaves the action unresolved. |
| A manual action with no generated output | If a declared result was missing at the start of the wait, observing all results can complete the step. An already visible result cannot prove a new action. |

For example, the host can verify this record from a submission response
or a later job update. The adapter converts the record into a
`StepReceipt` containing the corresponding facts.

```json examples/recovery/host-result.json
{
  "attempt_id": "a17",
  "inputs": {"shot": "sh0030", "frames": "1001-1100", "preset": "preview"},
  "outputs": {"job": "4821"},
  "status": "queued"
}
```

For a verified submission with no remaining blockers, the host sees
the generated binding in the plan response.

```json examples/recovery/reused.json
{"issues": [], "bindings": {"shot": "sh0030", "frames": "1001-1100", "preset": "preview", "job": "4821"}}
```

A separate YAML `reuse:` list would duplicate the action's known inputs
and outputs. It could name a hidden setting, but it could neither recover
its value nor establish which job belongs to the attempt. The scenario
expresses prerequisites and the host verifies the actual operation.
The [offline comparison](../../benchmarks/recovery/README.md) illustrates
why matching a subset of the settings is insufficient.

### Strict lint for repeat prompts

The [Gherkin authoring rules](../getting_started.md#ask-before-repeating-an-action)
allow generic wording by default. `clew lint --strict` requires
`repeat-message`, `repeat-confirm` and `repeat-confirm-tip` on protected
actions. The warning and tooltip can use bound input slots. The label is
literal. ClewKit supplies the descriptions for pausing, reviewing the step
and checking an uncertain result. Only the host driver runs the action.

### What the user sees

The live [plan card](../../src/clew/qt/qml/ClewKit/PlanCard.qml) shows
a persistent decision for a protected repeat.

![QML-test pauses before repeating the completed review](../images/repeat.png)

With the example above
and a bound shot of `sh0030`, the host receives a question like this.

```json examples/recovery/replay.json
{
  "status": "asking",
  "question_kind": "confirm_repeat",
  "question_id": "q17",
  "question": "You already submitted a job for sh0030. Repeating this step could create another job.",
  "confirm_label": "Submit another job",
  "confirm_tip": "Submit a new render for sh0030 and leave the previous job intact.",
  "issues": [{
    "code": "repeat_confirmation_required",
    "step": 5,
    "ref": "render_shot/submit-render",
    "next": "ask_user",
    "yes_effect": "repeat_once",
    "guidance": "You already submitted a job for sh0030. Repeating this step could create another job."
  }]
}
```

**Keep paused** leaves the action untouched. **Review step 5** shows
the step without running it. **Submit another job** authorizes one
attempt through the existing host driver, subject to current pins and
requirements. The answer refers to the current `question_id`. A stale
answer cannot authorize a later attempt.

If the result is uncertain, the card offers **Check again** through
`recheck_plan`. The warning describes uncertainty because claiming the
job succeeded could mislead the user.

```json examples/recovery/held.json
{
  "status": "asking",
  "question": "The app could not confirm the result of step 3. Trying again could duplicate its effects. Try again?",
  "question_kind": "confirm_retry",
  "issues": [
    {
      "code": "result_unverified",
      "step": 3,
      "dispatch": "attempted",
      "next": "ask_user",
      "yes_effect": "retry_once",
      "guidance": "The app could not confirm the result of step 3. Trying again could duplicate its effects. Try again?"
    }
  ]
}
```

## Response examples

Each JSON excerpt shows ClewKit’s issue fields. The example chatbot
response below it illustrates what the host might say using that evidence. The values of `next` describe decisions the host can make. The
[planning guide](../planning.md) describes the corresponding tools.

### Execution and verification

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
      "guidance": "Check the result before retrying. This action may have taken effect."
    }
  ]
}
```

**Example chatbot response**

> I can’t verify the submission. I’ll check the job list before trying again.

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
      "guidance": "Reconnect and read the screen again."
    }
  ]
}
```

**Example chatbot response**

> I couldn’t read the screen. I’ll reconnect before continuing.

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
      "guidance": "Check the result before retrying. This action may have taken effect."
    }
  ]
}
```

**Example chatbot response**

> The job may already exist. I’ll check before submitting again.

### Matching and pins

#### `blocked_by_pin`

A pin blocks the requested route and no equivalent route is available.
During planning, [ClewKit supplies a fixed instruction](../../src/clew/_route_issues.py).
The pin identifies the locked widget. The target identifies the control
the step needs. Neither the gap filler nor `repeat-message` supplies
this guidance.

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
      "guidance": "Keep the pin. Ask the user to do the blocked action or unpin the control.",
      "intent": "open the shot in the shot list",
      "ref": "open_shot/filter-shots"
    }
  ]
}
```

**Example chatbot response**

> The shot list is pinned, so I can’t change its filter. Would you like to change the filter yourself or unpin the shot list?

The host can produce that sentence with a simple template. Here,
`shot_list` becomes “shot list” and `filter` names the affected control.
The whole list is pinned. A pin on just `shot_list/filter` would leave
other controls available. In a target such as `shot_list/row[<shot>]`,
a verified binding can supply a value like `sh0030`. An unresolved slot
or opaque ID gives the host no reliable display name. The generic
instruction still works in that case.

During execution the [tracker](../../src/clew/tracking.py) builds an
unpin question from the step, pins and conflict reasons. The issue
uses the question text as guidance and reports `yes_effect: recheck_pin`.
Answering yes checks the current state without removing a pin.

#### `unverified_route`

The steps could not be verified on this screen, or the surviving route changes the goal.

```json examples/recovery/unverified_route.json
{
  "issues": [
    {
      "code": "unverified_route",
      "intent": "open the shot in the shot list",
      "next": "observe",
      "guidance": "Check the current screen and prerequisites before trying another route. Do not run a partial or uncertain route."
    }
  ]
}
```

**Example chatbot response**

> I can’t verify a route that just opens the shot. I’ll check the current screen.

#### `no_match`

No curated route was found and there is no more specific blocker.

```json examples/recovery/no_match.json
{
  "issues": [
    {
      "code": "no_match",
      "intent": "export a contact sheet",
      "next": "host_fallback",
      "guidance": "Check whether the host can handle the whole request while preserving its scope, pins and rejected steps. Ask the user if any part is unclear."
    }
  ]
}
```

**Example chatbot response**

> I’ll check whether this app can export a contact sheet another way.

### Wording, identity and choice

#### `unverified_request`

The wording could not be interpreted in full.

```json examples/recovery/unverified_request.json
{
  "issues": [
    {
      "code": "unverified_request",
      "request": "Open A and B if approved",
      "next": "clarify",
      "guidance": "Check the entire request in context. Clarify any uncertain owner, condition or correction before acting. Never execute a prefix or a withdrawn action."
    }
  ]
}
```

**Example chatbot response**

> Does the approval condition apply to both shots?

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
      "guidance": "Check the requested ID, owner and restrictions with the app. Do not substitute another record or an example. Ask if the intended record is unclear."
    }
  ]
}
```

**Example chatbot response**

> I couldn’t verify that sh0030 belongs to Project A. Which project should I check?

#### `ambiguous_target`

A specific choice is pending. Only include options the host has verified and authorized for display.

```json examples/recovery/ambiguous_target.json
{
  "issues": [
    {
      "code": "ambiguous_target",
      "slot": "project",
      "choices": [
        "A",
        "B"
      ],
      "next": "supply_choice",
      "guidance": "Which project did you mean? Verify the chosen ID in the original request before proposing it again."
    }
  ]
}
```

**Example chatbot response**

> Which project did you mean, A or B?

### Coverage, prerequisites and gaps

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
      "guidance": "Handle only the uncovered part: export a contact sheet. Keep completed work."
    }
  ]
}
```

**Example chatbot response**

> The plan covers opening the shot. I’ll handle the contact sheet export separately.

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
      "guidance": "Could not verify a value for version. Skip this step?"
    }
  ]
}
```

**Example chatbot response**

> Which version should I select?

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
      "guidance": "Could not verify export a contact sheet. Skip this step?",
      "intent": "export a contact sheet"
    }
  ]
}
```

**Example chatbot response**

> I couldn’t confirm the export. Would you like to skip it?

### User decisions and revision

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

**Example chatbot response**

> I’ve stopped working on that request.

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
      "guidance": "ClewKit needs more detail to apply the correction. Ask what should replace the rejected steps, or call revise_plan with the same step numbers and the full ordered revised_intents, including the accepted intents."
    }
  ]
}
```

**Example chatbot response**

> What should replace step 3?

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

**Example chatbot response**

> I’ve stopped this plan.

### Waiting and tool failures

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
      "guidance": "Wait for the pending result. Do not start the action again."
    }
  ]
}
```

**Example chatbot response**

> I’m waiting for render job 42 to finish.

For manual submission the host associates the user's click with this
attempt. Recheck when the receipt arrives. Never dispatch a second click.

```json examples/recovery/manual-wait.json
{
  "issues": [
    {
      "code": "waiting",
      "step": 5,
      "ref": "render/submit",
      "attempt_id": "a17",
      "target": {
        "widget": "render",
        "element": "submit",
        "source": "app.Render"
      },
      "next": "wait",
      "guidance": "Wait for the user's action and check its receipt. Do not run it."
    }
  ]
}
```

**Example chatbot response**

> I’ll wait for you to click Submit.

#### `planning_busy`

The session is waiting for host code.

```json examples/recovery/planning_busy.json
{
  "issues": [
    {
      "code": "planning_busy",
      "operation": "gap_filler",
      "next": "finish_plugin",
      "guidance": "ClewKit is waiting for its gap filler step to finish, so planning tools are unavailable. If you are doing that step, finish it with your other tools. Do not call a planning tool again until it is done."
    }
  ]
}
```

**Example chatbot response**

> I’ll finish the current task before asking ClewKit to continue.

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
      "guidance": "Refresh the plan and choose a step from 1 to 4."
    }
  ]
}
```

**Example chatbot response**

> This plan has four steps. Which one did you mean?
