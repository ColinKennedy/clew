# Checking actions, multi-step requests and unfamiliar wording

**The largest gain was on short requests.** On 56 requests replayed in
host, the previous experiment completed 27 automatically and got 11
wrong. The new experiment completed 37 automatically and two after review.
It got none wrong. Both versions made two AI calls on this set.

The comparison starts from the [previous hybrid experiment](selective-classic.md).
It used local splitting first and let classic handle ties. The three new
experiments are in the [benchmark code](../../benchmarks/splitter/generalization/matching_trials.py).
The installed modes remain `classic`, `batched` and `ai`. We kept the same
scenario examples, the same model and the same grading rules.

## Results on the original 433 requests

| QML result | Previous hybrid | All three changes |
|---|---:|---:|
| Completed automatically, out of 232 | 209 | **213** |
| Completed after review | 0 | **3** |
| Left unresolved | 23 | 16 |
| Wrong result on a supported request | 0 | 0 |
| Unsupported suggestions, out of 201 | 14 | **0** |
| AI calls for splitting and judging | 7 + 6 | 7 + 6 |
| Median planning time | 1.69 ms | 1.87 ms |
| Median time through the answer or refusal | 13.75 ms | 14.78 ms |
| 90th percentile | 59.22 ms | 57.78 ms |
| Total request time | 23.31 s | 24.68 s |

The new planner kept all 209 automatic successes. For those requests the
executed actions, selected records and added notes agreed. Two requests
also gained a returned list of shots. The 209 took 18.74 seconds before
and 18.69 seconds after. The new planner did more work overall. These
measurements give no evidence for a speedup.

We held back all unsupported proposals before approval in both runs.
The useful measure is how often the planner suggested an action anyway.
“Play every version” and “Set the task to done” were among the 14 it
stopped suggesting. A zero here only describes these particular tests.

## What helped

1. **Check each proposed action.** A matching scenario can contain more
   steps than the request. Keep one supported action per clause. Require
   the verb, object, qualifiers and requested result to fit. Ask the host
   to verify the record and add any actual prerequisites. This removed all
   14 unsupported suggestions on the original set. It also stopped “read
   job result” from starting a new review.
2. **Check each part of a longer request.** Keep the understood parts,
   resolve references against the preceding selection and try the missing
   wording in context. Check requirements and pins for the entire plan
   before proposing it. A missing or ambiguous part stops the request.
   This gained three completions when paired with the wording changes.
3. **Use declared results and existing phrases.** “Set in progress”
   can name the value of a task's status. A shortened question can refer
   to an object named consistently in several examples. We separately
   tried a few English expressions like “dig into” for “inspect” and
   “hand it over for review” for “send it for review”. A potentially
   ambiguous “drop a note” always needs review.

| Changes enabled | Complete plans out of 232 | Unsupported suggestions out of 201 | Correct action names out of 56 | Wrong names | Unsupported suggestions out of 145 |
|---|---:|---:|---:|---:|---:|
| Previous hybrid | 209 | 14 | 25 | 12 | 37 |
| Check actions | 209 | 0 | 34 | 0 | 0 |
| Multi-step matching | 209 | 14 | 25 | 12 | 37 |
| Wording | 213 | 14 | 27 | 12 | 37 |
| Actions and multi-step matching | 209 | 0 | 34 | 0 | 0 |
| Actions and wording | 213 | 0 | 37 | 0 | 0 |
| Multi-step matching and wording | 216 | 14 | 27 | 12 | 37 |
| All with the wording check limited to declared results and examples | 209 | 0 | 37 | 0 | 0 |
| All three | **216** | **0** | **37** | **0** | **0** |

These are **plans** on saved screens. The 56 supported rewrites and 145
unsupported ones use a single screen to compare action names. Each
method requested 13 AI calls on each set of 433 and 201. Identical
prompts shared the model reply within a request for this comparison.

All seven gains on the original set depended on the wording check's extra
English rules. The short requests gained 12 correct action names even
with that part disabled. The action and sequence checks still used
English. This is stronger evidence for checking actions and declared
results than for expanding a list of alternate verbs. We used these
requests during development. They cannot predict accuracy on new users'
wording.

## What actually ran on the 56 short requests

We gave each [supported request](../../benchmarks/splitter/generalization/wording_checks.py)
a suitable starting screen and ran both planners. A selected version
was deliberately older than the newest one. The shot for frame questions
was always sh0040, including when the request named a different shot.

| Verified in QML | Previous hybrid | All three changes |
|---|---:|---:|
| Completed automatically | 27 | **37** |
| Completed after review | 0 | **2** |
| Wrong | 11 | **0** |
| Unresolved | 18 | 17 |
| Median through the answer or refusal | 28.12 ms | 26.63 ms |
| Total request time | 4.34 s | 4.10 s |

The action-name and QML scores answer different questions. For example,
two submissions work with a shot selected, while the shared screen also
has a version selected. Six earlier plans had redundant steps that the
tracker safely skipped. Other plans had the right action name and the
wrong effect. The new checks caught the following differences.

- “Play version latest” now opens the latest version before pressing Play.
- Four noisy frame-range questions now return frames 1001 through 1048.
- “Add review note about the comp” now saves “the comp” on the selected
  version. The earlier plan saved the literal placeholder `<body>`.
- “Open version latesf veRsion” now stays unresolved. The old plan also
  checked status, an extra action the user never asked for.

## When the user asks the app to choose

“Open any shot and get its latest version” and the variant with “a shot”
both succeeded after review from three different starting screens.
The six requests took a median of 120 ms. The previous delegated
experiment took 545 ms and used a judge once per request. The new one
needed no splitter or judge. The host still chose a real shot, and the
planner checked that its latest version belonged to that shot. Six
corresponding requests to delete the version stopped. These 12 checks
are separate from the totals above.

## Numbered shots in the installed planner

“Open sh0060 from ORBIT, show the latest version then open sh0150 and
then 0130 and 0010” also works directly in ClewKit. The host can send
the raw text. The host's `/plan` now passes the wording through to
ClewKit. The direct test fails if a model is called.

The real QML run selected ORBIT and sh0060, showed
`ORBIT_sh0060_comp_v002`, then selected sh0150, sh0130 and sh0010 in order.
Planning took about 3 ms. Running the six UI steps took about 2.2 seconds.
Replacing either abbreviation with 9999 stopped the entire proposal.
The [offline regression tests](../../tests/test_numbered_selections.py)
also cover conflicting IDs, a changed project, pins and the plan shown by
MCP. A [sibling integration test](../../tests/test_host_requests.py)
passes the raw request through the planning tool using the host's own
scenarios and data. No feature file changed. Ordinary chat routing
remains the host's choice.

We also rotated the four shot IDs through every starting shot in the
four projects. Initially 58 of 62 lists worked. A literal example for
“open sh0040” won over the general shot selection and could only name
that one record. Within a numbered list ClewKit can now use the unique
authored selection template for that same target. A standalone command
keeps its exact example. The host still validates every record.
All 62 lists then completed through the host workflow in memory,
with a median planning time of 2.6 ms. All 124 variants with an invalid
number stopped before any action. These variations test record handling
with the wording held constant.

### Repeating a request for notes

“Open sh0060 from ORBIT, show the latest version then open sh0150's notes
and then 0130 and 0010” asks for a different result. The first two parts
stay the same. For each of the next three shots, ClewKit selects that
shot, opens its latest version and shows the notes for that version.
The original request has five parts and the plan has twelve steps.

The preceding “show the latest version” supplies the version choice.
The planner checks that the named record can be selected and that the
app has a read for the requested field, such as “open the notes for this
version”. Each abbreviated number repeats that inspection. An explicit
“then open sh0130” starts a new command. Without the earlier version
choice this rule leaves the missing context to the host.

The host resolves the version separately for every shot. A different
version selected while the user is away stops the read. A missing shot blocks
the entire plan. This rule cannot copy a write, invent a record or add
a field that the scenario library doesn't describe.

The end-to-end test found one note on `ORBIT_sh0150_lighting_v001` and
none on `ORBIT_sh0130_comp_v004` or `ORBIT_sh0010_comp_v004`. It checked
that the notes panel cleared. The sibling tests repeat both requests
across all four projects. Each form has 63 valid lists including the
original and 126 cases with one invalid number.

### When the first request names an owner

“Open Bob’s latest shot version” can be the first and only step. An
existing action such as `open the latest shot version by <artist>`
supplies a place for Bob. ClewKit keeps the whole object description,
including “latest”, and asks the host to verify the name and destination.
The one-step Gherkin test starts with an empty screen and Jo as the
example artist. It opens Bob's work even without alternate phrases.

The same wording can also connect two steps. With a project open,
“open sh0060's latest version” selects the named shot, then selects
the latest version under that shot. The match follows the steps'
declared requirements and results. A previous instruction is only
needed to supply something missing, such as which version to inspect
when the user asks for a shot's notes.

host distinguishes a version's author from a task's assignee.
Its scenarios don't say which one Bob is. A judge accepting the
nearest match used to lose Bob and open a version of the current
shot. Now the host gets the original request, `covered: false`,
`needs_agent: true` in the gap and guidance to verify the owner.
It can look up the relationship, ask the user or handle the task
itself. No prefix runs. Changing the requested panel cannot remove
that requirement.

We tried “Open sh0060's latest version” as the first request with the
project open and a different shot selected. We changed the shot ID
across four projects and kept the wording fixed. Without AI, ClewKit
opened the correct latest version for **0 of 62 shots before the change
and 62 of 62 after**. Both versions stopped all 124 requests with an
unknown ID or unsupported owner before execution. The [workflow test](../../tests/test_host_requests.py)
keeps these cases separate from the original audit.
The [independent tests](../../tests/test_possessives.py) also check
branch opening hours and podcast transcripts without QML or a model.

### Why the notes request takes about 2.5 seconds

The earlier 32.59 ms was the median time to finish the 209 requests
that both versions of the original experiment completed automatically.
Of those, 157 ran a single UI step and none ran more than three.
The ORBIT request for notes runs twelve steps, including four scrolls
to bring different shots into view. Those scrolls took 1.92 seconds
in total, about 78% of the time. Planning took about 5 ms.

We compared ClewKit before and after the first-request change with
the same host code (`0eac09f`). Both versions already supported
the twelve-step request. The earlier build without notes support
(`df7c7a5`) declined it on all three attempts.

| Median elapsed time | Before (`02268b0`) | After (`d4aa543`) |
|---|---:|---:|
| Play the selected version, 1 step | 41.75 ms | 37.80 ms |
| Select four shots and show the first shot's latest version, 6 steps | 2.257 s | 2.242 s |
| Select the shots and show notes, 12 steps | 2.454 s | 2.460 s |
| Plan the 12 steps alone | 5.30 ms | 5.27 ms |
| Run all 12 with instant scrolling | 534 ms | 530 ms |

We used the installed planner and ran each request six times per version
in the host. The clock started when ClewKit received the request and
stopped when the steps finished. We approved immediately and excluded
app startup, index construction and checks after execution. The
twelve-step runs took 2.411–2.489 s before and 2.381–2.537 s after.
We disabled scroll animation only in the last test to isolate its cost.

We also replayed the 207 earlier successes that used no AI, once per
version, with the same combined experiment as in the original audit.
The other two used a model. Both versions completed all 207 without
review. Both repeated one version selection that the historical run
skipped and returned a shot list that the historical run omitted.

The median fell from 45.78 ms to 43.90 ms, while the total
rose from 11.97 s to 12.28 s. Comparing each request with itself,
the median change was 1.12 ms slower. The [paired timings](../../benchmarks/splitter/generalization/owner-timing.tsv)
show no consistent speed gain. The clear gain was opening the right
record on the first request.

## Where the 16 misses remain

- **Nine lack data or an answer.** Five mention HALO or NOVA. Three ask
  why a job failed and one asks for a duration. The reference app lacks
  those projects or fields. See the [data checks](delegated-requests.md#where-the-remaining-32-stop).
- **Four need a clearer target or message.** Two ask for a shot review
  while a version is selected. One asks for another shot's frame range
  through a walkthrough fixed to sh0040. One note has an ambiguous ending.
- **Three involve jobs.** One requests a deliberately failing job in
  unfamiliar words. Two combine starting a job with checking its progress
  or inspecting its failure. A check that requires a finished job needs
  a way to wait for the result or direct the user to the live monitor.

For the next test, freeze another set of requests before changing the
matcher. Check the requested field and target on fresh screens. For
example, pair “play latest” with “play selected” while the two point at
different records. Keep explicit review for uncertain changes.

## How much works without a model?

The 213 automatic results above included two requests that needed a
model. Removing the Itemizer also turned off a useful local search in
the [experimental planner](../../benchmarks/splitter/generalization/selective.py).
We tried keeping that search available and declining its suggestion
when it needed AI. No model or saved model reply was used.

| Automatic completions | Original 232 | Unfamiliar wording within those 232 | Separate short requests |
|---|---:|---:|---:|
| Installed planner | 200/232 | 54/84 | 18/56 |
| Combined experiment with Itemizer absent | 204/232 | 57/84 | 23/56 |
| Keep local search, omit extra English alternatives | 207/232 | 61/84 | 37/56 |
| Keep local search and extra English alternatives | 211/232 | 64/84 | 37/56 |

The last row also completed three original requests and two short ones
after immediate approval. It kept every earlier automatic success.
Both local search variants stopped all 386 saved refusals, 1,108
changes to existing requests and ten changes to each of the 56 short
requests, including cancellation, delay and an extra deletion. These
checks overlap. The short requests were used in development. Even the
third row uses some English rules for checking actions.

We used ClewKit `6632d55`, host `3f08536` and its 189 example phrases.
The [workflow checks](../../tests/test_host_requests.py) and
[saved results](../../tests/test_matching_effects.py) supplied starting
screens and expected actions, records, replies and edits. One request
selected the already correct latest version again in every variant.
We counted the verified outcome and kept the difference in step count
visible here.

For the last two rows we used [Structural and Combined](../../benchmarks/splitter/generalization/matching_trials.py)
in memory. We intercepted a request to split or judge inside
`HybridPlanner.fallback` and returned no candidate there. The remaining
checks could still find a unique match or return the whole request as
a gap. Returning an empty list from a dummy Itemizer instead produced
empty plans for seven original requests. An empty plan gives the host
no useful explanation, so we discarded that approach.

Across the 200 shared successes, median planning took 0.67 ms in the
installed planner and 0.73 ms in the last row. Through the answer in
memory both took about 2 ms. We ran twice in alternating order. These
timings exclude drawing the UI and waiting for animations.

The next test should compare what each tied plan would actually do.
For “set it to in progress”, one choice set the task to pending review.
For “show all the shots for this project”, only one choice included
the step that reads the list. Check those distinctions on fresh wording
before considering a change to the installed planner.

## How to check the results

The [audit](../../benchmarks/splitter/generalization/matching-audit.tsv)
contains 433 original requests and 201 rewrites. The first nine method
columns describe plans. The two `_qml` columns show the observed result.
`exact` means the requested steps ran and the result passed the checks.
`satisfied` means an observed selection or status already met a requirement.
`-review` indicates that approval was required. Blank QML cells are
unsupported rewrites that were only scored as proposals. The final
column records the expected steps, values, targets, answer fields,
selection checks, review requirement and AI call count on the saved screen.

Run `uv run pytest tests/test_matching_trials.py tests/test_action_check.py tests/test_meaning_match.py tests/test_multi_match.py tests/test_numbered_selections.py`
from ClewKit. Fourteen of the 634 requests have recorded model replies.
The replay fails on unexpected model calls. The tests also exercise
262 previous local successes, 386 refusals and 1,108 altered requests.
These checks overlap the audit and must not be added to its totals.

With the host checkout, run
`uv run pytest tests/test_matching_effects.py tests/test_host_requests.py`.
These tests use the app's workflow and records in memory without Qt or
a model. For a linked worktree set `CLEW_HOST_ROOT` to the host checkout.
The [recorded outcomes](../../tests/fixtures/text_requests/matching-effects.jsonl)
cover all 56 short requests and 16 additional successes. The checks
compare answers, actions, review decisions and the exact records read
or changed. Another run starts a previously pending task in progress
to require the actual submission. The host suite also exercises
`/plan` through MCP with the real notes panel and its scripted agent.

For live runs, use the [QML and model setup](batched-matching.md#reproduce-the-measurements)
with host `f5081ce`. Include ClewKit's `tests` directory in
`PYTHONPATH`. Use an empty output directory called `runs` and append
`--url http://127.0.0.1:11434 --model gemma3:latest` to the first three commands.

1. Run `python -m benchmarks.splitter.generalization.selective_run runs/hybrid.jsonl --variant hybrid`.
   Repeat for `combined`, changing the filename too.
2. Run `python -m benchmarks.splitter.generalization.selective_run runs/all-hybrid.jsonl --variant hybrid --wording`.
   Repeat for `combined` and `all-combined.jsonl`. To check the separate
   choice requests, use `--delegated` in place of `--wording` and a fresh filename.
3. Run `python -m benchmarks.splitter.generalization.selective_rewrites runs/screens.jsonl --trials --screens`.
   Repeat without `--screens` for `rewrites.jsonl`.
4. Run `python -m benchmarks.splitter.generalization.matching_report runs audit.tsv`.
   The command checks case identity and the original plans against the QML runs.

The clock started before observing the screen and stopped after the
answer, completion or refusal. It includes model and UI time. It excludes
startup, setup and the time a person would spend reading the proposal.
The two 433-request runs overlapped. An earlier pair took 24.20 and
25.26 seconds, with the same outcomes. The reported pair reused a table
of read-only examples across planners. The last change also rechecked
single actions with the host. We repeated the five affected original
cases in QML and kept the full-run timings. All five still passed.
The 56-request comparison includes the final check.

The numbered-shot test uses the updated host with project
preservation, available since `8b1bf75`. It is separate from the
433 original requests, as are the checks of delegated choices.
