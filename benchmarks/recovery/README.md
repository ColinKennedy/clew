# Host recovery experiments

These baseline probes describe the original behavior. The [host recovery
contract](../../docs/design/host-recovery-plan.md) describes the current API.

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

## Offline experiment results

The question was whether a second YAML input list could prevent an
incorrect repeat or wrong-job reuse that exact requirements and host
verification could not. We also checked whether an unrelated old result
could suppress a legitimate new action. These probes ran on `90f000d`
in an isolated worktree with no production changes.

### First attempt — current runtime

The [offline experiment](test_reuse.py) uses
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

The tests found no case where an extra YAML list established the
identity of a previous operation. The host still needed to verify
that the observed result belonged to the attempt.

Run `uv run --offline --extra mcp pytest -qs benchmarks/recovery` for
the 16 experimental checks. Counts represent repeated state combinations,
not independent tasks. These are diagnostic probes for the original
runtime, not regression assertions that unsafe behavior should persist.
The [contract tests](../../tests/test_recovery_contract.py) exercise
output binding through the public API.

### Follow-up question — when would a list change the decision?

The first comparison always supplied three host input keys. A missing
value was represented by a present key with no value. That misses a
different failure where the host omits the key itself. Hold job identity
constant and vary which settings the scenario names and which the host
reports. Compare permissive inference, an explicit full list and a host
that accurately reports whether its evidence is complete. Also isolate
whether a list of output names can disambiguate two different results.

#### When would an author need to say more?

**Missing keys.** The [follow-up probes](test_reuse.py)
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
