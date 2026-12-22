# Understanding a request that leaves a choice open

**“I want you to pick a shot, any shot, and open its latest version” now
works from an empty screen.** ClewKit makes a plan before choosing a
record. It asks the host only to “pick a shot”. The host returns IDs for
a real project and shot with a version. ClewKit checks the IDs and all
three steps, then the app selects the project, shot and newest version.
The [tutorial](../planning.md#let-the-app-choose-a-record) shows how to
offer the same choice in another app.

The largest gain was on requests that explicitly leave a choice open or
refer back to an earlier record. The broader gain was modest. None of the
original 37 misses asked the app to choose a record. That explains why
fixing the [reported request](vague-slot-requests.md) by itself could not
recover those 37.

## What changed

Each row compares the same inputs before and after the five experiments.
The first three rows count verified results in the app. The archived
wording is part of the original set. The remaining rows check plans only.

| Test | Before | After | What counts |
|---|---:|---:|---|
| Original supported requests | 195/232 | 200/232 | Expected actions and end state |
| Archived wording within that set | 49/84 | 54/84 | Expected actions and end state |
| New targeted requests | 12/45 | 45/45 | Exact actions and selected records |
| Hide one example before testing it | 13/182 | 35/182 | Same steps, IDs, answer and guards |
| Previously inspected rewrites | 7/56 | 17/56 | Correct requested steps on a fixed screen |
| English home display requests | 12/1,050 | 13/1,050 | Correct action for a different app |

The denominator counts the requests tested in that row. Read 200/232 as
200 completed out of 232 supported requests. In both runs two requests
already had their intended result on screen. The other 198 completions in
the new run performed every expected step.

**No earlier success was lost.** Both versions stopped all 201 original
and 40 new unsupported requests. Both also declined the 145 unsupported
rewrites and all 1,108 generated checks. Those checks add a negation,
an extra deletion, a condition or a delay to each of 277 supported requests.
They test local proposals. No driver receives those modified requests.

The new cases were written for these experiments. Hiding one phrase at
a time tests whether the remaining examples are enough to recover it.
Five other hidden phrases still found a different step for the same
target and are excluded from the score. The rewrite test ignores setup
steps and checks one screen. We inspected its misses during development.
None of these three tests estimates the share of future users who will
be understood.

The [independent English test](wording-transfer.md) uses the same 51
examples and 2,974 MASSIVE test utterances as the earlier study. Here we
tested ClewKit's planner in each checkout. The earlier 16/1,050 figure
was for a separate prototype. Both package versions stopped all 1,924
unsupported requests and chose no wrong actions. One extra correct answer
on 1,050 supported requests is too small to count as a useful gain.

## Five experiments

The [new requests](../../benchmarks/splitter/delegation/requests.tsv) and
the acceptance criteria were committed in `e1017c0` before changing the
matcher. The baseline uses ClewKit `c97b2b3` and host `b1eeb7c`.
The last changes to the code the apps run are ClewKit `ad8ebeb` and
host `54d861e`. All 182 scenario examples remained unchanged.

- [x] **Recognize a choice.** The first change recognized all ten
  requests to choose a shot. At this checkpoint none could run. Unknown
  named records stayed blocked.
- [x] **Ask the GapFiller for the choice.** The same ten requests went
  from zero to ten completions. Review, manual answers in either order,
  cancellation, missing data, waiting for records, pins and detours have
  [separate tests](../../tests/test_delegation.py). A reply is checked
  against live records before the reviewed steps can run.
- [x] **Follow “it” and “its”.** All ten reference requests completed,
  up from zero. Two older requests also succeeded. One starts with an
  older version selected and must keep it. The other opens the newest
  version before playing it and reading its notes.
- [x] **Reuse wording from examples.** Seven of ten became ten of ten.
  Removing one example at a time went from 13 to 19 exact matches here,
  then to 35 after the search and shorter wording checks.
- [x] **Try a second search on a miss.** All ten targeted search cases
  completed, up from zero. The keyword index must agree with an entire
  supported command. The host still checks the record. The same index
  used alone proposed a route for 112 of 201 unsupported requests. We
  never ran those proposals. The checked search proposed zero.

Five unchanged control requests also completed. The five additional
successes on the older tests came from the two references above, a
request that specifies “for this project”, and two ways of selecting
a task. The exact requests and times are below.

## Acceptance criteria

- [x] At least ten percentage points more completions on the new targeted
  requests. The increase was 73.3 points. The older set rose 2.2 points.
- [x] Keep every previous success, with no incorrect or unsupported actions.
- [x] Measure elapsed time on the same screens. Flag any median planning
  increase over both 10% and 2 ms, and report the 90th percentile.

## When would a model be asked to split a request?

We repeated all 518 requests with a test Itemizer. We used the saved
screen observations from the original 433 requests and rebuilt the named
starting screens for the other 85. The Itemizer recorded each call and
stopped before a model could reply. We tested the planner only. A host
can separately decide how to handle a gap.

| Calls to split the whole request | Before | After |
|---|---:|---:|
| Original supported requests | 28/232 | 24/232 |
| Targeted supported requests | 25/45 | 0/45 |
| Original unsupported requests | 164/201 | 164/201 |
| Targeted unsupported requests | 32/40 | 20/40 |

The reported sentence used to go to the Itemizer. Now ClewKit plans all
three steps and asks the GapFiller only to pick a shot. On the older
set, three of the five new successes used to ask for a split. The other
two used to return a gap. A fourth request that used to ask for a split
now returns a gap because the app would start a review on the wrong
record. That refusal still counts as a miss.

The 241 unsupported requests all stopped locally. The call counts above
show why that result cannot tell us what a host's model would do next.

## How much time does the extra search cost?

All times below are milliseconds on one development machine. The median
is the middle time. Nine in ten requests finished within the time in
the last two columns.

| Work measured | Median before | Median after | 90% before | 90% after |
|---|---:|---:|---:|---:|
| Plan the same 195 successes | 0.294 | 0.306 | 0.505 | 0.541 |
| Plan the 37 earlier misses | 0.153 | 0.194 | 0.329 | 1.058 |
| Plan the 32 that still miss | 0.136 | 0.183 | 0.337 | 0.536 |
| Check the 201 unsupported requests | 0.121 | 0.147 | 0.201 | 0.235 |

These four rows time planning on saved screens. Each pass warmed the
planner and timed eleven calls per request. We ran the new version, the earlier
version twice, then the new one again. Each request contributes the
average of its two middle times. No group crossed the median threshold.
The largest added wait was on earlier misses, where ClewKit now tries
more matches and sometimes completes the plan.

We also ran the app on fresh screens. Setup builds the planner once
from a loaded library and index. The host can reuse it across requests.
The other two rows compare the same 195 successes. The last row includes
reading the screen, planning, execution and reading the result.

| Work measured in ms | Median before | Median after | 90% before | 90% after |
|---|---:|---:|---:|---:|
| Build the planner, 433 trials | 13.17 | 19.32 | 18.90 | 26.35 |
| Read the screen and plan | 0.949 | 0.930 | 1.227 | 1.403 |
| Complete the request in the app | 27.54 | 28.01 | 72.06 | 68.51 |

This is a gain in coverage. The small time differences between individual
requests vary across runs. Across all 200 successes, the new median was
0.941 ms to read the screen and plan, and 29.00 ms through the app.

| Newly completed request | Read and plan in ms | Total in ms |
|---|---:|---:|
| Open up shot sh0020 for this project | 5.57 | 61.12 |
| Go to the animation task for this shot | 2.37 | 515.86 |
| Grab task ORBIT_sh0040_anim | 3.38 | 501.95 |
| play the selected version and any feedback on it | 1.49 | 36.88 |
| open the latest version and then roll it and then read the notes on it | 2.04 | 69.07 |

These are individual observations. Both task selections took about half
a second in the app. Almost all of that time came after planning.

## The reported sentence in chat

We sent “I want you to pick a shot, any shot, and open its latest
version” through the actual host chat. Each trial started on a
fresh screen with the app and planner already loaded. We timed from
the chat's send command until it reported the turn finished. The
[test](../../benchmarks/splitter/delegation/chat.py) alternated the
order of the two connections and checked all three actions.

| Connection | Completed | Median planning | Median full turn | 90% of full turns | Model calls |
|---|---:|---:|---:|---:|---:|
| Direct to the app | 11/11 | 1.60 ms | 137 ms | 143 ms | 0 |
| Through MCP | 11/11 | 0.80 ms | 771 ms | 849 ms | 0 |

Every [trial](../../benchmarks/splitter/delegation/chat.jsonl) made
one call to the host's GapFiller with “pick a shot”. The host uses the
first shot with a version in the selected project. With no selected
project it searches projects in the app's order. In these test records
the result was `ORBIT`, `ORBIT_sh0010`, then `ORBIT_sh0010_comp_v004`.
ClewKit checked that the shot belonged to that project and the version
was the newest for that shot. Each host chooses its own selection rule.

The original report described about 11 seconds. That run was untraced.
The new measurements demonstrate a complete local answer. They cannot
establish how much of that earlier wait was spent on a model.

## Where the remaining 32 stop

For every missed request, a second pass recorded whether ClewKit reached
the host's record checks. The earlier 37 misses split into 34 without a
complete match and three declined by the host. Now **28 lack a complete
match and four are declined by the host**. None reached the GapFiller
with a delegated choice. With the Itemizer available, 24 of the 32 ask
it to split the request. The other eight return a gap to the host.

Nine of the 28 unmatched requests would still fail even with a perfect
wording match. We kept them in the 232 so the comparison stays the same.

| What would still be missing | Count | Archived case numbers |
|---|---:|---|
| A project named HALO or NOVA | 5 | 001, 003, 004, 067, 081 |
| A reason for a failed review job | 3 | 054, 055, 077 |
| A shot's duration | 1 | 019 |

We checked the [requested records and fields](../../benchmarks/splitter/generalization/fixtures.py)
against the host's project list and the [answer check](../../benchmarks/splitter/generalization/observe.py).
The host and grader can report a job's status or a shot's frame count.
Neither currently supplies a failure reason or a duration in seconds.
For future tests, add the missing records and answers first.
Keep separate checks for unknown names so they can never select a
different project by accident.

That leaves 19 other incomplete matches and the four requests the host
declined. The next steps depend on where each request stopped.

- “Let it play” and “hand the task over for review” still lack enough
  wording evidence. Add alternative phrases with the same effect. Check
  nearby requests that would change the target or permission.
- Two requests would start a review on the selected version when the
  user asked for a shot. “Kick off a review for this shot” works when
  only a shot is selected. A host needs an explicit shot target before
  it can safely do the same with a version selected.
- The frame walkthrough only handles sh0040. The user asked for sh0020.
  A walkthrough with a checked shot ID and an answer from that exact
  row would cover this case.
- An unquoted note ended in “when you get a sec”. The app declined the
  ambiguous note. Ask for the intended text or let the user quote it.

Longer requests can also stop because a single clause is unclear. Check
the entire request before executing any prefix.

The current choice support covers one explicit selection at the beginning,
an optional parent in the same walkthrough, and a dependent inspection or
selection. It does not grant permission to write to an unspecified record.
When measuring future changes, keep the examples fixed and add independently
written requests with similar refusals. Count different wordings separately
from repeated commands with different IDs.

## Catch a lost match in pytest

`uv run pytest` checks each known success against
[saved requests, screens and results](../../tests/fixtures/text_requests/README.md).
One newly solved request cannot make up for losing another. Run
`uv run pytest -k reference-11` to check the original “pick a shot, any
shot” sentence on its own.

- [ClewKit](../../tests/test_request_regressions.py) checks all 200
  original successes, 45 targeted successes and 17 successful rewrites.
  It checks each of the 182 authored examples, then removes one example
  at a time for the 35 requests that still worked without it. Asking a
  model to split or judge a known success fails the test.
- For all 12 requests that leave the choice open, pytest checks both
  entering an ID during review and letting the GapFiller choose once
  after approval. [Six more checks](../../tests/test_deferred_slots.py)
  cover the complete phrases added to host after the study. They
  verify that the host can wait for the project to open before selecting
  a shot and that the version belongs to that shot.
- All 386 unsupported requests and 1,108 changes to permission, scope,
  conditions or timing must stop without a local action. The original
  32 unsolved requests are free to improve.
- With a sibling `host` checkout, [the workflow tests](../../tests/test_host_requests.py)
  run the 245 original and targeted successes against fresh in-memory
  app state. They check actual selections, edits, jobs, playback and
  answers. The app's record lookup also checks the rewrites and refusals.
  The reported sentence runs again with the app's current scenarios.
- [The home display tests](../../tests/test_display_requests.py) check
  all 51 authored examples. Set `CLEW_MASSIVE_ARCHIVE` to the local
  [MASSIVE 1.0 archive](unfamiliar-wording.md#reproduce-the-study)
  to include all 2,974 English test requests. This protects each of the
  13 known matches and all 1,924 refusals while allowing new matches.

These tests need no model, window, network or timing threshold. The
longer comparison below measures speed and requires a gain over the
older baseline. Use pytest to check that a replacement still matches
what already works.

## Repeat the comparison

Use adjacent ClewKit and host checkouts with the host Python
environment ready. The [comparison script](../../benchmarks/splitter/delegation/study.ps1)
uses both packages from the chosen checkouts and the same Python
interpreter for both versions. It writes to a separate directory.
Later versions of host added six examples for the complete request
and report extra facts about the latest version. Use the measured host
revision for the comparison so both runs see the same 182 phrases and
starting screens. From the changed ClewKit root in PowerShell, run the
following commands with fresh paths for the checkouts and results.

1. `git worktree add --detach ../before/clewkit c97b2b3`
2. `git -C ../host worktree add --detach ../before/host b1eeb7c`
3. `git -C ../host worktree add --detach ../measured/host ef0c128`
4. `./benchmarks/splitter/delegation/study.ps1 -Before ../before -HostRoot ../measured/host -Python ../host/.venv/Scripts/python.exe -Output ../results`

For the home display comparison, add `-MassiveArchive` followed by the
path to the original [MASSIVE 1.0 archive](unfamiliar-wording.md#reproduce-the-study).
The test reads the English test partition only. The repository contains
no dataset utterances. No model or external service is needed.

The [report](../../benchmarks/splitter/delegation/report.py) compares
cases in order and rejects changed requests, different starting observations
in the original replay, lost successes, changed actions on earlier
successes, and wrong or unsafe results. See the
[summary](../../benchmarks/splitter/delegation/results.json) for each
comparison and the [individual results](../../benchmarks/splitter/delegation/audit.jsonl)
for all 518 app checks. Both complete runs agreed on the outcome of
every request in all six comparisons. In the individual results,
`with_itemizer_before` and `with_itemizer_after` record the separate
splitter test. A value of `local` means a complete plan, `gap` means
the host gets an unresolved request, and `itemizer` means the planner
asked for a split. No model reply was simulated.
