# One AI call for multiple matching decisions

**Keep `classic` as the default for existing automatic workflows.** For
hosts that review proposals already, `batched` is worth choosing when
avoiding a wrong action matters more than finishing every request.
In host, `batched` returned six
fewer wrong results and left eight more requests unresolved. That cost
two completions. It used 69% fewer AI calls and took 55% less time.
Most of the savings came from declining unsupported requests sooner.
Requests both modes completed took about the same time.

The reported “get its latest version” request worked after review.
All tests used the existing Gherkin examples unchanged.
[Configure the session or a single MCP call](../planning.md#choose-matching-over-mcp).

## What changed

- `classic` keeps the original splitter and separate AI calls to break ties.
- `batched` uses the local splitter, keeps confident matches and asks the
  judge once about unresolved choices. The full request gives the judge
  context even when only one clause is uncertain.
- `ai` includes even confident choices in that one call. A missing candidate,
  a blocked step or an invalid record can still leave the request uncovered.
- An invalid answer or a rejection stops the whole proposed route. The
  matcher makes no second attempt. A later gap fill is a separate operation.
- Similar wording can describe a different action. ClewKit holds guesses
  for review, even in a session that normally runs plans automatically.

## Full QML replay

The same 232 supported and 201 unsupported requests ran in both modes.
The [paired results](../../benchmarks/splitter/generalization/batch-audit.tsv)
use the case names from the [frozen request set](../../tests/fixtures/text_requests/requests.tsv).
A completion required the requested result in the host, including the
selected records, any data changes and requested answer. We also kept
the earlier test's score for the exact sequence of actions.

| Outcome | Classic | Batched |
|---|---:|---:|
| Correct result | 209/232 | 207/232 |
| Wrong result on a supported request | 7 | 1 |
| Supported request left unresolved | 16 | 24 |
| Passed the original action sequence test | 205/232 | 206/232 |
| Unsupported request with a proposed action | 103/201 | 56/201 |
| Unsupported request stopped without a suggestion | 98/201 | 145/201 |
| Total AI calls | 211 | 66 |
| AI calls for splitting | 188 | 0 |
| AI calls for judging | 23 | 66 |
| Most AI calls on one request | 2 | 1 |

Both retained all 200 successes from the [earlier local test](delegated-requests.md).
The classic run here had an AI splitter available. Batched needed review
for seven successes and its one wrong result. The benchmark immediately
approved complete plans on isolated **supported** cases to see what they did.
The harness withheld every unsupported request from the driver in both modes.
All 56 incorrect batched suggestions for unsupported requests also
carried `requires_review`. For example, the model could suggest playing the
selected version when asked to delete it.

### Why the two scores differ

The original test counted some requests as failures when ClewKit skipped
a step that was already done. We replayed every failure with a skipped step
and checked the screen. The table of individual results keeps both
`grade` (original test) and `outcome` (after these checks).

- Classic showed the correct shot list twice without reselecting the
  current project. It also updated two task statuses without selecting
  the same task twice. These four results passed the screen checks.
- Batched selected the requested task, which was already pending review.
  From a second starting state with the task in progress, it selected
  the same task and changed its status to pending review.
- One other classic plan skipped a step **and** left the wrong task
  status. It remains a failure. The new check keeps every error for a
  wrong answer, record, status or extra action.

## Elapsed time

Each timer starts with observing a fresh screen and stops after reading the
answer or returning an unresolved proposal. It includes planning, any model
calls and QML execution. It excludes loading the app and scenario library,
preparing test data and the time a person would spend reading a proposal.
The harness alternated which mode ran first. The model was already loaded.
All three runs gave the same proposals, outcomes and call counts for
every request. The [timing table](../../benchmarks/splitter/generalization/batch-audit.tsv)
has one row per request. The `_ms`, `_ms_2` and `_ms_3` columns hold the
three runs in order.

| Time for 433 requests | Classic | Batched |
|---|---:|---:|
| First run | 94.85 s | 42.63 s |
| Second run | 93.21 s | 41.64 s |
| Third run | 91.64 s | 41.28 s |
| Average | 93.24 s | 41.85 s |

Across the three runs, the median was 59.2 ms for classic and 21.9 ms
for batched. Restricting the comparison to the same 204 successes gave
30.0 ms and 30.3 ms. Other software was active on the test machine.
Small differences may be noise. The first run is broken down below.

| Measurement | Classic | Batched |
|---|---:|---:|
| Total for all 433 requests | 94.85 s | 42.63 s |
| Total for the 232 supported requests | 27.96 s | 19.53 s |
| Total for the 201 unsupported requests | 66.89 s | 23.10 s |
| Median for all 433 requests | 57.66 ms | 21.65 ms |
| Median for supported requests | 32.22 ms | 28.41 ms |
| Median for unsupported requests | 367.97 ms | 4.78 ms |
| Median for the 204 requests both completed | 30.23 ms | 30.44 ms |
| Median when both modes called AI (61 requests) | 445.16 ms | 375.95 ms |
| 90th percentile for all 433 requests | 519.76 ms | 424.08 ms |

Unsupported requests accounted for 84% of the time saved. On the
32 earlier misses, classic completed nine and batched completed seven.
All 24 unresolved batched requests stopped before asking the model.
On the frozen screens, 17 lacked choices for at least one part of the
request. Seven had possible steps but failed the checks needed to make
a complete plan.

**What a person would wait for.** The 232 supported requests saved 8.43 s
of software time. If classic normally runs automatically, the eight
batched reviews would use up that saving at about 1.05 s per review.
We did not measure how long people took to approve, correct a mistake
or finish a request the planner declined.

- **Only batched completed** sending the current shot for review, inspecting
  a failed job and selecting a named task for review.
- **Only classic completed** two requests to see the current project's shots,
  two to simulate a failing review job and one to hand the selected task
  over for review.
- **Batched gave one wrong answer.** It returned “yes” when asked why
  a review job failed. The judge had a choice between checking job status
  and inspecting a failed job. Neither option supplies a cause. The host
  and the test also lack a duration answer for “how long the shot runs.”
  The original 232 include three cause questions and one duration question.
  These four need work beyond matching.

The first, looser version offered phrases with almost no wording in
common. In a separate planning-only run it used 201 calls versus 211 for
classic, took 78.2 s versus 58.2 s and made 135 unsupported suggestions
versus 103. That version was discarded. The current filter compares sets
of three-character sequences and requires a cosine similarity of at least
0.6. The filter rejects a guess if the closest example merely adds or removes
words. That catches some negations and conditions such as “tomorrow”. We used
this replay during development, so these figures measure regression coverage.

## The reported request

We tried “Open any shot and get its latest version” and the same request
with “a shot”. Each ran three times with no project selected, with ORBIT
selected and with EMBER selected. Classic left all 18 requests unresolved
in a median of 0.96 ms.
Batched returned the right route for all 18, with a median of 570 ms through
execution after immediate approval. The host chose a real shot and opened
its latest version. Both modes stopped all 18 corresponding requests that
said “delete” in place of “get”. This tests two wordings repeatedly.
It does not count as 18 independent improvements.

We also tried the per-request `ai` override once on each wording and
starting screen. It completed all six requests with one model call each
(median 652 ms) and stopped all six deletion requests without a model call.

## Did the model pick a better match?

We replayed all 66 requests that asked the batch judge. This time a test
plugin took the first option for each question without calling a model.
**All 66 produced the same proposals and results**, including the wrong
answer and all 56 incorrect suggestions. The median for these requests
fell from 382 ms to 4.6 ms. Together they took 26.85 s with the model
and 1.48 s without it. This separate run kept the same review checks.
The first-option test exists only in the benchmark.

Each of the 66 real requests had only one uncertain decision. Of these,
49 asked whether to accept a single option, 15 offered two options and
two offered three. The overall speed gain came largely from avoiding
the model calls for splitting. The test below measures the additional
benefit when several decisions really do come up together.

## What if many choices tie?

This separate test times only a planner given the already split actions.
The two targets for each action are equally acceptable. It tests the cost
of asking the model with real requests and verifies the order of the actions.
Each timing is the median of seven runs. The original default caps judging
at three calls, so on six ties it only asks about the first three.

| Ties | Classic calls | Batched calls | Classic | Batched |
|---:|---:|---:|---:|---:|
| 1 | 1 | 1 | 293 ms | 264 ms |
| 2 | 2 | 1 | 557 ms | 281 ms |
| 3 | 3 | 1 | 937 ms | 344 ms |
| 6 | 3 | 1 | 927 ms | 447 ms |

## Can the judge reject bad options?

We wrote twelve text questions where we knew which action was correct.
Six required declining every choice. For example, “close the selected
file” offered rename and delete. No driver or real files were involved.

The local model struggled to decline. We tried a shorter prompt that
lists the choices as “one”, “two” and so on, with “none” as an explicit
option. This experiment changed the prompt as well as the labels.
It asks about each action separately and leaves out the full request.

| Decisions scored | Shipped prompt | Experimental prompt |
|---|---:|---:|
| Correct when asked one at a time | 4/12 | 11/12 |
| Correct refusals within those twelve | 0/6 | 5/6 |
| Correct when asked three at a time | 3/12 | 9/12 |

These small examples helped choose an experimental prompt. On the
frozen QML screens that prompt rejected 16 of the 56 bad suggestions
but also lost a good shot list match. With the `ai` override it missed
both versions of the reported shot request from the selected project.
We kept the original prompt. A change should retain context, pass these
cases and improve results on new requests before it ships.

## Unfamiliar wording outside QML

The separate Amazon MASSIVE check used the same 51 examples for 11
home display actions. It scored only the action name in English text.
It did not check details such as a time or location, or run any devices.
Neither mode used an AI splitter. The baseline was the existing local
matcher without a judge.

| Outcome | Local only | Batched |
|---|---:|---:|
| Correct action on supported requests | 13/1,050 | 62/1,050 |
| Wrong action on supported requests | 0 | 1 |
| Supported requests left unresolved | 1,037 | 987 |
| Suggestions for unsupported requests | 0/1,924 | 13/1,924 |
| AI calls | 0 | 63 |

The 13 local successes stayed local. All 63 new suggestions needed review.
Of those, 49 were right, one picked the wrong supported action and 13
should have stopped. At 5.9% correct, this still misses most unfamiliar
wording. The matcher never asked the judge about the 987 unresolved
requests. In a separate check of the choices sent to the judge, the
expected action appeared for only 49 of the original 1,037 misses.
All 63 calls had just one option. Taking the first option reproduced
the same results across all 2,974 requests. The gains came from finding
more possible matches. A better judge could decline more bad suggestions.

With the experimental word labels at the same search setting, the judge
turned down all 14 wrong suggestions and lost four correct matches.
It matched 58 of 1,050 actions. Changing how the model answers matters
for mistakes, but it did not address the missing choices.

### What happens if we widen the search?

We varied the minimum similarity in a separate offline test. Each row
counts what the judge would see, before any model decision or action.
The first column of counts excludes the 13 local successes.

| Minimum similarity | Correct action offered for an earlier miss | Only wrong actions offered for a supported request | Unsupported requests sent to the judge |
|---:|---:|---:|---:|
| 0.7 | 10 | 0 | 0 |
| 0.6 (current) | 49 | 1 | 13 |
| 0.5 | 130 | 13 | 46 |
| 0.4 | 304 | 24 | 150 |
| 0.3 | 458 | 44 | 422 |

Moving from 0.6 to 0.4 exposed 255 more correct actions, alongside 137
more unsupported requests. These counts show how much work a reliable
judge could do. They do not establish that it would make the right choices.

We also tried every combination of offered choices on the 32 earlier
QML misses, using the frozen screens and checking the planned steps and
answer fields. The limit was seven correct plans at 0.6 and nine at 0.4.
The extra two requests asked to see the project's shots and to hand
over a task for review. Lowering the minimum to 0.2 still produced
only nine. At 0.4 the judge would have to consider 109 unsupported
requests instead of 58. A wider search alone would do little for QML.

## What to improve next

First, improve which choices reach the model. The current search stops
before judging all 24 unresolved QML requests and 987 MASSIVE requests.
Separate a missing choice from a wrong decision by checking whether
the requested action was available to the model. Test any broader search
against requests with different actions, owners and conditions. The
current judge accepted 56 unsupported QML suggestions, so keep review
in place even when the judge agrees with an approximate match.

## Reproduce the measurements

The runtime versions were ClewKit `d906f94`, host `f5081ce` and the local
`gemma3:latest` model `a2af6cc3eb7f` on a machine with an RTX 3090.
Model calls used temperature zero. Timing varies with the model and machine.

From the ClewKit root, use Python with the host dependencies installed.
Set `PYTHONPATH` to include ClewKit's `src`, the host's `src` and its
`benchmarks` directory. Set `CLEW_HOST_ROOT` to that host checkout,
`QT_QPA_PLATFORM=offscreen` and `QT_QUICK_BACKEND=software`.
Use a fresh output path each time. Append
`--url http://127.0.0.1:11434 --model gemma3:latest` to each AI run.

1. Run `python -m benchmarks.splitter.generalization.batched paired.jsonl --table paired.tsv`.
   For the two additional runs use new filenames and add `--repeat 2`.
2. Run `python -m benchmarks.splitter.generalization.batched choice.jsonl --delegated --repeat 3`.
3. Run `python -m benchmarks.splitter.generalization.ties ties.jsonl`.
4. Run `python -m benchmarks.splitter.delegation.display massive.tar.gz display.jsonl`
   once without the model arguments for the local baseline and once with
   them and a different output file for batched matching. This needs the
   original MASSIVE 1.0 archive. The script checks its digest.
5. Run `python -m benchmarks.splitter.generalization.first_choice paired.jsonl first.jsonl`
   without a model. Add `--massive massive.tar.gz --display display-batch.jsonl`
   to compare with the batched display run as well. Include `--coverage` to
   repeat the search with all five similarity settings.
6. Run `python -m benchmarks.splitter.generalization.judge_choices` with the
   model arguments to compare the two prompts on twelve text questions.
   Add `--massive massive.tar.gz` to test the experimental prompt on the
   display requests at the same 0.6 setting.
