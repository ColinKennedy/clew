# Can the planner tell which action has the requested result?

In “go to the animation task and then set it to in progress”, one
candidate would set the status to pending review. Searching the second
part leaves two keywords, “set” and “progress”. Both routes matched
one. Sending for review normally follows choosing the animation task,
so it got full credit for following the previous step. The update route
also paid a penalty for selecting the task again. Before the judge, the
scores were 0.80918 and 0.78044. A difference of 0.02874 is within the
0.03 margin. We want to rule out a contradictory change before judging.

## Plan agreed before changing the matcher

- [x] Freeze new example projects inside ClewKit first. Check exact
  actions, target IDs, changes, reads, and cases that must stop. Keep
  two domains out of development scoring until the first final run.
- [x] Bring the [local search](matching-trials.md#how-much-works-without-a-model)
  into the installed planner. Keep the direct route fast. A host can
  omit AI entirely. A cancellation or failed record check still stops.
- [x] Check the requested result before asking the judge. Test the
  two reported ties, ambiguous cases, and requests for different values.
- [x] Recognize different ways to request the same change using the
  existing examples, requirements and results. No extra author syntax.

Start from ClewKit `eed200e` and test host `3f08536`. The local planner
completed 200/232 and 18/56 separate rewrites. Keep every known success,
stop all known refusals and reject any new wrong action. Aim for the
prototype's 37/56 on the short requests and at least ten percentage
points more correct automatic outcomes on the new reserved examples.
Measure planning and elapsed time on the same successful requests.
Report any regressions and count review separately.

## Before changing the matcher

The [four projects](../../tests/fixtures/outcomes/README.md) contain
synthetic requests written before the scenario examples. Each has two
records, two competing changes, a selection and a read. The driver
independently applies the chosen widget targets. A correct result needs
the exact actions, correct answer key, unchanged other record, and no
model, review, example defaults or unfilled slots.

| Set | Completed automatically | Correctly stopped |
| --- | ---: | ---: |
| Newsroom and dispatch | 13/48 | 48/48 |
| Helpdesk and mixer, reserved | 11/48 | 48/48 |

Only aggregate scores were inspected for the reserved projects.
Run `uv run pytest tests/test_outcome_projects.py` for the regression
checks. A passing test for an unsolved request can still mean the
planner declined it. Count only verified automatic completions above.

## First results during development

1. A complete field name and owner can identify a read. “Show all the
   shots for this project” points to an authored list of shots. Keyword
   retrieval of individual steps had returned just project selection.
   Matching the field brought the development set to 17/48, the original
   set to 202/232 and the short requests to 21/56.
2. A change can name the value in an authored result. Require the same
   selected owner as the result and account for every word around the
   value. The host verifies any supplied ID. This brought the sets to
   40/48, 203/232 and 25/56. Both reported ties were gone. No old
   automatic success was lost.
3. A literal splitter that returns the input unchanged exposed a separate
   defect. The frozen code proposed actions on 25/48 unsupported development
   cases. The first two changes still let 21 through. A host that verifies
   records now gets a gap when the original request fails verification.
   The same splitter produced zero unsafe proposals after this change.
4. In pre-split planning, constraining only the last step still let the
   whole preceding scenario send the task to review. Constrain both
   the requested selection and the change before ranking. Leave genuinely
   competing results to the existing ambiguity checks.

## Candidate before the reserved run

The original word matcher still has first choice. The additional search
uses ordinary examples and the existing facts. All inferred matches go
through the same host lookup, selection, pin and prerequisite checks.
The earlier experiment runs on its original phrase index so the saved
comparison remains reproducible.

- **Equivalent results.** A change must have a single fixed result on
  the same record as its selection requirement. A positive command must
  mention the value in full. “Start the task” and “begin work on the task”
  describe that same step, so “start working on the task”, “move the task
  into work”, “mark the task as started” and “make the task in progress”
  reach the same value. Tests remove the supporting examples one at a
  time and check a different owner and activity in a pump controller.
  The activity alone never establishes the value.
- **Short commands.** Keep the precise requested field, qualifier or
  action. A repeated noun may include a single spelling error only
  when the selection command and original ID are intact. No record
  lookup tries a corrected ID. Shortening a qualified field can require
  review, as in “read job result” without the monitor name.
- **Language coverage.** A small number of English forms cover looking
  up a record, handing something over for a named purpose and ways of
  referring to the current record. These depend on evidence for the
  entire operation. They use no host-specific identifiers or new syntax.
  We did not bring over the prototype's broad keyword substitution.
  It can lose an important qualifier such as “simulated” or treat a
  possible name like `xhot` as a misspelled owner.
- **Model behavior.** Classic returns a gap instead of letting a splitter
  authorize an unmatched example. This also applies without a resolver.
  In the two optional modes an always-accepting test judge used to get
  18 unsupported development suggestions for review. Excluding unsupported
  changes and unrelated fields stopped all 18 before a call. Forced AI
  still checks every accepted clause together.
- **Cost.** Recomputing the same tables for every planner took about
  6.5 ms for the 189 examples. Caching the last eight matching catalogues
  took about 0.1 ms on reuse. The first build still pays that cost.
  Requests, live checks and choices are outside the cache.

Before scoring the reserved projects a second time, the in-memory
workflow reached 211/232 original requests and 38/56 rewrites automatically.
Another two rewrites needed review. Newsroom and dispatch reached 42/48.
All 201 original and 48 development refusals stopped. The offscreen
run of the frozen code reproduced the 200/232 and 18/56 starting point.

The first run of candidate `026e523` on the reserved projects completed
19/24 helpdesk and 19/24 mixer requests. All 48 near misses stopped.
That is 38/48, up from 11/48. These results preceded the chat report below.

## “Select the latest anim version”

Reproduced the user's five rows with ClewKit `d3920d5` and test host
`bdc1810`. The initial version was `ORBIT_sh0060_comp_v002`. A test
splitter returning exactly the recorded “Select the latest version”
caused the ranker to offer both steps in the notes scenario. It used
`version_list/row[latest]`, retained the comp binding, and added an
unrequested read. The local outcome checks prevent that substitution
but cannot determine which row an unfamiliar qualifier refers to.

Keep the qualifier on the original request. The host knows how to
restrict its rows, and must explicitly confirm both the qualifier and
an exact selection ID. Without both, leave the request uncovered.

The offscreen QML test now selects `ORBIT_sh0060_anim_v001` in one
action through the in-process and MCP drivers. It preserves the original
command, does not read notes, and never calls the splitter. A separate
folder and draft test exposed a stale proposal binding even with the
right click target. ClewKit now uses the confirmed ID for the target,
the selection it expects to observe, and the proposal binding. A change
of folder before approval prevents the click. The host still owns the
meaning of “signed” or “anim” and the ordering of its records.

## Measured results

Each fraction counts correct automatic completions out of supported
requests. The earlier and later runs used the same 189 examples in
the test host at `3f08536`, with AI disabled. The [paired results](../../benchmarks/splitter/generalization/outcome-audit.tsv)
include all requests and both timings. They compare ClewKit `eed200e`
with the combined matcher including the ordered selection check.
The `anim` conversation above uses newer host code and is a separate test.

The 56 short rewrites are [saved outputs of an earlier Gemma run](../../benchmarks/splitter/generalization/reserved.py).
They include “set in progress” and “play version latest”. They test how
the planner handles terse text. They are not independent samples of
what people type. No model ran during this comparison.

The four small apps used identical Gherkin, layouts, request text,
starting records and answers in both runs. Only the shared planner
changed. For example, the dispatch step already said it sets the
parcel's status to `on_hold`. “Put it on hold” started working without
adding those words. The list in `automatic.txt` was expanded after the
run to require each individual success in future tests.

| Requests | Before | After | What did not complete automatically |
| --- | ---: | ---: | --- |
| Original test host | 200/232 | 211/232 | 21 uncovered |
| Short rewrites | 18/56 | 38/56 | 16 uncovered, 2 for review |
| Newsroom | 6/24 | 20/24 | 4 uncovered |
| Dispatch | 7/24 | 22/24 | 2 uncovered |
| Helpdesk, reserved | 6/24 | 19/24 | 5 uncovered |
| Mixer, reserved | 5/24 | 19/24 | 5 uncovered |

All 218 previous automatic QML successes kept the same planned steps,
actions, skips, replies, selections and added notes. All 201 unsupported
requests produced no suggested action. The four synthetic apps kept all
24 previous successes and stopped all 96 unsupported requests. Those apps
use simple two-record screens. Their 80/96 result does not predict the
success rate on general English.

The median wall times below compare the **same** requests. Timing starts
at the session proposal and includes observing the screen, immediate
approval, Qt execution and reading the answer. It excludes creating the
test window, building the planner and human reading time. A rejection
ends at the proposal. Tests requiring review never count as automatic.

| Matched requests | Planning before | Planning after | Elapsed before | Elapsed after |
| --- | ---: | ---: | ---: | ---: |
| Same 200 original successes | 1.26 ms | 1.29 ms | 42.62 ms | 43.88 ms |
| Same 18 short successes | 2.59 ms | 1.50 ms | 49.74 ms | 54.03 ms |
| Same 201 refusals | 1.02 ms | 1.29 ms | 1.02 ms | 1.29 ms |

The 11 new original successes took a median 33.62 ms. The 20 new short
successes took 36.12 ms. The sum of request times across all 489 cases
went from 14.28 to 16.07 seconds. More requests now execute actions.
The first candidate run gave 42.06 ms and 46.75 ms on the two sets of
shared successes. The rerun was slower. The clear gain is accuracy.

### Recheck against the squashed release

After rebasing we ran the same 489 cases against `763fdb4` and the
updated matcher in `7f39ad4`. The [release comparison](../../benchmarks/splitter/generalization/release-audit.tsv)
records each request, decision and time. Both runs used the same test
host at `3f08536` and the same timing boundaries as above. All 218
previous successes produced the same actions and observed results.
We again got **200 to 211 of 232** original completions and **18 to
38 of 56** rewrites. No unsupported action was proposed or run in 201
checks. Two further rewrites still required approval.

| Same requests on both revisions | Planning before | Planning after | Elapsed before | Elapsed after |
| --- | ---: | ---: | ---: | ---: |
| 200 original successes | 1.28 ms | 1.34 ms | 29.39 ms | 30.38 ms |
| 18 short successes | 2.63 ms | 1.44 ms | 42.07 ms | 38.76 ms |
| 201 refusals | 1.07 ms | 1.30 ms | 1.07 ms | 1.30 ms |

The newly completed requests took 24.34 ms for the 11 originals and
23.79 ms for the 20 rewrites at the median. Summed request time went
from 11.29 to 12.45 seconds, including 31 more successful executions.
Qt times varied across runs and other tests ran on the same machine.
The repeatable gain is in how many requests finished.

On the same release comparison the four apps again rose from 24 to 80
of 96, with all 96 refusals intact. MASSIVE still improved by only
three supported actions. See the [separate conversation test](conversational-handoff.md)
for what happens to unclear wording, including the cost of a handoff.

### Reproducing the comparison

To reproduce the comparison, set up the [optional host](optional-host.md)
and use its Python environment with Qt offscreen. Put the ClewKit revision's `src`
first on `PYTHONPATH`, followed by the frozen host's `src` and `benchmarks`.
Run `python -m benchmarks.splitter.generalization.outcome_run before.jsonl`
and repeat with the other ClewKit revision and a fresh `after.jsonl`.
Use `python -m benchmarks.splitter.generalization.outcome_run audit.tsv --compare before.jsonl after.jsonl`
to reject a changed starting screen, lost success or wrong action before
writing the paired report.

## What still fails

- **A missing record or missing data.** Five original requests name
  HALO or NOVA, which do not exist in this data. A request for duration
  needs a frame rate. A failed job's status does not give its cause.
  A host that can supply those facts should handle the gap.
- **A number without the record prefix.** “Open shot 30” and “Open
  shot 40” still fail the [binding tests](interactive-plan-walkthrough.md#4-binding-regression-tests-only)
  in the reference app. With ORBIT selected, the host receives
  `unverified_target`. Without a selected project, review shows
  the literal number with an example project. Neither ran automatically.
  The host needs a unique lookup within a confirmed project before
  substituting `sh0030` or `sh0040`. Other apps may use those numbers
  as distinct IDs. Test ambiguous numbers and missing records before
  accepting a shorter form.
- **There is no matching read for that record.** A step written for
  `sh0040` cannot report the frame range for `sh0010`. Author a reusable
  read if the host supports one. Keep the caller's ID during any handoff.
- **An indirect request or an uncertain boundary.** “Clear the story for
  press”, “Who's got this ticket?” and “Let me hear this channel alone”
  still fail. A note about “lighting and framing” can look like two
  commands. Quoting a note preserves its exact contents. Future work
  should evaluate the boundary separately from the choice of action.
- **Missing context needs a real way forward.** A song ID without an
  album used to produce a gap followed by a selection that could not be
  checked. Only offer the selection for review when a scenario can
  actually supply its parent. Otherwise leave the whole request to the
  host. The music example in `tests/test_phrases.py` guards this case.
- **Review still matters.** “Read job result” and “read failed job”
  abbreviate a more specific field. The planner can show the intended
  step but leaves it for approval. We did not promote a guess based on
  the first suggestion alone.
- **Keep approved parts during review.** Rejecting just the final version
  step sent the original sentence back through the splitter. It merged two
  instructions, losing the accepted project selection. A rejection with
  no new wording now keeps the accepted steps and leaves the rejected
  one open. A written correction can still change the interpretation.
- **Unfamiliar domains.** On the 2,974 English MASSIVE test messages
  the display could perform 1,050 requests. Local matching chose the
  right action for 16, up from 13. It declined all 1,924 unsupported
  messages. Accepting the first review suggestion raises the correct
  count from 62 to 65 but still suggests one wrong action and 13
  unsupported ones. This replay has no model and no execution. It
  measures action labels only. Declining work is not a completion.

## Wider regression checks

An early guard blocked too much. It correctly stopped a splitter from
dropping an important word, but also refused requests missing a parent
selection, personal input or a result that would only exist after a job.
The reviewed route keeps the matched steps fixed while planning the
missing prerequisites. Where a known read requires a different record,
the host gets the read as a gap. Unknown groups and rejected lookups in
an already selected parent still stop. A separate change keeps tentative
standalone display topics eligible for review while requiring a field
match for reads tied to a record.

The [example app workflow](../../.github/workflows/outcome-tests.yml)
runs all four hosts and the local regression suite on Python 3.11 and
3.14 without a sibling checkout or a model. It protects individual
successes, both reviewed rewrites, 386 refusals, 1,108 changed commands
and 560 changed rewrites. The optional integration tests replay the
same requests against the host and check the resulting data.
