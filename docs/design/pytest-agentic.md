# Collect agent attempts in pytest

An app author wants to rerun just the orange guidance attempt for the second
example of open_shot. Headless discovery already splits Examples rows, but
the evaluation runner returns a list after running the selected combinations.
The host currently has to implement pytest collection itself.

Success means Python discovery and pytest collection agree on stable IDs,
collection needs no agent or app, and selecting one ID runs and grades just
that attempt. Keep pytest optional and reuse the replay and grading contracts.

The first plugin test collected 36 IDs from one plain scenario and two
outline rows across six modes and two repeats. Selecting the second orange
attempt for the last row ran one test. The first privacy checks missed the
dynamically called pytest hooks until we listed them in the public interface.
Both checks then passed.

## Decision

Ship explicit plugin loading with the pytest extra. An automatic pytest
entry point would load ClewKit in unrelated test suites too. The host still
supplies the session, so collection never needs credentials or an LLM.
[Discovery tests](../../tests/test_pytest_plugin.py) cover matrix IDs and
selection. [Telemetry tests](../../tests/test_telemetry.py) exercise grading.

A clean Python 3.11 wheel install discovered three rows without pytest.
Adding the pytest extra passed all six tests in test_testing.py and
test_pytest_plugin.py. The first tutorial check caught import formatting
and showed why running a test file as a script was insufficient. The
[docs check](../../tests/test_docs.py) now invokes both test runners.
These checks use stand-ins and do not measure a live agent's performance.

The first [Windows matrix run](https://github.com/ColinKennedy/clewkit/actions/runs/50967361977)
selected Python 3.15.3 for stable. ONNX Runtime 1.32.0 had no compatible
distribution, so installation stopped before pytest. Check syntax on the
latest stable interpreter and fall back to 3.14 for tests only on that
specific install error. A compatible lock automatically restores the full
stable run. Keep 3.11 and 3.12 strict.

## Traversal grading and the gap judge

An agent can reach the expected end state after opening an unrelated panel.
The evaluation should distinguish that run from one that follows the authored
route. The current grader combines step-ID edit distance with recorded
off-route events and independently checks any declared end requirements.
Blue and look targets and layout changes contribute widget IDs to a route-wide
allowlist. Allowed interactions earn no separate points.

The source audit found that `clew evaluate` accepts an optional `gap_judge`
callback for generated text. Its scores are reported separately from the
deterministic grade. The matrix runner and QML test CLI expose deterministic
grading. This audit changes no evaluation behavior. See
[`test_c9.py`](../../tests/test_c9.py) for route and end-state checks and
[`test_c7.py`](../../tests/test_c7.py) for the gap callback.

### Can the grade explain each turn?

A wrong row selection corrected before completion can leave both the expected
step IDs and the final selection intact. A per-action check would need to
identify the wrong row even when its widget is allowed. Inspecting
[`grade_run`](../../src/clew/run_scoring.py) showed that it checks the widget
prefix for unrelated actions and returns event indices. The record has no
turn IDs. The QML adapter sends one request and records observed actions
until the turn finishes. Its path comes from tracker progress. The evaluator
does not compare each event with the corresponding bound reference step.
This example is an inference from the code, untested in a live session.

## Per-turn evaluation

The wrong-row example should show where the attempt struggled. Repeating
a selection, undoing it and selecting it again must never increase credit.
Keep the traversal prompt and tool results independent of the evaluator.
Check a separate post-run review against the request, observed choices and
available alternatives. ACP exposes prompt boundaries and tool updates.
Host automation can also run outside a prompt, so keep it identifiable.

An untested draft advanced a single step cursor on observed effects and
gave ten points per newly completed step. It could stall when an earlier
step was already satisfied or unobservable. It also inferred duplicate
failures from counts, which cannot identify which tool caused an event.
We set the draft aside before running it. The [implementation plan](turn-scoring-plan.md)
uses explicit evidence links and bounded credit across the whole attempt.

### Recorded assessments and ACP review

The synthetic wrong-row case reaches the same end state and keeps its legacy
route score of 1.0. The new report gives the direct run 10 points and gives
the run with two wrong rows 4 points. Repeating the correct selection 1, 10
or 100 times reduces its score. A replayed event ID is counted once, and
linked tool and event failures share a penalty. These cases use recorded
facts and targets with no model. [Scoring regression tests](../../tests/test_turn_scoring.py)

A one-case Claude matrix used intent-only guidance for “Could I see this one
in motion.” One planning prompt resolved the request to the existing play
step, then the host clicked the play button. The route scored 1.0 with no
declared end requirement. A separate Claude review gave fulfillment and
efficiency 1.0 and cited the UI event. The JSON, HTML and PNG each describe
the same attempt. This smoke test covers one planning prompt, one host
action and one review. It leaves autonomous traversal and comparative
model quality unmeasured.

Offline replay initially gave the play-button click −1 point because the
host reported no observable state change. The button was the authored cue.
The corrected scorer gives that first successful click 0 points and still
charges −1 for repeating it in the unchanged state.

The recorder captures ACP prompts, public text, tool status, observed
target and state changes, and the host's visible row choices. Older
recordings have unknown turn coverage. Provider-internal decision
boundaries and exact ACP-to-MCP identifiers are often unavailable. QML uses
temporary working directories and restricts tool permission requests.
The saved isolation field describes those controls. A verified OS sandbox,
full choice availability and held-out calibration remain open.

### Claude follow-up runs

The intent-only shot inspection matched both authored steps and both
end-state requirements. The referee gave fulfillment 0.95 and efficiency
0.90. The trace showed the selected row and visible detail panel, with
the actual frame-range value outside the captured evidence.

The intent-only project-card case matched the expected gap and created
an inline Card. The reviewer gave fulfillment 0.75 and efficiency 0.95.
The record exposed the available project rows and the card's type and
placement. It did not capture the card's displayed values.

The first card run recorded its MCP render without a traversal turn.
The Qt chat controller had already constructed its ACP client before
the evaluation callback was set. The adapter now attaches the recorder
to that existing client before sending the request. The QML regression
`tests/test_c9.py::test_matrix_records_traverser_prompt_and_its_mcp_event`
checks that the prompt and MCP render share a turn ID.

The card rerun with blue guidance captured two traversal prompts and
attributed both MCP renders. Between renders, the host selected ORBIT
and opened the shot list. The actual route was GAP, choose project,
inspect shot list, GAP. Its route score was 0.20, with one off-route
widget event. The independent review scored fulfillment 0.80 and
efficiency 0.55. These are single attempts with different guidance.
They show attribution and the effect of a different route on scoring. They
cannot establish whether guidance led to that route.

### Repeated Claude runs and visual comparisons

Repeat the shot-inspection, version-notes and inline-card cases twice each
with intent and blue guidance. Use Claude for the app runs and independent
reviews. Compare attempts per case and guidance and report each repeat
alongside counts and ranges. Pass rate includes interrupted attempts in
its denominator. Review statistics include completed numeric reviews.
The timing covers the evaluation attempt before the separate review.

The companion report compares expected and observed steps, shows each
repeat on a score plot, plots route score against review fulfillment, and
links both charts to the attempt's turn and action timeline. The initial
browser check used the three earlier runs. Selecting the failed card
attempt updated both the route alignment and the three-prompt,
four-action timeline. This checks the presentation independently of how
many new attempts Claude completes.

All 12 traversals completed. The shot-inspection and latest-notes cases
each passed 4/4 with route score 1.0 and all declared final requirements
satisfied. The inline card passed 1/4. The other three card attempts
inserted project browsing and opened the shot list before a second
render, scoring 0.20 each. Five of six matched intent and blue pairs had
the same route score. The other pair differed by 0.80 on the card, giving
a descriptive mean blue-minus-intent difference of −0.13 across the six
pairs. These repeats straddled the QML tracing merge at `bbd35e9`.

Windows held the final review's temporary directory open during cleanup.
The ACP reviewer now treats temporary-directory cleanup as best effort
so that cleanup alone does not discard the reviewed result. The retry
uses the frozen trace, with no traversal rerun.

### Why two identical card requests took different routes

The two intent-only repeats started with the same project picker and chat.
Both called `list_projects`. Claude's splitter returned “List project names”
in repeat 1 and “Collect project names” in repeat 2. Replaying each saved
splitter reply through `Planner.plan_request` with the recorded starting
state, matrix config and keyword index reproduced both routes without AI.
Swapping just that one phrase in each reply flipped both routes.
“List project names” matched the two steps of `browse_project`.
“Collect project names” stayed part of a single gap. The other wording
difference in the splitter replies did not affect this comparison.

The evaluator expected one gap. Repeat 1 added three step IDs and opened
one unrelated widget, so its [route score](../../src/clew/run_scoring.py)
was 0.20. Repeat 2 scored 1.00 for the exact route. Both rendered a card,
and both reported a fixed count of four. The saved trace confirmed four
project rows and the surfaces' types, with the rendered text unavailable
for direct verification.

### Tags on evaluation batches

Reports for a December 22 batch and two releases need to remain
distinguishable when plotted together. An untagged result previously had
only its existing case and condition labels. Store an optional batch tag
with every result as `label.tag`, including failed attempts. The graph
uses the tag as a dimension and retains all individual repeats.

Sort ISO dates chronologically. Sort release versions by major, minor,
patch and prerelease identifiers, so `beta.2` precedes `beta.10` and
both precede the matching stable version. Display dates, versions, and
text tags in that order when mixed. Natural numeric sorting applies to
text tags. Untagged attempts appear last.

The CLI/API tests check preview and result tags, including failed
attempts, and combine an existing report with retrospective tags without
rewriting it. A tagged weight-sweep report initially entered the
permutation renderer and failed on a missing attempt level. The renderer
now checks the attempt schema before treating a saved tag as a reason to
use the permutation plots. Browser inspection placed `2026-12-22`, `v0.1.0-beta.2`,
`v0.1.0-beta.10`, `v0.1.0`, and `v0.2.1` in that order on the horizontal
tag axis. Those version labels were test inputs, not evaluated releases.
[Tag and matrix tests](../../tests/test_matrix.py)

A second Claude batch used `2026-12-22 batch 2` on all 24 attempts and
saved an independent review for each one. Shot inspection and latest
notes passed 8/8 each. The inline card passed 6/8, with one route deviation in
each guidance mode. The first batch passed 9/12 overall and 1/4 for
cards. The combined dashboard retains the two batches and compares
repeats within each tag. These are repeated observations of three
requests with small condition counts, not a controlled release comparison.
