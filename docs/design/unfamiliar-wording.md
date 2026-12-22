# Six ways to understand unfamiliar requests

**Update.** The [production replay](production-phrases.md) checked all 433
requests again using the installed package. The planner now uses the
ordinary examples in your scenarios. The original experiment follows.

## What changed

**The prototype completed 49 of 84 supported requests, up from 14.**
That raised the completion rate from 16.7% to 58.3% in the reference app.
The matcher recognized the steps in 52. Three plans could not run safely.
All 41 unsupported requests stopped before any action.

On 88 requests both versions completed, the median time rose from 81.9 to
82.4 ms. The 90th percentile rose from 142.4 to 153.1 ms.

**The gain depends on the app's vocabulary.** We had seen the 84 requests
before. A separate set improved from 15 to 21 out of 56, but all six gains
were “open shot” followed by different numbers. On an independent public
test in a different domain the language changes got only 16 of 1,050 right,
with one wrong choice. That result limits what we can claim outside this app.

The experiments are in [the benchmark](../../benchmarks/splitter/generalization/).
No model or network call was used for matching. During the experiment the
installed planner and host stayed unchanged.
The original benchmark calls the [previous test matcher](../../benchmarks/splitter/fast_path/interpret.py),
which uses regular expressions. App authors can keep writing
[plain alternative phrases](../planning.md#write-alternative-phrases).

## Which ideas helped

All counts in this table use the same 84 supported requests. The previous
method and the same method with only the literal examples each completed
14. The first two columns add just one idea to those examples. The last
column removes just that idea from the full method, which completed 49.
The effects overlap.

| Idea | Steps recognized | Completed in app | Completed if removed |
|---|---:|---:|---:|
| Share words across compatible actions | 30 | **29** | 29 |
| Combine examples of the same step | 14 | 14 | 49 |
| Remove harmless conversational endings | 18 | 18 | 44 |
| Match questions to information the app can show | 25 | **24** | 38 |
| Look up exact records within their parent | 14 | 14 | 45 |
| Include suggestions accepted during review | 16 | 15 | 49 |
| **All six** | **52** | **49** | — |

- **Shared words** gave the biggest gain. A word like “grab” can stand
  for “open” only when the entire request matches a compatible navigation
  step. “Roll back” cannot become “play back”. This still needs a small
  hand-written English dictionary.
- **Questions** added 11 completions to the other five ideas. The study
  identified what read-only steps could reveal and built 939 questions
  from phrases for those fields. “Has the review run passed?” reads
  the actual job row. “Why did it fail?” stops because status alone
  cannot explain a cause. The test checked replies against application
  data independently. These are benchmark replies, with no new chat UI.
- **Conversational endings** added five completions alongside the other
  ideas. The same words inside a note must remain part of its body.
  A time like “at midnight” must stop an immediate action.
- **Record lookup** added four completions and prevented a task selection
  from silently changing shots. A short ID such as `sh0060` can exist in
  several projects. The host must return one exact match within the current
  project. Missing, duplicate and out-of-scope records stop the plan.
- **Combinations and suggestions** added no completions to the 84 on top of
  the other four. Together they did help two deliberately constructed
  requests, “Show the review result” and “Show the review state”. The
  remaining four ideas completed 18 of those 20 targeted requests.

Only shared words and questions cleared the five-request threshold alone on
the 84. Neither alone was safe across all screens. Both retained the previous
wrong-shot behavior. Without question handling the earlier method opened the
right panel on three targeted questions without returning the requested
answer. These cases count as wrong. This is why independent counts and a
test of the combination both matter.

## What the app actually did

| Requests | Earlier | All six | Unsupported stopped by all six |
|---|---:|---:|---:|
| Original, included in the next row | 74/75 | 74/75 | 76/76 |
| All prior cases | 126/128 | 126/128 | 134/134 |
| Archived alternative wording | 14/84 | **49/84** | 41/41 |
| Targeted checks written during development | 0/20 | 20/20 | 26/26 |
| **Total, counting the original once** | **140/232** | **195/232** | **201/201** |

Of the 195 successes, 193 followed the full expected path. Two skipped a
step after verifying the goal was already true. All 37 other supported
requests stopped without executing a partial plan. No wrong choices,
misdirected writes or altered note contents were observed with all six
ideas. The 262 prior results retained the same actions, skipped steps and
destinations as the [saved comparison](../../benchmarks/splitter/fast_path/accuracy-audit.jsonl).
The new tests exposed the previous method's three missing replies and one
out-of-scope task selection. These four failures are outside the original 262.

For each archived request we supplied a fixed starting screen using the
[real app fixtures](../../benchmarks/splitter/generalization/fixtures.py).
The current project was generally ORBIT, the current shot sh0040, and
the selected version v002 where a version was needed. Job questions used
finished jobs with known results. Some requests name nonexistent projects
or ask for actions the walkthrough cannot perform in that state. All stay
in the original denominator of 84. No expected answer or step was passed
to the matcher.

| Actions in the request | Earlier completions | Steps recognized now | Completed now |
|---|---:|---:|---:|
| One | 13/66 | 44/66 | 44/66 |
| Two | 1/14 | 7/14 | 4/14 |
| Three | 0/4 | 1/4 | 1/4 |

The difference between 52 recognized and 49 completed is entirely in
two-action requests. No part of these plans ran.

- `ph0_069` would open sh0020, but the frame walkthrough is fixed to sh0040.
- `ph0_075` would add a version note then submit a shot review. The app
  submits against the selected version first.
- `ph0_076` would start a job then check its result immediately. The
  available step requires a finished job.

The other 32 requests had no complete language match. They include 22
single actions and ten longer requests. No judge or gap filler was called.
Among the single actions, normal review jobs improved from 1/9 to 8/9,
but **all six requests involving failed jobs still stopped**. Browsing
projects and listing shots missed six of ten. Task changes and selection
missed four of ten. The remaining six misses involved opening or timing
a shot, playing a version, writing notes or submitting a review.

Some gaps need more than another phrase. Five of the 35 misses refer to
HALO or NOVA, projects absent from this host. The monitor cannot explain
why a job failed. The earlier failures also remain. B11a contains a
purpose clause and Reserved 15 asks for a shot review with a version selected.

The archived app comparison gained 35 and lost zero. The two-sided exact
sign test gives p = 5.82 × 10⁻¹¹. This describes the paired requests in
this set. Shared phrases and prior exposure limit what it predicts elsewhere.

## How long did the full change take?

We repeated the wall-clock comparison with the earlier matcher and all
six changes together. We used the same 159 requests and both orders,
for another 636 timed runs. The 88 cases that worked with both versions
are the direct comparison. The other 35 successes took 72.2 ms at the
median. They used to stop without performing an action. The remaining
36 stopped either way.

| Measurement | Earlier median | All six median | Earlier 90th percentile | All six 90th percentile |
|---|---:|---:|---:|---:|
| Observe and plan, 88 common successes | 0.871 ms | 0.875 ms | 1.306 ms | 1.277 ms |
| Complete those 88 requests | 81.95 ms | 82.42 ms | 142.36 ms | 153.15 ms |
| Complete 35 new requests | — | 72.23 ms | — | 119.86 ms |

The 90th percentile rose by 10.8 ms, or 7.6%. This exceeded the absolute
10 ms threshold but stayed below the 10% threshold. Twelve requests
took over 10 ms longer and nine took over 10 ms less. With just two
runs per method per request, the data cannot rule out a slowdown for some
requests. The [full timing data](../../benchmarks/splitter/generalization/overall.tsv)
include the two orders separately.

## Did question handling slow things down?

**The median for completed requests rose by 0.95 ms.** The table compares
the full method with the same method minus questions. Both used the same
screens and the normal scrolling behavior. Times are in milliseconds.

| Measurement | Median off | Median on | 90th percentile off | 90th percentile on |
|---|---:|---:|---:|---:|
| Build the phrase index once | 7.005 | 7.529 | 7.725 | 8.351 |
| Match a request, no screen | 0.190 | 0.191 | 0.308 | 0.315 |
| Observe and plan, 112 common successes | 0.917 | 0.957 | 1.279 | 1.344 |
| **Complete those same 112 requests** | **80.46** | **81.42** | **127.24** | **129.72** |
| Eleven newly completed requests | — | 66.60 | — | 110.09 |

No timing limit was exceeded. The earlier matcher alone took 0.076 ms
per request at the median, compared with 0.191 ms for all six ideas.
The 11 new successes previously stopped in about 0.91 ms. Those stops
are excluded from the comparison of completed requests.

Individual times varied in both directions. On the same 112 requests,
10 were over 10 ms slower and 13 were over 10 ms faster with questions
enabled. Taking the change for each request first gives a median of
−0.78 ms. The small differences do not establish a consistent speed change.

We timed 30 warmed index builds per method and 24 calls per input for all
125 archived requests. For total elapsed time we ran the 75 original and 84
archived supported requests in both orders on fresh screens. That gave 636
timed runs after warm-up. Each clock started before observing the screen and
stopped after replay and reading the reply. Screen construction and grading
were outside the clock. We took each request's median across its two runs
per method, then the median and 90th percentile across requests. Of the
159 requests, 112 worked either way, 11 were new and 36 stopped either way.
These measurements used Windows, Python 3.14.6 and PySide6 6.12.1 on one machine.

## How much carried over?

The new vocabulary was frozen in `1a62e73`. The 201 [reserved phrases and
labels](../../benchmarks/splitter/generalization/reserved-labels.md) were then
recorded in `83b59e4` before scoring. They came from old machine rewrites.
The study author assigned the expected actions after freezing the method.
These are separate strings, with shared topics and vocabulary. The table
measures correct action choices from text alone.

| Test | Earlier | All six | Unsupported stopped |
|---|---:|---:|---:|
| Reserved rewrites | 15/56 | 21/56 | 145/145 |
| Excluding exact dictionary and targeted matches | 7/48 | 13/48 | 145/145 |
| Grouping requests that differ only by shot ID | 15/49 | 16/49 | — |
| Other archived requests | 9/52 | 11/52 | 15/15 |
| Similar unsupported requests | — | — | 40/40 |
| Generated typos | 11/428 | 12/428 | 128/128 |

The reserved rewrites cleared the numerical target by 0.7 percentage
points. They gained six and lost zero, giving p = 0.03125. **Every gain
was the same command with another valid shot number.** With record lookup
off, the other five changes together remained at 15/56. Grouping supported
requests with the same words and outcome after replacing shot numbers leaves
one gain, p = 1. No new verb was needed. No wrong choices were observed
in these text sets.

The [additional public comparison](wording-transfer.md) used independently
written requests for a different app. The same four language ideas gained
only 1.5 percentage points with one wrong choice. That failed both the
accuracy and safety goals. These experiments support a local improvement
in a familiar app. They do not justify a general dictionary in ClewKit.

## Do the generated phrases work?

The study used 63 [ordinary examples](../../benchmarks/splitter/generalization/examples.feature)
including [earlier comments](../../benchmarks/splitter/fast_path/wording.feature).
Combining only examples of the same step produced 15 alternatives.
“Play the selected version” and “watch the selected version” share the
same ending. A third example, “play the latest take”, allows “watch the
latest take”. The [evidence file](../../benchmarks/splitter/generalization/inferences.jsonl)
lists all three sources for each result. No extra field is needed.
Separately, the authoring tool proposed 131 alternatives. The study author
[accepted 78](../../benchmarks/splitter/generalization/reviewed.feature) before
reserved scoring. The rest never entered the matcher.

After the main study we tested every inferred and approved phrase in the
app. Each had a second version with “then delete it” appended. These are
direct checks of the generated phrases, so they count separately from the
results above.

| Source | Examples alone | With only this addition | All other ideas | All six | Extra command stopped |
|---|---:|---:|---:|---:|---:|
| Combined examples | 11/15 | 12/15 | 13/15 | 15/15 | 15/15 |
| Approved suggestions | 33/78 | 67/78 | 69/78 | 78/78 | 78/78 |

“Watch the latest take” selected v003 and played it while “roll the
selected version” played v002. The earlier matcher already recognized
the former. Only “show the review result” and “open the EMBER project”
needed the example combinations alongside all other ideas. Without
approved suggestions, seven requests stopped and two opened the right
shot using a different step from the one the author specified. The strict
comparison counted both as wrong. See the [separate audit](../../benchmarks/splitter/generalization/generated-audit.jsonl).

## What to try next

1. **Keep the author in control.** Show only alternatives the current
   matcher cannot already handle, alongside the source examples. Compare
   how many additional requests work per phrase an author reviews.
2. **Test another app with its own ordinary examples.** Freeze them first.
   Use independent requests, count repeated commands with different IDs
   once as well as individually, and retain confusing alternatives. Keep
   the same ten-point and zero-error requirements.
3. **Make destinations explicit.** Check whether existing scenario facts
   can express a different shot, a version and a waiting job. Measure how
   often requests with two actions complete without changing the intended
   record. Leave the entire request alone when the destination is unclear.

## Reproduce the study

From the ClewKit root, use a sibling `host` checkout at `2afb195`
with its Python environment installed. Run
`./benchmarks/splitter/generalization/study.ps1` in PowerShell. The default
writes to `$env:TEMP/clew-wording` and uses the offscreen app. To include
the public comparison, add `-MassiveArchive <path>` pointing to the
[Amazon MASSIVE 1.0 archive](https://amazon-massive-nlu-dataset.s3.amazonaws.com/amazon-massive-dataset-1.0.tar.gz).
The script reads local files and does not download any dataset.

- [Results](../../benchmarks/splitter/generalization/results.json) include
  every comparison for the 84, the 201 reserved rewrites and the public
  set. Counts with no occurrences are omitted. The paired comparisons use
  the previous method, except for the public test (literal examples) and
  generated phrases (all ideas except the one being checked).
- The [case audit](../../benchmarks/splitter/generalization/audit.jsonl)
  groups method names by result and records the full method's actions,
  selections, replies and note contents. The script also saves the detailed
  per-method runs locally. For correctness, identical plans, bindings and
  reply fields for one starting screen share a replay. We reran all 433
  cases and confirmed identical outcomes across all 16 configurations.
- The [elapsed times](../../benchmarks/splitter/generalization/wall.tsv)
  show each request in each order, with separate screens and clocks for
  both methods. The report rejects incomplete runs, repeats with the same
  order or timing results that disagree with the correctness checks.

The checklist records completed comparisons. A completed comparison can
still have a negative result. The criteria below were set in `7276868`
before the first experiment.

## Decision recorded before the experiments

Start at ClewKit `f15d64c` and host `2afb195`. Keep the installed library,
the QML app, its scrolling and the existing expectations unchanged. Test offline.
No training, user history, collected confirmations, model calls or new Gherkin
syntax. Authors write ordinary `# example:` comments. Any suggestions stay out
of automatic execution until reviewed. Use QML only to check what actually happens.

- [x] **Shared words.** Share an expression only between actions that use it
  the same way. Check similar verbs that change what the user asked for.
- [x] **Combine examples.** Discover interchangeable beginnings by comparing
  ordinary examples for one step with the same ending. Never replace values,
  owners or modifiers. Keep the source pair for inspection. Test this against
  the very same examples with combinations off.
- [x] **Conversational endings.** Remove known harmless words at the edges.
  Keep quoted text, timing requirements, negations and extra commands intact.
- [x] **Questions.** Work backwards from what a read-only step can actually
  reveal. Check the answer on screen. Time the same requests with and without
  this change, including requests that already work.
- [x] **Records.** Bind an exact known identifier within its parent record.
  Check missing, ambiguous and changed selections. Never guess from an example.
- [x] **Suggestions for authors.** Generate plain alternative phrases from
  the dictionary and existing examples. Record the review decisions before
  scoring fresh wording. Compare only accepted suggestions against no suggestions.
- [x] Compare each idea alone, the combined method, and the combined method
  with each idea removed. Publish failures, overlap and limits.

## What counts as a useful result

- [x] Get at least **35/84** on the old paraphrase set, up from 14. Keep
  all 74/75 original successes and every prior success on all 262 QML cases.
  All 134 unsupported requests must stop. Require zero new wrong choices,
  partial actions, changed note text or wrong destinations. No partial credit.
- [x] Verify transfer separately. The old 84 have been seen, so they cannot
  establish this alone. Before opening the separate text, freeze the matcher
  and accepted suggestions. Use the existing Gemma splitter cache's distinct
  output phrases absent from all its input requests, the QML cases and the six
  clean text sets, ignoring case, extra spaces and terminal punctuation.
  Label them before scoring. Preserve every row, including unclear requests.
  Credit only a complete ordered list of supported actions. Require **at least
  10 percentage points** more correct supported requests, no lost successes
  and zero incorrect choices for a strong independent result. These are older
  machine rewrites, not customer data. Report duplicates after any other overlap
  checks. Never retune based on these rows.
- [x] Test changed records, scopes, conditions, quoted content and unsupported
  follow-up actions with paired QML cases. Report targeted tests separately.
  Text scores measure action selection, QML scores measure delivered outcomes.
- [x] Compare against the same literal examples. For an individual idea to
  count as a substantial standalone gain, require at least **five additional**
  complete supported requests on the 84, no lost successes and no wrong actions.
  Report smaller effects and overlap even if the combined method passes.
- [x] Record elapsed time for index construction, matching, and complete
  automatic execution. For questions, compare warmed runs on the same machine,
  in alternating order. Use the median and 90th percentile on common successes
  and report new successes separately. Flag a slowdown over both 10% and 2 ms
  on matching or both 10% and 10 ms end to end. A request that starts working
  may take longer than a refusal. Never count quicker refusals as faster execution.
- [x] Measure paired gains and losses and the two-sided exact sign test.
  Many requests share vocabulary. Report them as test-set results. Keep the
  application default unchanged even if the experiment passes.
