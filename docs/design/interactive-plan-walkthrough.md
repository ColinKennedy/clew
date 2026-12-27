# Interactive plan walkthrough

This is the execution follow-up to [Plan review and retry](plan-review-and-retry.md).
That work covers proposals, rejection, corrections and the MCP retry loop. This document
covers what happens once a person accepts a plan, including one assembled from several
scenarios. The chat card is the control surface in the host. ClewKit owns progress and
verification. The host owns widgets, input and saved views.

The target AI integration uses MCP alone. The host's mix of direct Python
calls and MCP reflects its development history. The card is optional, and
an MCP client must be able to follow the walkthrough without it.

## What the user should experience

- Approve the proposed steps. See the current step before anything runs.
- Take as long as needed. There is no countdown. Use the app directly or ask it to
  perform the current action. Read a look-only step before choosing to continue.
- For a step requiring personal input, show what to do and where. Check the actual
  result. A click on Continue, an unrelated selection or elapsed time cannot substitute
  for that result.
- Select an earlier step to revisit its view. Inspect it or continue from there.
  Going back must never resubmit a job, undo an edit or silently change a pin.
- Leave the plan, work elsewhere, then resume from the current screen. Resuming never
  requires restoring an earlier layout.
- Keep the existing option to reject pending steps and explain a correction. Preserve
  completed work through review and approval.

## 1. Advance one step at a time

- [x] Give reviewed chat sessions an explicit manual advancement policy. Preserve the
  automatic path for batch evaluation, replay and hosts that depend on it.
- [x] Separate accepting a plan from executing its first action. Publish the initial
  state and save the starting view. Do the same for an accepted revision.
- [x] Re-observe before every advance. If the person already did the step, record it
  without executing the action again. Stop there so the next action is a fresh choice.
- [x] Limit each command to one step. Check resume, answers, jumps, gap completion,
  inserted prerequisite repairs and the final step as well as ordinary advancement.
  Finish without an extra click when the last result is verified.
- [x] Make the current step, progress and available action clear in the card. Keep
  rejection, slot fields and typed commands usable. Prevent a queued double-click
  from advancing two different steps.
- [x] Keep the card and MCP on the same session. Expose what is waiting and the next
  step. Reading status cannot cause an action.

## 2. Wait for the person

- [x] Distinguish a user action from an action the driver may perform. Require an
  observable result for a user action. Keep existing scenario files compatible.
- [x] Present the target and instruction without simulating the user's action.
  Allow the person to make a selection, edit a field or satisfy a requirement in
  the app, then explicitly check the result. A failed check leaves the step pending.
- [x] Reuse the existing fact checks and slot values. Verify the intended object,
  including after a screen change. Do not let a repair, AI fallback or jump silently perform
  a required personal action.
- [x] Keep job completion, missing facts, layout questions, pins and unverified
  gaps distinct. A job notification offers a return to the plan. It does not drive
  the next step while the person is elsewhere.

## 3. Revisit earlier views

- [x] Capture a view on the GUI thread at approval and after each completed step.
  Keep layout, visible and collapsed panels, selections, filter and scroll positions.
  Store views in memory for the active plan, indexed by stable step identity.
- [x] Restore a selected view directly. The scenario player's full checkpoint also
  rewinds data and jobs. Never use that behavior for chat history.
- [x] Keep current pins in force. If restoration would violate one, explain the
  conflict and leave protected state alone. Handle missing or stale checkpoints
  without replaying earlier actions.
- [x] Keep execution progress separate from the view being inspected. Let the
  person return to the latest view or continue with pending work from the restored
  screen. Re-observe and repair only what the next action needs.
- [x] Retain completed views through a revision and inserted repairs. Clear stale
  history on replacement or abandonment. Never associate a view with an unrelated
  step that happens to have the same number.

## 4. Binding regression tests only

- [x] Reproduce “Open shot 30” and “Open shot 40”. Both should supply explicit
  values. An example that happens to match the request is insufficient.
- [x] Request sh0030 and its frame range. Check the binding, card and final selection.
  A scenario with a literal sh0040 used to override a correct binding.
- [x] TODO(binding) Keep the known failures visible while binding is being developed
  separately. Do not change extraction, scenario matching or defaults in this work.

The [later matching work](outcome-matching.md#what-still-fails) fixed
the full-ID inspection. The reference app now requires
`test_inspection_keeps_the_requested_shot_through_execution` to pass.
The two number-only requests in
`test_spoken_shot_number_is_an_explicit_binding` still have strict
expected failures.

## 5. Acceptance checks

- [x] Exercise approval, manual completion, premature continuation, an ordinary
  driver action and a look-only step. Verify exactly which actions ran.
- [x] Leave the screen between steps. Resume, repair missing prerequisites and
  confirm completed edits and job submissions stay complete. Repeat after a
  mid-plan correction.
- [x] Restore earlier and later views, including after completion. Verify selections,
  layout, pin protection and unchanged job or edit history.
- [x] Verify the same progression via the chat card and MCP. Run focused ClewKit
  and host suites, plus documentation checks. Record exact results below.

## Walk through it in the host

- Launch host with a built ClewKit index, an ACP agent and plan review enabled.
  Use the normal chat card. The separate scenario player has its own controls.
- Select ORBIT and sh0040. Ask to select a task and change its status to in progress.
  In the proposal, check the task value and confirm the first step is marked
  **[your action]**. The reference scenario is **update_task**.
- Choose **Approve**. The current row becomes bold. The task remains unselected.
- Choose **Show me where** to reveal the task list. Choose **Check my action**
  before selecting a task. The same row must remain current.
- Select the indicated task yourself. Choose **Check my action** again. The task
  selection is verified. The status still has its original value.
- Choose **Run step 2** to change the status. Choose **Starting view** to inspect
  the original screen. The status change remains in the data.
- Use **Revisit** beside a completed step, or type “back to step 1”. For the starting
  view, type “back to start”. Use **Return to plan** if a layout change has moved the card
  out of sight. Select the most recent completed row to return to its saved view.
- To continue from the screen in front of you, use “next”, “continue” or “resume”.
  An explicit “continue at step N” changes the execution position and can run that
  step again. Use **Revisit** for inspection, especially after an edit or job submission.

## Implementation and limits

- **ClewKit** — pass `PlanTracker(driver, library=library, stepwise=True)` into
  `Session`. A reviewed plan waits at approval. A call to `advance()` can complete
  one action, recognize an existing result, expose a repair or ask a question.
  The tracker rechecks observed facts. A repair can change the numbering.
  For [ordinary work outside the card](observed-progress.md), call
  `external_update()` after the host changes. The card shows **Verified**
  for observed work and **Ran** for an executed action. Independent steps
  can show **Verified** while an earlier step remains current.
- **Scenario authoring** — add `perform: user` beside `blue` for an action the person
  must take. Include a `When` and an observable result. The loader validates these
  fields. The writer and serialized tracker state retain the annotation. Existing
  steps remain driver-capable. Only the task selection example opts in here.
- **Verification** — the tracker can verify a result, including one already present
  on screen. It cannot prove who caused the result. A host requiring identity or
  explicit consent must expose that as a separate observed fact.
- **MCP** — `approve_plan` prepares the plan. `show_plan` and `plan_status` report
  `stepwise`, `current_step` and `requires_user_input` on the running walkthrough.
  Call `advance_plan` once on a user's request. Do not loop through the steps.
  `continue_at_step` cannot jump past a pending personal action.
- **Saved views** — the host's `integration/history.py` stores snapshots in memory
  for the active plan. The [optional view provider](plan-view-restore.md)
  shares them across MCP, the card and chat. A skipped
  range has no intermediate views to restore. The app checks that saved records
  still exist. A content pin blocks restoration conservatively because changing
  a parent selection can affect multiple panels. With layout pins, dock positions
  stay in place and only unpinned panels regain visibility and collapse state.
- **Automatic execution** — hosts that omit `stepwise=True`, including automated
  tests and standalone scenario replay, retain their existing execution policy.
  Hosts remain responsible for authorization.

## Optional follow-up

- Ask about autoplay only if users request it. It would be opt-in for steps that
  need no input. It must stop before personal actions, questions, jobs, pauses
  and unresolved gaps. There is no speed control in this design.

## Test map

Verification on 2026-12-20

- ClewKit's full suite passed all 409 tests, including the executable documentation.
- The four host suites below passed 53 tests with three expected binding
  failures. These walkthrough checks used offscreen Qt and a scripted agent.
- Ruff and mypy passed on the changed Python source files in both repositories.

### Reproduce the checks

- In clewkit, run `uv run pytest tests/test_plan_review.py -k stepwise` for
  personal input, saved tracker state, form replies, job notifications and repairs.
  The tracker round trip tests progress and facts. View snapshots belong to the host.
- Run `uv run pytest tests/test_c1.py tests/test_telemetry.py` for sidecar
  validation, writer round trips and the trace for a single MCP advance.
- In host, run `uv run pytest tests/test_plan_review.py -rx` for real QML
  controls with the scripted ACP agent, including the MCP-to-card handoff.
  The job case uses a fake clock to finish a job while the user is away.
- Also run `uv run pytest tests/test_q7.py tests/test_integration.py tests/test_detours.py`
  in the host to check the standalone player, chat integrations and resumption.
- The binding cases are strict expected failures. Remove their marks when the
  binding work lands. A passing case with its mark still present fails the suite
  so the TODO cannot silently become stale.
