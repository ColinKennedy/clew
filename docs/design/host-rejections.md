# Reporting blocked requests to the host

This investigation describes the baseline. See the [recovery plan and
implementation results](host-recovery-plan.md#implementation-results)
for the changes and remaining limits.

A chatbot needs to know whether to stop, ask, wait or try another route.
For example, after “Play this version, actually stop”, treating a declined
plan as permission to play via a different tool would defeat the correction.
Today the planning tools return coverage and guidance. Check whether those
distinguish cancellation from a missing scenario and whether later failures
preserve enough state to recover without repeating actions.

## What the host sees

[Plan.handoff](../../src/clew/planning.py) already distinguishes a wording,
target or route verification failure, a pin conflict and a general miss.
Cancellation has its own flag and no handoff. Keep that distinction.
[Existing checks](../../tests/test_conversation_handoff.py) also protect
the original wording and prevent execution of uncertain prefixes.
[Revision](../../src/clew/plan_tools.py) has another useful distinction.
`revision_applied` says whether the old plan still owns the step numbers.
Denial retains an ID for explicit reapproval. A negative answer to a
tracker question pauses the plan. None of these signals authorizes trying
the declined action through the host.

## Offline probes

Used the [plan review fixtures](../../tests/test_plan_review.py), their
`make_planner`, ranking library and index, default PlanTools, PlanTracker
with that library and [FakeDriver](../../tests/fakes.py) at START.
The itemizer returned the input as one intent except for the mixed case.
No model or live host was involved.

1. Proposed “open the shot in the shot list” with three sets of all-scope
   pins. Without pins the proposal selected the project, filtered shots
   and opened the shot. Pinning only `shot_list` produced a selection gap
   followed by four render steps including `submit-render`. The response
   said `covered=true`, `requires_review=false` and gave no guidance.
   Nothing auto-ran. Pinning `project_picker`, `shot_list` and `shot_detail`
   instead gave only a gap and `no_match`. Repeating with
   `Planner.plan_request(..., trace=True)` showed the rejected filter
   action and its pin. The packet lists all pins without identifying
   that conflict. The ranker's `e.pinned` also holds user bans, completed
   actions and record mismatches. Treating every entry as a pin conflict
   would misreport those cases.
2. With no pins, held back `selected` using the driver's `deferred`
   argument. Approved the same request with no bindings. The driver
   executed pick-project once. The error message named the missing
   selection. Immediately calling `plan_status` returned error with
   empty events. Neither it nor `show_plan` explained the failure.
   Calling `advance_plan` increased driver executions from one to two
   for that same step. This demonstrates repeated dispatch. Whether a
   real write would duplicate depends on the driver and observed facts.
3. Split “x” into the same shot intent and “reticulate the splines”.
   With normal observations and a filler returning GapFillResult(False,
   "offline"), the proposal listed the second intent as uncovered.
   Approval ran three steps and asked whether to skip step four.
   `show_plan` still had the active gap but hard-coded an empty
   `uncovered_intents` and null guidance. The filler detail appeared
   only in the question text. Approval and status omitted the question
   kind that `show_plan` provided.

## Proposed order of work

1. Check that an alternative still serves the requested goal after
   filtering. Reject an unrelated action even if it mentions the same
   object. Test the three pin sets above and a valid alternative on
   another surface. Capture specific blockers on otherwise eligible
   routes during selection, separately from ranking traces. Preserve
   pins and bans when suggesting alternatives. Ask before changing a lock.
2. Retain the current failure on the tracked plan and expose it through
   [PlanTools](../../src/clew/plan_tools.py) on the original call, status
   and refresh. Include the step number and ref, missing facts, whether
   execution was attempted, and a recovery action. Distinguish observation
   failure before dispatch, unknown outcome after dispatch and observed
   missing results. Recheck before retrying. Require explicit authorization
   to replay an uncertain side effect. Clear resolved failures and test
   detours, revisions and late results.
3. Share the same pending question and remaining intent data across those
   responses. Include the relevant pins, slots or facts and what answering
   yes does. In [Session.answer](../../src/clew/session.py) yes can skip
   unverified work, while a pending record choice requires a recheck.
   A host should ask for the record in that case. Preserve completed steps
   and never hand the entire mixed request back for execution.
4. Keep expected refusals separate from tool misuse and infrastructure
   failures. [MCP](../../src/clew/mcp_server.py) turns ToolFailure and
   PlanningBusy into text. Preserve the useful busy instruction to finish
   the outstanding plugin call. Give callers stable reasons for busy,
   stale step and invalid input without parsing prose. Check both Python
   and MCP responses, including one-based step numbers, before shipping.

This investigation changes no runtime behavior. The proposed recovery
actions have not been tested. Run `uv run pytest tests/test_conversation_handoff.py tests/test_plan_review.py tests/test_reentry.py`
for the existing contracts. All 530 tests passed. The probes above extend
beyond those assertions.
