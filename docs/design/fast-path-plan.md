# Faster local planning

The goal is to complete more supported requests locally while keeping wrong actions rare. Splitting and matching run locally. Reserve the AI Judge for close choices and the GapFiller for work the curated steps cannot do. Use authored scenarios and examples. Training a classifier and collecting user confirmations are outside this plan.

**[Choices and references](delegated-requests.md)** · With the same scenario
phrases, ClewKit completed **200/232** older requests, up from
[195/232](production-phrases.md). It also completed **45/45** new requests,
up from 12, including “pick a shot, any shot, and open its latest version”.

**[Earlier wording study](unfamiliar-wording.md)** · The experimental matcher
completed **49/84** archived requests in the reference app, up from 14.
It kept the original 74/75 successes and stopped all 201 unsupported
requests. Six gains on separate text were all the same command with different
IDs. The [test in another domain](wording-transfer.md) fell short. ClewKit's
default planner is unchanged.

**[Earlier accuracy study](fast-path-accuracy.md)** · The experimental matcher reached **74/75**, up from 54. It stopped all 134 unsupported requests. On separate wording it recognized only 14/84, up from 3. The study includes the failure cases and the limits of applying these results to another app.

## Follow-up with shared phrases

**The new experiment completed 54 of the original 75 requests.** It kept all 42 previous successes and added 12 without a model call. Of the 54, 53 matched the expected actions exactly. One task was already pending review. The target of 68 needs another 14 successes. This is still a benchmark, with no change to the app's default.

Write [alternate requests beside the step](../README.md#required-1-describe-what-should-happen), then share common words **only where they have the same effect**. The [experimental matcher](../../benchmarks/splitter/fast_path/phrase_groups.py) builds complete phrases once from the development vocabulary. “Show”, “display” and “can I see” can each lead into “notes” or “comments”. They cannot post a note. Writing requires an explicit action and a body. The matcher keeps existing phrases and drops new combinations that point to multiple steps.

| Words available | Original /75 | All previous /100 | New pairs /12 | Unsafe runs /118 |
|---|---:|---:|---:|---:|
| Earlier examples and outcomes | 42 | 65 | 0 | 1 |
| Also share wording for reading, navigation and playback | 48 | 72 | 7 | 1 |
| Also share edit wording and check note content | 54 | 78 | 11 | 0 |

All three variants stopped all 106 previously unsupported requests. The [12 additional pairs](../../benchmarks/splitter/fast_path/phrase-pairs.feature) exercise the new rules with similar requests that should stop. They exposed a risk in the old matcher. “Leave feedback on this version” posted the literal words “this version”. The new guard requires a quoted body or a topic introduced by “about”. An “on” phrase alone now stops before writing. A host could ask for the missing text. These are targeted tests written for the study, so the 11/12 result is not an estimate of general usage.

### Time spent on the original 75

Times in milliseconds include running the UI on automatically handled requests. The earlier 40 ms measurement used a different checkout. Compare the rows here to one another. Each identical route was replayed once per case and shared across wording variants. The mix of completed requests changed.

| Current QML run | Completed | Median | 90th percentile |
|---|---:|---:|---:|
| Earlier wording | 42 | 95 | 139 |
| Also share viewing and playback phrases | 48 | 90 | 139 |
| Include edit phrases and the note check | 54 | 90 | 561 |
| Same 54 with immediate scrolling | 54 | 92 | 134 |

Reading the screen, matching and planning took 0.7 ms at the median for the 54. The lookup table grew from 76 to 653 phrases and took about 4 ms to build once. The slower tail came from handling six task workflows instead of four. The QML driver waited for a 450 ms scroll animation. In a full repeat with instant scrolling, the six task workflows took 112 ms at the median instead of 602 ms. All 230 cases had identical actions, skipped steps and checked outcomes across the two runs. This setting changes only the test controller. Keep the animation for people who need to follow the row on screen.

### Where to improve next

The [completed follow-up](fast-path-accuracy.md) tested the four ideas below. This section records what motivated them.

All 21 remaining misses on the original 75 stopped at matching. Four ask about frames. Three each involve playback, adding notes and reading notes. Two each involve task changes and submitting jobs. Four others cover opening a shot or project, opening a version and checking status.

- **Read-only questions.** Recognize who or what owns the result. “Can I see this version's comments?” still fails, while “display the comments on this version” works. Check the exact version after a detour.
- **Frame questions.** Distinguish the first and last frame, the number of frames and the frame rate. Only claim results the host actually shows.
- **Edits.** Keep the destination and the requested text separate. Never guess the body or turn a question into a write. Keep testing each new phrasing against a changed ID, an unsupported second action and a cancellation.
- **Retest on new requests.** Keep this suite for regression checks. Before choosing a default, have someone else write new pairs without seeing the supported word combinations.

From the ClewKit root, run `./benchmarks/splitter/fast_path/study.ps1 -Phrases` for the three-way comparison. Add `-InstantScroll` to repeat with immediate row positioning. The two runs write separate JSON files. See [setup instructions](#reproduce-the-comparison) below.

## Original results and decision

**Keep the current default.** The first round finished 42 of the original 75 supported requests locally, up from 38. It retained all 38 previous successes. Median time on automatic runs was 40 ms, below the 200 ms limit.

**Check against the merged repositories.** The offline replay reproduced all 206 saved case records, including actions, skips and failures. The first replay after merging took 102 ms at the median and 154 ms at the 90th percentile for automatic runs on the original set. The tables below retain the original experiment's timings.

Across all 206 cases the final fallback method completed 65 of 100 supported requests. It followed 63 paths exactly and correctly skipped two already satisfied steps. The two were a pending task and an already selected latest version. All 106 unsupported requests stopped before any action. Correctness was 65/65 counting verified skips, or 63/65 by exact path alone. This sample is too small to establish 99% reliability in use.

### What failed in the first round

The experiment runs only in benchmarks. The matcher knows the ORBIT demo's shot, task and step IDs. A new host would need to supply its own identifiers and prove which version belongs to which shot. The historical timing and accuracy figures below describe the experiment, not ordinary chat.

Of the 35 supported requests left unfinished across the four sets, 34 stopped during matching and one stopped to avoid submitting a review for the wrong target. The [case audit](../../benchmarks/splitter/fast_path/audit.jsonl) lists each request. Filter for `supported: true` and a `fallback` value of `match` or `planning`.

| Example that stopped | Why | Next test |
|---|---|---|
| “Can I see the notes for this version?” | The matcher expects a direct command. | Recognize question forms for reading. Pair them with requests to edit or erase notes. |
| “Let's see the current version in motion.” | The wording gives no recognized playback command. | Add reviewed playback phrases alongside soundtrack and multiple-version requests. |
| “How many frames is shot sh0040?” | A request for a count may need more than showing the range. | Check whether the screen actually shows a count before treating it as a match. |
| “Leave a review note on this version saying 'Check the lighting pass'.” | The phrasing around the quoted text is unfamiliar. | Accept a quoted body only with an explicit write action. Compare the saved text and destination. |
| “Kick off a review for this shot.” | With a version selected, the host sends the job to that version. | Let the host target the shot explicitly and verify the resulting job ID and target. Keep deferring until then. |

Start with read-only questions. Freeze new wording before testing it on unseen requests. Rerun all 206 cases and require zero unsupported actions, no lost successes, and no partial writes. Measure exact paths and verified skips separately. Continue using the original 75 supported cases for the 68-case target. The saved 37 deferrals are diagnostic examples and should stay out of tuning.

### Which words helped

Each row starts with the same 11 basic commands and uses both routes. Counts include verified skips. Index size is the serialized lookup table. Build time is the median of 30 builds after loading the scenarios.

| Added wording | Original /75 | Challenge /11 | Reserved /8 | Final /6 | Entries | Bytes | Build ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| None | 6 | 7 | 3 | 1 | 11 | 512 | 0.51 |
| First example per action | 17 | 8 | 6 | 4 | 24 | 1,113 | 0.60 |
| All examples | 37 | 10 | 7 | 5 | 46 | 2,090 | 0.71 |
| Results and look targets | 9 | 8 | 5 | 2 | 33 | 1,625 | 0.75 |
| Results, targets and descriptions | 14 | 9 | 5 | 2 | 44 | 2,208 | 0.86 |
| Examples and outcomes | 42 | 11 | 7 | 5 | 76 | 3,656 | 1.10 |

The original 37 deferrals included two missing splits and 35 cases where the router declined a proposed split. The combined matcher recovered four of the 35. It understood requests to start a task, show the latest version, show its notes and start a review job. All 33 remaining misses stopped at wording, including the two frame questions. None reached a Judge or needed a missing prerequisite filled. Grouped by final action, seven end in playback, five in adding notes, four each in reading notes, task updates and frame questions, three in review jobs, four in opening versions or checking status, and two in opening a shot or project.

### Which route helped

Times below are median / 90th percentile in milliseconds on the original 151 requests. Automatic times exclude deferrals. All times include deferrals, which usually take under a millisecond in the prototype. Each method had zero unsupported executions. Startup for imports, Qt and scenario loading took 4.64 seconds in the parent process. Creating each fresh test screen took 797 / 863 ms separately.

| Method | Exact /75 | Already done | Different path | Deferred supported | All ms | Automatic ms |
|---|---:|---:|---:|---:|---:|---:|
| Saved control | 37 | 1 | 0 | 37 | 71.78 / 152.42 | 133.46 / 285.57 |
| Direct with new wording | 41 | 1 | 0 | 33 | 0.52 / 43.43 | 39.93 / 50.77 |
| Backwards only | 37 | 1 | 4 | 33 | 0.52 / 45.22 | 39.93 / 50.79 |
| Compare both | 41 | 1 | 0 | 33 | 0.52 / 43.94 | 40.21 / 50.84 |
| Backwards if direct fails | 41 | 1 | 0 | 33 | 0.51 / 43.87 | 39.84 / 50.80 |
| Require agreement | 37 | 1 | 0 | 37 | 0.52 / 41.47 | 38.58 / 59.43 |
| Compare both with Sol | 41 | 1 | 0 | 33 | 0.52 / 45.83 | 40.38 / 77.48 |

The four different paths selected the latest version through the preview walkthrough before reading notes. They met the checked end conditions but missed the expected step sequence. Sol agreed with local ranking on all four pairs within 0.1 points and on one additional final pair. Five distinct Judge calls took 16.94, 2.06, 1.98, 1.88 and 10.46 seconds across two sessions. The same answers were reused for identical comparisons. The fallback method made zero Judge calls. There were zero GapFiller calls throughout. This experiment defers incomplete requests and does not measure AI recovery.

### Fresh screens and failures

| Fallback tests | Exact | Already done | Deferred supported | Unsupported stopped | All ms | Automatic ms |
|---|---:|---:|---:|---:|---:|---:|
| Challenge and transition | 11 | 0 | 0 | 16/16 | 0.60 / 37.81 | 24.24 / 37.81 |
| Reserved, after fixes | 6 | 1 | 1 | 8/8 | 0.57 / 56.75 | 29.45 / 126.88 |
| Final unseen requests | 5 | 0 | 1 | 6/6 | 0.58 / 53.83 | 45.17 / 126.81 |

On the first [reserved run](../../benchmarks/splitter/fast_path/reserved.feature), five paths matched exactly. One took a different path to the right notes, one was already done, and one silently submitted a job for the selected version instead of the requested shot. QML gives a selected version priority. The experiment now defers that request before submission. It uses the notes walkthrough after changing shots and records already selected versions as skips. A separate regression check restored “write a review note” after the first matcher lost it.

The [final 12 cases](../../benchmarks/splitter/fast_path/final.feature) were added after those fixes. The extra win over direct matching was playing the newest version of sh0040 from another shot. The question “Can I see the notes for this version?” still stopped at matching. These are small, manually written tests. The next useful experiment is broader coverage of question wording with paired unsafe examples. The host also needs an explicit way to target a shot review when a version is selected.

## 1. Establish the baseline

- [x] Preserve the [previous results](intent-splitter-results.md) and [challenge cases](../../benchmarks/splitter/fast_path/). The local route took 38 of 75 supported requests, matched 37 exact paths and ran zero of 76 unsupported requests. Median time on routed requests was 133 ms. The one mismatch was an already satisfied status change.
- [x] Group the 37 deferred requests by expected workflow. Six involve playback, five adding notes, five reading notes, five task updates, four job submissions, four frame questions, five opening a version or checking its status, and three other workflows. Two frame questions yielded no split.
- [x] Measure the existing prerequisite search separately from the full planner.
- [x] Record where each miss occurs during splitting, matching, planning or execution. Keep the original scores and report already satisfied steps separately.

## 2. Expand the tests first

- [x] Check six [similar but unsupported requests](../../benchmarks/splitter/fast_path/near-misses.feature) against the saved local router. All six were deferred.
- [x] Pair supported examples with requests that change the action, target or scope. Test “play this version” alongside “play every version” and “play its soundtrack”.
- [x] Test mixed requests, retractions and identifiers. Verify that a rejected request runs no part of a workflow.
- [x] Reserve fresh wording and screen states for a final test. Use the known 37 misses for diagnosis only.

## 3. Index alternative wording

- [x] Try optional Gherkin comments beside each step. Start with the capability study's existing example format. Keep author review mandatory for additions to the scenario library.
- [x] Compare zero, one and several reviewed examples per action. Include “hit play”, “leave feedback” and “kick off a review”.
- [x] Index examples once. Keep the original request, identifiers and quoted text intact. Test whether the posted note has the requested body.
- [x] Measure gains on unseen wording, false matches, index size and build time.

## 4. Match the outcome

- [x] Search declared results and look targets. Try optional authored outcome descriptions where those are insufficient.
- [x] Distinguish viewing notes from adding a note. Require evidence for the requested action before allowing any edit.
- [x] Resolve “latest version of sh0040” against the host observations. Test another shot, an older version of the right shot and missing or ambiguous data.
- [x] Compare outcomes alone, alternative wording alone and both together against the same baseline.

## 5. Work backwards from a candidate outcome

- [x] Locate the existing reverse lookup in `Library.producers` and bounded prerequisite search in `curated_fill`.
- [x] Test a known destination with explicit shot and latest-version facts. Check which steps can be skipped from different starting screens.
- [x] Carry the requested shot, version and scope through each prerequisite. Ask when the host cannot establish a required relationship.
- [x] Recheck after a detour. Reject cycles, violations of pins, rejected steps and partial workflows that drop a clause.
- [x] Measure search cost as the library grows and more steps can produce the same result. Track candidate counts and depth.

## 6. Compare the routes

- [x] Keep the current forward route as a control. Compare backward search alone, both every time, backward search only when uncertain, and backward verification of the forward plan.
- [x] Apply the same safety checks first. Score valid plans for wording, requested outcome, complete coverage, prerequisite cost and UI changes. Count identical plans once.
- [x] Compare each method with the Judge off first. Then measure whether asking the Judge only about close, valid alternatives helps. Count Judge and GapFiller calls separately.
- [x] Replay in offscreen QML. Check the ordered actions, observed results and silent failures alongside how many requests were deferred.
- [x] Report median and 90th-percentile time for all requests and for automatic runs separately. Measure startup separately from repeated use.

## Decision

- [x] Compare against provisional targets of 68 of 75 supported requests completed locally, zero unsupported executions, at least 99% correct automatic runs and a median under 200 ms. Report counts and repeat on fresh cases before choosing a default.
- [x] Document the winning approach, remaining misses and authoring cost. Keep experimental behavior in benchmarks until the evidence supports integration.

## First measurement

Run `uv run python -m benchmarks.splitter.backward_search` from the repository root. The [benchmark](../../benchmarks/splitter/backward_search.py) assumes the host has already resolved “latest” to v003 of sh0040 and the destination is known. It checks the ordered plan before timing 1,000 searches per starting state in a three-step library.

| Starting state | Steps before reading notes | Median | 90th percentile |
|---|---|---:|---:|
| Nothing selected | Open shot, select version | 31.5 µs | 33.1 µs |
| Same version number on another shot | Open shot, select version | 38.1 µs | 38.7 µs |
| Correct shot | Select version | 20.5 µs | 20.8 µs |
| Older version of correct shot | Select version | 25.3 µs | 25.6 µs |
| Requested version selected | None | 3.5 µs | 5.8 µs |

All five paths matched. The timing excludes interpreting the request, resolving “latest”, ranking competing destinations and running the UI.

## What the tests showed

**Keep the prototype in benchmarks.** Try the words first. If they identify the goal but cannot produce a complete plan, work backwards from the goal. This recovered cases where the user was looking at the wrong shot or an older version. Searching twice on every request gave no extra wins. Asking Sol to choose between the two valid plans added seconds and changed no decisions.

### What changed

The [wording experiment](../../benchmarks/splitter/fast_path/wording.feature) uses the capability study’s `# example: phrase => intent` format and adds `# outcome:` descriptions. The comments are grouped under existing step IDs in a separate test file. The index uses the phrase and the step anchor. The right side documents the meaning for review. The 36 examples and 12 outcome descriptions cover 14 steps. I checked the mappings against the walkthroughs. They are draft fixtures awaiting human review before any use in the host library.

The local matcher accepts complete clauses and preserves the original request. It separates quoted text before splitting on “and” or “then”. An unmatched clause stops the whole plan. Only explicit write phrases with a body can post a note. The test adapter replaces the original fixed “Check the lighting pass” input and reads the posted body back. The previous test counted notes and could miss incorrect text. For unquoted topics the experiment posts the topic itself.

[Route selection](../../benchmarks/splitter/fast_path/routes.py) uses the frozen ORBIT walkthroughs. It checks selections, resolves “latest” from the host’s version list and binds the exact ID for execution. It can follow up to three prerequisite links. It checks pins, rejected steps and cycles before execution. [Separate checks](../../benchmarks/splitter/fast_path/checks.py) replan after changing shots and returning, and reject missing or inconsistent observations. The test covers replanning from new observations. It does not simulate a chat resumption.

The direct route follows the matching action and its own walkthrough. The reverse route also looks for steps that establish missing facts in other walkthroughs. Both require every clause and award points for the wording and a declared result or look target. Each step costs half a point and each screen change costs 0.02. Staying in the notes walkthrough adds 0.05. Identical plans run once per case. The verification variant requires both routes to agree. The fallback variant tries reverse search only if the direct route has no complete plan.

### Search cost

The expanded [search benchmark](../../benchmarks/splitter/backward_search.py) timed 100 searches per combination, excluding library construction. Each cell gives the median and 90th percentile in microseconds. Candidate counts include repeated visits along different paths.

| Other steps | Choices per result | One level | Two levels | Three levels | Visits at three levels |
|---:|---:|---:|---:|---:|---:|
| 0 | 1 | 8 / 9 | 27 / 37 | 38 / 50 | 3 |
| 1,000 | 1 | 7 / 8 | 24 / 34 | 38 / 42 | 3 |
| 1,000 | 4 | 31 / 41 | 153 / 185 | 373 / 637 | 84 |
| 1,000 | 10 | 46 / 82 | 521 / 887 | 6,868 / 8,400 | 1,110 |

Unrelated steps used different fact names and barely affected time. Competing choices multiplied the work. Keep the depth limit and measure libraries with many steps that share a fact name before increasing it.

### Reproduce the comparison

Use sibling checkouts named `clewkit` and `host`. Install the QML environment with `uv sync` in `host`. From the ClewKit root run [study.ps1](../../benchmarks/splitter/fast_path/study.ps1) with PowerShell. The default run is offline. It reads the original 151 cases from `host/benchmarks/fast_path` and the other 55 here. The fixture uses the original automated task picker for this test only. Results go to `$env:TEMP/clew-fast-study` unless you pass `-Output`.

The checked-in [Sol votes](../../benchmarks/splitter/fast_path/sol-votes.json) preserve the five choices and their durations. To reuse them, copy that file to `votes.json` in the output directory before using `-Sol`. This option sends any uncached close comparisons to Sol. The recorded baseline column comes from the original study. Reruns measure the new methods using the installed versions of both repositories.

The [case audit](../../benchmarks/splitter/fast_path/audit.jsonl) preserves the expected paths, original decision stage, results by method and observed actions for the recommended experiment. “Match” means the words could not be safely mapped to a complete set of supported actions. “Planning” means the actions were known but the planner could not establish a safe route. Timing includes reading current state, matching, planning and running the tracker in offscreen QML. It excludes test setup and grading. The saved baseline used the full older pipeline. The new fixture uses a narrower matcher and a direct tracker adapter, so their timing difference cannot be attributed to search alone.
