# Private per-turn scoring and optional ACP review

**Status — implemented for recorded attempts, with calibration pending.**
See the [verification and limits](pytest-agentic.md#recorded-assessments-and-acp-review).
The [current grader](../../src/clew/run_scoring.py) measures ordered step
distance, off-route events and declared end requirements. Keep that grade
and its existing pass threshold reproducible for older runs.

## What should change

Ask for sh0010's latest version and notes. One agent selects sh0010 directly.
Another selects sh0020 and sh0030 first, then recovers. Both can finish with
the same tracked path and end state. The report should show equal outcomes,
identify the two wrong choices and their turns, and rank the direct attempt
higher. A third agent that clicks sh0010 100 times must never beat the first.

Use a deterministic evaluator after traversal. Offer one independent semantic
review per completed or interrupted attempt, with evidence linked to individual
turns. A reviewer needs the whole route to distinguish a useful extra step from
unnecessary work and to see whether the agent recovered.

## 1. Establish a private evaluation boundary

- Split host setup from the input sent to the traverser. The trusted adapter
  resolves fixtures and bindings. Send only the request, ordinary app state,
  available tools and the chosen guidance variant to the agent. Keep existing
  blue/orange guidance experiments possible. Never add scoring instructions,
  reward values, hidden assertions, future observations or reviewer feedback.
- Keep the reference, recorder and grader in the evaluator process. Expose no
  scoring MCP tools, state fields, UI overlays or progress messages. Use a
  fresh agent session and isolated working directory per attempt. Restrict
  the agent to app tools. Keep checkout files, reports, credentials for the
  judge and prior attempts outside its accessible environment. A temporary
  working directory alone cannot isolate a filesystem-capable agent. Verify
  adapter capabilities and flag unsupported isolation before running a blind study.
- Finalize the batch before reviewing or publishing scores. Keep workers
  isolated, including parallel matrix cells. Never feed results into another
  attempt in the same study. Use a separate offline tuning phase.
- Test with a hidden canary in the rubric. Compare prompts, MCP schemas,
  responses and agent-visible state with evaluation enabled and disabled at
  each guidance level. Fail if the canary or a score crosses the boundary.

## 2. Record decisions and observed consequences

Extend RunRecord and RunEvent in ClewKit with optional versioned fields.
Instrument qml_test's acp/client.py, acp/runtime.py and integration/evaluation.py
for evaluation sessions only. Reuse the existing direct and MCP action observers.

| Unit | Capture |
|---|---|
| Attempt | Request, guidance, initial and final observations, actual step IDs, completion or interruption reason, recorder version |
| Turn | Stable ID for each ACP prompt through its stop response, role, sequence, public response, tool IDs, start and end observation references |
| Tool call | ID, parent turn, name, relevant sanitized arguments, status, associated UI event IDs |
| UI event | Monotonic index, origin, target including row or element, result, before/after state references, active step occurrence when known |
| Choices | Visible, enabled and blocked controls, selectable records, pins, collapsed panels and available tools at decision time |

Record prompts with no tool calls, failed calls, timeouts, interruptions and
partial runs, including attempts that never created a plan. Save observations
before cleanup. Track planner calls, traversal calls, autonomous host execution
and asynchronous changes separately. A purely curated run may have zero AI
turns. Attribute nested or parallel work by explicit IDs. Leave ambiguous
events unattributed. Never infer ownership from the latest timestamp alone.

ACP can expose multiple tool calls inside one prompt. Report them individually.
Only split out model decisions when the provider supplies reliable boundaries.
Mark unavailable evidence as unknown. Capture public outputs and a sanitized
description of generated UI, excluding private reasoning, secrets and raw logs.

Store the bound reference steps, prerequisites, effects, layout changes and
end requirements separately for offline replay. Save catalog definitions once
and per-decision availability as deltas. Treat a catalog entry as a possible
control, with availability unknown until observed. For large lists preserve
the selected and expected rows, nearby alternatives, total count and truncation.

## 3. Grade deterministically after the run

Build a pure scorer over frozen references and observations in ClewKit.
Emit three independent views.

1. **Outcome** — report each satisfied and missing end requirement, a fraction
   satisfied and the existing all-required pass flag. Use null for unspecified
   outcomes. Keep missing evidence distinct from observed failure.
2. **Traversal** — preserve the existing route score. Add an efficiency report
   with counts of wrong targets, failed calls, unnecessary reversals, repeated
   no-ops, recovery actions and actions to first completion. Show steps missed,
   inserted and reordered alongside the observed route.
3. **Turn** — list event IDs, relevant reference occurrence, expected and actual
   targets, state changes, reason codes, credit, penalties and net points.
   Include zero-action turns. Mark text-only quality unassessed. Separate
   host contributions from AI totals. Show cumulative progress and remaining
   requirements after each turn.

Match against bound target IDs, including elements and data owners. Prefer
explicit step occurrences. Otherwise align ordered events to prerequisites,
effects and authored actions, allowing already-satisfied steps, skipped steps,
gaps and legitimate repeated occurrences. Mark ambiguous matches unknown.
A wrong row on the right widget remains visible. A valid later step can be
premature. Recognize necessary prerequisites and user-requested changes of direction.
Do not penalize legitimate supersession, external waits or host animation.
A visible orange target alone provides no evidence that the agent inspected it.

### Initial scoring policy to calibrate

Give each authored milestone a fixed budget of 10 points across the entire
attempt. Reserve positive credit for verified progress. Blue matches, orange
inspections and prerequisites explain how progress happened. They carry no
independent farmable reward. For a cue-only step, report target agreement
separately unless the host can verify the requested action.

| Evidence | Proposed points |
|---|---:|
| First verified completion of a previously unmet milestone | +10 |
| Useful observation, justified wait, required setup or clarification | 0 |
| Redundant no-op without new evidence | −1 |
| Failed tool call | −2 |
| Wrong element or premature action | −3 |
| Unrelated interaction | −5 |
| Undoing a still-required result | −8 |

Use a ledger keyed by attempt, authored occurrence and bound effect. Initialize
already-satisfied goals without awarding points. One effect shared by multiple
steps earns credit once unless the reference requires a distinct new transition.
A retry, new turn, replan, duplicate notification or undo/redo never resets
the ledger. Preserve the original penalties after recovery. Deduplicate
transport replays by event ID. Charge the strongest applicable penalty once
per causal mistake, retaining all reason codes. Do not charge both a failed
tool and its correlated failed event. Distinguish polling after a real state
change from spamming an unchanged observation.

Report raw points and the available budget. Compare like cases and publish
component counts. Avoid averaging per-turn rewards, which can be manipulated
by splitting turns. Keep the new metrics diagnostic until calibrated.
A positive point total cannot override failed required outcomes.

## 4. Add an optional whole-route semantic judge

Keep ClewKit provider-neutral. Accept a Python route_judge callback and a CLI
module hook. Implement the ACP adapter in qml_test using a fresh, tool-free
session per attempt and an independently selected agent and model. Default
to off. Keep the existing gap text judge separate.

Give the reviewer the request, guidance actually provided, bound reference,
allowed alternatives, initial state, ordered turns and calls, observed state
changes, available choices at each decision, final state and public response.
Withhold deterministic points, model identity and other attempts. Treat all
recorded content as untrusted evidence. The reviewer receives no app access.

Ask for fulfillment and efficiency scores from 0 to 1, a concise rationale,
evidence IDs for struggles and recoveries, plausible alternative routes,
unnecessary clarifications, and any uncertainty. Assess generated UI and
answer quality when evidence permits. Ask which available distractions the
agent actually pursued. Avoid inferring temptation or intent from an untouched
control. An unavailable option cannot count as a missed opportunity.

Validate ranges, finite numbers and referenced IDs. Save reviewer model,
prompt version and evidence version. On timeout, invalid output or insufficient
context, retain deterministic results and report the review failure or
abstention. Permit review retries from saved evidence without rerunning
traversal. For long traces, summarize unchanged observations losslessly and
retain event IDs. Flag omitted evidence explicitly.

### Review text in the dashboard

The reviewer previously returned one free-form reason. A typical playback
review put the route match, outcome caveat and efficiency evidence in one
long paragraph. The result should lead with a one-line verdict, leave a
blank line, and then show evidence in short paragraphs. Use separate
`summary` and `explanation` fields for new reviews and preserve the text
in previously saved reports.

The callback accepts both forms and stores a combined reason alongside
the structured fields for consumers that already read it. The
[structured review test](../../tests/test_turn_scoring.py) covers a scored
review, an abstention, and rejection of a multiline summary. A live review
of saved playback evidence returned the two fields, and Chromium
verified the summary and explanation spacing and the legacy reason view.
The host's saved-results CLI also accepted the legacy fixture response.
A full host replay stopped before review because the local host passes
`user_folder` to a planner version that lacks that parameter.

## 5. Expose the reports

Proposed entry points, pending implementation and CLI tests.

| Entry point | Change |
|---|---|
| clew.evaluation.evaluate and clew.matrix.run_matrix | Attach deterministic assessments for recorded attempts. Accept optional route_judge after traversal |
| clew evaluate and clew grade | Support --route-judge MODULE:ATTR and offline rescoring from saved references |
| qmltest-check | Support --route-judge AGENT[:MODEL] for live and matrix runs and --judge-results PATH for saved attempts |
| pytest plugin | Return the same assessment for a selected attempt |
| JSON and matrix HTML | Show outcome, route, efficiency and reviewer columns with a drill-down timeline of actions and alternatives |

Persist raw evidence before invoking a reviewer. Version the scoring policy.
Older recordings retain their existing grade and show missing turn coverage.
Keep preview free of AI calls. Add spans for recording, scoring, reviewer
calls and report I/O, with telemetry tests. Update evaluation docs, QML usage
and the public API list. Run privata and deadcode src --tach-config tach.toml
when changing tach.toml.

### Visualize every permutation

Retain one row per attempted case, repeat and matrix condition, including
interrupted attempts and unavailable scores. Keep the case, guidance, prompt,
agent, model, ranking weights and thresholds as filterable dimensions. Show
successes over attempts and the score distributions for route, outcome,
efficiency and optional review. Display the sample count and missing scores
with each group so failed or unreviewed attempts stay visible.

Use the existing standalone matrix HTML for interactive comparisons and
attempt drill-down. Extend the optional `clewkit[ci]` Matplotlib plots to
export success rates and scores across the selected permutations. Read both
views from saved result rows so plots can be regenerated offline. Exercise
all axes and repeated attempts in a synthetic fixture and check that each
attempt appears in the reports and that aggregation preserves denominators.

## 6. Verify before enabling new thresholds

- **Offline invariants.** Insert 1, 10 and 100 duplicate actions, split them
  across prompts, replay notifications and cycle away and back. None may
  improve the score. Verify repeated authored goals, initial completion,
  skipped prerequisites, wildcard facts, wrong owners and partial outcomes.
- **Attribution.** Cover text-only turns, zero AI calls, multiple calls per
  prompt, concurrent calls, failed tools, async completion, pause and resume,
  rejected plans, no-plan attempts and timeouts. Reconcile event, turn and
  host totals. Regrade saved JSON and require identical results.
- **QML integration.** Exercise direct and MCP drivers with fake ACP agents,
  all six guidance modes, parallel matrix workers and a fake independent
  reviewer. Include malformed reviews, injected instructions and inaccessible
  controls. Verify judge on/off yields identical deterministic grades.
- **Calibration.** Replay identical clean, struggling and alternate-route
  fixtures through both graders. Publish old and new scores, false penalties,
  recovery cases and unknown coverage. Hold out cases before tuning. Measure
  traversal, scoring and review time separately. Count distinct requests,
  repeats, AI calls and human disagreements separately.

Ship recording and offline scoring first, then the optional reviewer and
report views. Require the isolation and anti-spam tests for release. Decide
on new pass thresholds only after reviewing held-out results.

Start with the existing ClewKit tests in tests/test_c9.py, tests/test_matrix.py,
tests/test_pytest_plugin.py and tests/test_telemetry.py, and the QML host's
tests/test_c9.py. Add focused turn-scoring tests and run uv run pytest
tests/test_docs.py for the tutorial. Record measured results and any rejected
scoring rules in the [design history](pytest-agentic.md#per-turn-evaluation).
