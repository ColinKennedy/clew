# Clew design

[Strict linting](strict-lint.md) explains where API-001 checks belong and
how draft substitutions distinguish missing and empty text.

[Private helpers in tests](test-helpers.md) covers pytest discovery, nested
functions, shared MCP helpers and how `set_slots` converts JSON to pairs.

[Python spacing](python-spacing.md) explains the CI check and how to fix missing blank lines.

[Generated records](runtime-data.md) covers SQLite identity checks across creation, pauses and approval.

[Should I use ACP, MCP or Python?](protocol-review.md#planning-capabilities-by-interface)
Compare what an editor can show, what an agent can do and what the app must provide.

[Durable conversations](durable-conversations.md) covers plan selection, storage,
reopening, [read-only QML history](durable-conversations.md#read-only-qml-history),
synchronization, [ACP](../forks.md#connect-an-acp-client), [session hooks](../forks.md#register-host-session-hooks),
[MCP branch publication](../forks.md#finish-a-chat-fork-over-mcp) and
[database compatibility and recovery](durable-conversations.md#recovery-and-maintenance).

[Shipped behavior](#what-ships-today) · [Experiments](#which-changes-improved-matching) ·
[AI calls](#ai-calls-and-automatic-completion) · [Rejected approaches](#what-we-set-aside-and-why) ·
[Open problems](#what-still-fails) · [Plans and UI](#other-design-decisions)

**Clew matches the whole request against scenario examples and checks
the result against the app’s data.** A plan
can find the right button and still play the wrong version, post the wrong
text or start a job the user only asked about.

The [installed planner](outcome-matching.md#recheck-against-the-squashed-release) completed **211 of 232
supported requests without AI**, up from 200. On the 56 short rewrites
it went from 18 to 38. Earlier runs with AI used a different version of
the planner. We used a test app to check the results. Its data, chat
commands and animation timings belong to that app.

## What ships today

- [How Clew runs a step](../README.md#how-clew-runs-a-step) explains
  how the app’s Python driver works with a chat agent.

- [MCP plan subscriptions](../responses.md#subscribe-to-plan-changes-over-mcp)
  let clients watch the progress summary or the full plan separately.
  [SDK client tests](../../tests/test_mcp_plan_resources.py) check delivery,
  cancellation and reconnection.

- [Plan progress and notifications](../responses.md#check-progress-or-receive-updates)
  let a host follow a wait without repeatedly sending the whole plan.
  [Wait tests](../../tests/test_tool_issues.py) cover identical observations,
  pauses and result arrival. See [pause and resume](plan-review-and-retry.md)
  for how the host handles unrelated work.

- [MCP tool descriptions](../../src/clew/mcp_server.py) come from the tool
  docstring or its decorator. Each input field carries its own description
  so a client can show help alongside that argument. The SDK supplies the
  request context. [Static and client checks](../../tests/test_mcp_descriptions.py)
  cover optional tools and nested inputs as well.

- [Progress from ordinary host actions](observed-progress.md) covers independent steps
  completed out of order, verification evidence and long-plan refresh costs.

- [Agent attempts in pytest](pytest-agentic.md) covers discovery, selection and
  [traversal grading](pytest-agentic.md#traversal-grading-and-the-gap-judge).
  The [per-turn scoring plan](turn-scoring-plan.md) covers offline grading,
  tagged evaluation batches and [formatted independent reviews](turn-scoring-plan.md#review-text-in-the-dashboard).

- [Names in ranked search](ranked-names.md) keep a requested record from
  being replaced by the example. Ambiguous choices pause for review.
  [Ordinary names like “please”](ranked-names.md#comparing-recovery-after-ranking)
  get a host check on simple ranked selections.
  [Backticks](ranked-names.md#backtick-delimiters) can surround identifiers
  and inline snippets.
- [Compare two scenario directories](../getting_started.md#check-a-scenario-edit)
  to see which search text, example values and actions changed.
- [Refine scenario files](scenario-refinement.md) with incremental lint,
  fixed evaluation cases, and exact snapshots for review and apply.
  The [authoring prompts](scenario-refinement-prompt.md) distinguish
  actions that can duplicate work from read-only checks and waits.
  [Worked agentic dashboard commands](../evaluation.md#worked-agentic-dashboard-examples)
  compare several cases or several versions of one case. The badges and
  matching metric cells use the same colors for gains and regressions.
- [Offline use](offline-use.md): nothing needs a model or a network, and
  Clew downloads a model only when told to. The English model made no
  difference where scenarios have example phrases.
- [Optional host integration](optional-host.md) explains local and CI setup.
- [Conversational requests](conversational-handoff.md) finished locally
  in 64 of 88 clear cases, up from 36. All 72 uncertain messages went
  back to the host intact. Explicit cancellations stop without a retry.
  All 24 long requests with a clear goal still needed help. The
  [additional checks](conversational-handoff.md#does-the-position-of-a-restriction-matter)
  move a restriction before, between and after two valid actions.
- [Short plans can start automatically](short-plan-auto-run.md) when a strong
  scenario phrase covers the request. The default limit is one step.
  The host uses a four-step limit and omits the card for immediate completion.
  Hosts can also opt into running through after approval.
  [Follow-up requests after quiet completion](named-latest-version-chat.md) start fresh.

- **Different wording.** Write a few [plain `# example:` phrases](../planning.md#write-alternative-phrases)
  beside the same Gherkin step. Clew can reuse wording when the action,
  target and effect agree. In an [early prototype](fast-path-plan.md#which-words-helped),
  the first example per action covered 17/75 requests. Using all examples
  covered 37/75. Authors need no regular expressions.
- **“Pick a shot, any shot.”** The [original miss](vague-slot-requests.md)
  happened before the GapFiller ever ran. Clew now keeps the steps,
  leaves the choice open during review and asks the host only for the
  missing record. It verifies the project, shot and version together.
  [All 22 chat runs](delegated-requests.md#the-reported-sentence-in-chat)
  finished without a model. A misspelled ID never grants permission to choose.
- **Data that arrives later.** A host can [defer a lookup](../recovery.md#let-the-host-choose-a-record-during-the-plan)
  until the step needs it. If data is still missing, the host can say
  [which facts must become true](../recovery.md#defer-a-gap-until-its-data-exists).
  Clew checks again on advance or resume. No background lookup is required.
- **Numbered lists.** A literal example for one ID could override a
  reusable selection step. Fixing that took [shot selection](matching-trials.md#numbered-shots-in-the-installed-planner)
  from 58/62 to 62/62 lists across four projects.
- **“Open sh0150's notes and then 0130 and 0010.”** With “show the latest
  version” earlier in the request, [each number repeats three steps](matching-trials.md#repeating-a-request-for-notes).
  Select the shot, open its own latest version and read that version's
  notes. Clew connects existing steps through their requirements and
  results. Without a version choice it leaves that question to the host.
- **An owner in the first sentence.** “Open sh0060's latest version” went
  from [0/62 to 62/62](matching-trials.md#when-the-first-request-names-an-owner)
  without AI. These are 62 IDs with one wording. All 124 invalid cases
  stopped. “Open Bob's latest shot version” also works when the app can
  verify the relationship. If Bob could be the author or the assignee,
  Clew returns the original request with `covered: false` and
  `needs_agent: true` on the gap. Nothing runs on the current shot by mistake.

## Which changes improved matching

Each fraction counts successes out of the supported requests in that row.
The sets overlap. Compare before and after within a row.

| Problem | What helped | Measured result |
|---|---|---|
| A model rewrote “print” as “read” and dropped parts of requests. | [Separate splitting from matching](intent-splitter-experiments.md). Keep the user's verbs, IDs and quoted text. | Local rules split 94.9% of 79 clean cases exactly. [Running the steps](intent-splitter-results.md) exposed errors that a good split could hide. |
| A single example missed everyday wording. | [Combine alternatives and outcomes](fast-path-plan.md), then share wording only across compatible actions. | The local prototype went from 38/75 to 42/75, then 54/75. The first comparison cut median automatic time from 133 to 40 ms. |
| A panel opened without answering the question. A note could contain its destination as text. | [Check the requested field, destination and exact text](fast-path-accuracy.md). Distinguish a frame count from a range or a rate. | The prototype reached 74/75. On separate wording, correct action sequences rose from 3/84 to 14/84. |
| Unfamiliar wording still failed. | [Test six ideas separately](unfamiliar-wording.md). Shared words and questions helped most. Looking up IDs within the parent prevented a wrong-shot selection. | Completions rose from 14/84 to 49/84 in the app. The [installed implementation](production-phrases.md) reproduced 195/232 overall and stopped all 201 unsupported requests. |
| “Its” lost the earlier selection, or the app was asked to choose a record. | [Keep the verified record across clauses](delegated-requests.md) and try a second search only with evidence for the whole command. | With the same 182 examples, local completions rose from 195/232 to 200/232 and from 12/45 to 45/45 on targeted cases. None of the original 37 misses asked the app to choose. |
| “In progress” tied with sending a task for review. | [Check the full result and its owner](outcome-matching.md) before ranking. Keep the user's extra words when choosing an ordered row. | Local completion rose from 200/232 to 211/232. The four synthetic apps rose from 24/96 to 80/96, including 11/48 to 38/48 on the two held back. |

## AI calls and automatic completion

[`classic` remains the default](../settings.md#choose-matching-over-mcp).
It tries local phrases first and can use a splitter and a judge separately.
`batched` splits locally and asks once about uncertain choices. `ai` includes
confident choices too. The host can set a session default or override one
MCP call. A later request to fill a gap is separate.

These earlier runs used the same 232 supported and 201 unsupported requests.
The test held unsupported proposals back from execution. A suggestion
counts even if a person would have rejected it.

| Method | Correct automatically | Correct after review | Wrong result | Unsupported suggestions | AI calls |
|---|---:|---:|---:|---:|---:|
| [Classic with AI available](batched-matching.md) | 209 | 0 | 7 | 103 | 211 |
| [Batched](batched-matching.md) | 200 | 7 | 1 | 56 | 66 |
| [Local splitting with classic for ties](selective-classic.md), experiment | 209 | 0 | 0 | 14 | 13 |
| [Also check each action, sequence and wording](matching-trials.md), experiment | 213 | 3 | 0 | 0 | 13 |

**Why calls fell.** Batched skipped all 188 AI calls for splitting.
Most of the [time saved](batched-matching.md#elapsed-time) came from
declining unsupported requests sooner. The same 204 successes took
30.0 ms and 30.3 ms at the median. On a [separate test with three ties](batched-matching.md#what-if-many-choices-tie),
one call took 344 ms versus 937 ms for three calls.

**What the experiments added.** The first experiment preserved explicit
refusals and returned the whole request to classic when local splitting
left a tie. The next checked that every proposed action served the
request. On 56 separate short requests, automatic completions rose from
27 to 37 and wrong results fell from 11 to zero. All seven extra
completions on the original 232 depended on additional English rules.
Their benefit on new wording remains unproven.

**How much works without a model?** A [local replay](matching-trials.md#how-much-works-without-a-model)
kept all 200 previous successes and finished 211/232 automatically.
On the separate short requests it went from 18/56 to 37/56, even with
the extra English alternatives disabled. The [installed version](outcome-matching.md)
checks complete operations, verifies the records and reaches 38/56.

## What we set aside and why

- [Extra operation labels](scenario-edits.md) still allowed unsupported actions.
  We kept the idea of comparing scenario edits independently of those labels.

- **An AI split on almost every request.** [Full Codex](intent-splitter-results.md#qml-evaluation)
  completed 73/75 with an estimated median of 13.29 seconds. An early
  shortcut lost four successes and saved only 0.33 seconds. Confidence
  in one part of a sentence did not predict a correct complete plan.
- **Learn synonyms from confirmations.** In a [simulation](intent-splitter-results.md#matching-individual-intents),
  reusing confirmed verbs increased wrong matches from two to four.
  The user group is also too small to rely on collecting enough examples.
  We kept author-written alternatives.
- **Always search forwards and backwards.** [Working back from the desired result](fast-path-plan.md#which-route-helped)
  helped when prerequisites were missing. Always doing both searches
  gained nothing over trying the second only when needed. Sol agreed
  with all five local choices and added seconds.
- **Let keyword rank alone authorize an action.** It [suggested actions for 112/201 unsupported requests](delegated-requests.md#five-experiments).
  Checking the whole command and record cut that to zero in the local test.
- **Generate more phrases by default.** Combining examples and adding
  reviewed suggestions [added no further completions on the 84](unfamiliar-wording.md#which-ideas-helped).
  Six gains on separate rewrites were one command with different IDs.
  The demo's regular-expression rules stayed in the benchmark.
- **Retry every refusal.** An [early experiment](selective-classic.md#what-changed)
  reopened “Play this version, actually stop.” Preserve the cancellation.
  Only try an alternative when classic would have called its splitter.
- **Trust the first option or loosen the search.** Taking the first option
  [matched the judge on all 66 requests](batched-matching.md#did-the-model-pick-a-better-match),
  including 56 bad suggestions. Wider search offered many more wrong
  options. A stricter prompt also lost good matches. Keep review for guesses.
- **Treat success in one app as general language support.** On [Amazon MASSIVE English text](wording-transfer.md),
  the prototype chose 16/1,050 actions correctly and one incorrectly.
  [Batched matching](batched-matching.md#unfamiliar-wording-outside-qml)
  raised the installed local score from 13 to 62, with one wrong choice
  and 13 unsupported suggestions. This measured action names only.

## What still fails

The current [local run](outcome-matching.md) left 21 original requests
and 16 short rewrites uncovered. Two more rewrites required review.
Requests for missing projects or a specific job failure reason need
host data. Some short or indirect requests still lack a unique match.

The test host now keeps a full shot ID during inspection. It still
cannot confirm that [“shot 30” means `sh0030`](outcome-matching.md#what-still-fails).
The host needs to verify the short form within the intended project.

[Korean requests](korean-requests.md) match `# example(ko):` lines, and
[similar wording](korean-requests.md#the-shipped-matcher) once a host lists what
it cannot do. On 677 held-back requests that got 208 of 309 supported ones
right, 111 after asking, and ran nothing wrong. A host can [add a 197 MB
model](korean-requests.md#the-optional-model). Together they got 248 right and
ran 2 wrong. Without the file, letters decide alone. No Korean speaker has
reviewed the requests.

The [final experiment's 16 misses](matching-trials.md#where-the-16-misses-remain)
need different fixes. Nine lack a project, a failure reason or a duration.
Four need a clearer target or note body. Three concern starting a job or
waiting for its result. More example phrases cannot supply missing data.

“Open any shot and **get** its latest version” exposed a separate
[wording failure in classic](delegated-choice-paraphrase-miss.md).
The second part stopped before ranking, so changing the chooser couldn't
help. [Batched matched it after review](batched-matching.md#the-reported-request).
A [later experiment](matching-trials.md#when-the-user-asks-the-app-to-choose)
handled both “a shot” and “any shot” on three starting screens without
a splitter or judge. It still required review.

## How to check a claimed improvement

- The [offline tests](../../tests/fixtures/text_requests/README.md)
  protect 262 local successes, 386 refusals and 1,108 changes to permission,
  scope or timing. Run `uv run pytest tests/test_request_regressions.py`.
  [Workflow tests](../../tests/test_host_requests.py) also check the
  exact record, answer, written text and side effects. A new win cannot
  compensate for losing an old one.
- [Test unfamiliar wording](unfamiliar-wording.md#how-much-carried-over)
  after freezing the examples. Count distinct sentences separately from
  repeated IDs and check actual effects on fresh screens.
- [Compare the same work](matching-trials.md#why-the-notes-request-takes-about-25-seconds).
  The old 32.59 ms median covered mostly single actions. The twelve-step
  notes request took 2.454 s before and 2.460 s after the owner fix.
  Four QML scrolls took 1.92 s. Planning took about 5 ms. On 207 shared
  successes the median fell slightly while total time rose. The gain was
  accuracy. Instant scrolling was only a diagnostic.

## Future work

[Could the editor show Clew’s checklist?](protocol-review.md#future-work-for-acp-v2)
Revisit this when ACP v2 is final.

## Other design decisions

[Why we rejected the YAML driver](protocol-review.md#why-we-rejected-the-yaml-driver)
compares the integration work, [selection times and chat token counts](../../benchmarks/drivers/yaml-driver.md)
for two apps.

[Returning to export settings](../progress.md#returning-to-export-settings)
restores the host view while job state and execution progress stay live.
The [acceptance test](../../tests/test_render_history.py) checks collapsed
controls, a completed job and a repeat request.

| Problem | Decision and limits |
|---|---|
| Authors may want to require specific warnings before repeating an action. | [Gherkin repeat policy](host-recovery-plan.md#strict-lint-for-repeat-prompts) allows a generic warning by default. `clew lint --strict` requires the warning, confirmation label and tooltip on protected actions. |
| A chatbot needs to distinguish a failed action from a pending result. | [Planning response version 2](../responses.md#choose-a-planning-response-version) is the default. The contract and [host recovery examples](host-recovery-plan.md) explain how the host checks the original attempt and when a repeat requires consent. |
| Reviewing a shot could disrupt a user’s layout or repeat an action. | [Layout and playback regression checklist](layout-regressions.md) covers placement, visibility, row scrolling and Next during animation. |
| A user may want only part of a walkthrough. | [Write one scenario per user goal](scenario-scope.md) and name reusable chunks in longer workflows. The effect of scenario length on matching remains unmeasured. |
| Some scenarios should reach only certain features, such as the picker or tests. | [Tag a scenario with `@only:` or `@hide:`](scenario-visibility.md). See the [implementation and regression checks](scenario-visibility-plan.md#implementation-results). |
| A user may prefer their own scenario, or their own screen for part of a walkthrough. | [Give the user's folder a fixed priority and save step layouts there](personal-scenarios-and-step-layouts.md). The user's layout wins over a shipped copy, and only the host can raise a shipped step above it. "Prefer layout" saves the panels a user changed during a plan, starting at the step where each one changed. The tracker applies them, so planning is unaffected. |
| Correcting one step could discard accepted work. | [Revise only rejected steps](plan-review-and-retry.md), keep bindings and completed work, and let the host clarify a failed revision. Rejections expire with the request. [Deny closes the proposal](plan-review-and-retry.md#denying-the-whole-proposal) or [stops an approved plan](plan-review-and-retry.md#denying-an-approved-plan). |
| Revising a plan hid the steps it replaced. | [Browse versions within the plan card](plan-review-and-retry.md#browsing-plan-versions). Each version shows its own steps, progress, and plan details. Only the current version accepts edits and runs steps. |
| A walkthrough could run past the user's turn. | [Advance one step at a time](interactive-plan-walkthrough.md) when requested. Wait for observable results of personal actions. Seeing the result alone cannot establish who did it. |
| An external wait needs its own walkthrough step. | [Author a wait row](authored-wait-steps.md) with observable results and allow normal jump and gap recovery. |
| A version may arrive while a user is editing outside the app. | [Observe external saves and route continuation to one approved plan](external-version-waits.md). Covers polling, manual refresh, revision ownership and two Chat cards sharing a live SSE result. |
| One external save can satisfy several plans on the same screen. | [Route readiness to all waiting plans and execution to the owner](external-wait-routing.md). Recheck the current revision before continuing. |
| Replaying a step to revisit a screen could repeat an edit. | [Save views through an optional host provider](plan-view-restore.md). Restore presentation without changing progress. Observe the live screen again before continuing. |
| The best matching route could use an unwanted panel. | [Rank preferred surfaces](ui-preferences.md) among qualifying routes. Pins and rejections still apply. |
| A locked shot list could turn an open request into a render proposal. | [Preserve the requested goal when filtering pinned routes](pinned-route-recovery.md) and identify the blocking control in the handoff. |
| Guided panel changes need the host’s animation timing. | [Use QML panel entrances by default and allow instant traversal](guided-qml-transitions.md). |
| Widget catalogs duplicated source definitions. | [Check targets in Python and QML](target-schemes.md) using stable aliases. Computed QML names cannot be checked statically. |
| Target names came from stylesheet colors. | [Name targets by role](target-role-names.md): `action` and `explanation`. Old sidecar keys are rejected with the new name. |
| Public API lists disagreed. | [Audit actual callers](api-surface.md), correct the public list and group view methods under `session.views`. Further plugin changes remain proposals. |
| A pull request could change a public function's signature unnoticed. | [Check signatures against the base branch](signature-checks.md). Breaking changes need a new minor version. |
| A merged change could stay unreleased. | [Release every merge into `master`](releases.md). Each pull request raises the version. |
