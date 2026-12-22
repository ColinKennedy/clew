# Can classic keep its automatic completions with fewer AI calls?

Yes on the 433 host requests. **The hybrid kept every one of classic's
209 automatic successes.** We checked the actions, selected records and
answers for each one. Of the nine successes that previously needed AI,
seven now run locally. The other two still need classic's splitter and
judge. Overall, the hybrid made 94% fewer AI calls and cut the total
request time by 75%. It did not increase the number of automatic successes.

These are benchmark planners only. The installed matching modes, MCP
settings, Gherkin examples and host code are unchanged.

## Results on the same screens

| Result | Classic | Batched | Filter | Guarded | Hybrid |
|---|---:|---:|---:|---:|---:|
| Correct automatically, out of 232 | 209 | 200 | 209 | 209 | 209 |
| Correct after review | 0 | 7 | 0 | 0 | 0 |
| Wrong on a supported request | 7 | 1 | 2 | 0 | 0 |
| Supported requests left unfinished | 16 | 24 | 21 | 23 | 23 |
| Unsupported suggestions, out of 201 | 103 | 56 | 22 | 17 | 14 |
| AI calls to split text | 188 | 0 | 33 | 33 | 7 |
| AI calls to judge alternatives | 23 | 66 | 6 | 6 | 6 |
| Total AI calls | 211 | 66 | 39 | 39 | 13 |

The seven wrong results became seven unfinished requests. One example
is asking why a job failed. Classic could launch a new simulated failure.
The guarded and hybrid planners leave that question open. The host still
needs a way to provide the cause.

**The harness held back every unsupported proposal.** It counts a partial
suggestion as a mistake too. The hybrid can still propose playing just
one version when asked to play every version, or sending a task for
review when asked to mark it done. Batched marked all its unsupported
suggestions for review. The hybrid inherits classic's automatic behavior.
An automatic the host should take this risk seriously.

See the individual requests in the [classic and batched results](../../benchmarks/splitter/generalization/batch-audit.tsv)
and [three experimental runs](../../benchmarks/splitter/generalization/selective-audit.tsv).
The original comparison explains [why a step already done can count](batched-matching.md#why-the-two-scores-differ).
The current tracker distinguishes a verified result from a user skip.
We replayed the seven affected cases with both planners to check the first
filter run. Six successes were verified, with the same proposals, actions,
selected records and answers. We kept the original times.

## What changed

1. **Filter.** Keep classic's local result, including any deliberate refusal.
   Only consider another route if classic would have asked its splitter.
   Look for two meaningful terms from a ranked step and similar wording
   in the app's own examples. A pair such as “review note” after an
   unfamiliar command can just name the object. If there is too little
   evidence, return the entire request to the host unresolved.
2. **Guarded.** Also recognize requests that keep the opening word and
   rearrange familiar search terms. If the closest authored examples
   only describe looking, block a proposed action. This prevented both
   remaining job inspection errors.
3. **Hybrid.** Strip familiar polite openings and endings, then use the
   local splitter from batched mode. Give the resulting parts to classic's
   ranker. If it needs a judge anywhere, let the original classic process
   see the complete request. Discard any plan with a missing part.

The filter reuses ClewKit's word search and the short sequences of three
characters that batched matching compares. A similarity of 0.4 can justify
trying classic. The look-only check uses the existing 0.6 threshold. A
match at either threshold alone cannot authorize an action. No new
negative word list, training data or author syntax is required.

Two alternatives failed. Asking the judge about locally split text lost
“Show all the shots for this project, please”. The judge chose the project
without showing its shots. A first hybrid also retried requests that
classic had explicitly declined, including “Play this version, actually
stop.” The final version checks whether classic would have called the
splitter and keeps a refusal intact.

## Wall time

| Measurement | Classic | Guarded | Hybrid |
|---|---:|---:|---:|
| Total for 433 requests | 94.85 s | 32.90 s | 23.61 s |
| Total for 232 supported requests | 27.96 s | 22.13 s | 18.97 s |
| Total for 201 unsupported requests | 66.89 s | 10.77 s | 4.64 s |
| Median across 433 requests | 57.66 ms | 17.75 ms | 14.46 ms |
| Median for the 209 shared successes | 31.36 ms | 34.08 ms | 31.74 ms |
| Median for the nine successes that needed AI in classic | 457.01 ms | 421.97 ms | 33.87 ms |

For those nine requests, the total fell from 5.17 to 2.53 seconds.
Seven finished in 25–38 ms locally. The two close calls still took
0.88 and 1.43 seconds, much like classic. The first asked for the shots
in a project and the second selected a task and put it in progress.

These are sums and medians of individual request times from observing
the screen through the answer or refusal. They include the model and UI
work and exclude setup, app startup and human reading time. Classic and
batched use the first [earlier run](batched-matching.md#elapsed-time).
Each candidate ran once with the same model and host revision.
Other work overlapped portions of the runs. Treat small timing differences
as noise. Unsupported requests accounted for 87% of the time saved.
The 209 successes took 20.09 seconds in classic and 18.88 in the hybrid.
Their median barely changed.

## Other wording

The 433 requests helped develop the filter. The following checks use
different requests and measure different things.

| Archived rewrites | Classic | Filter | Guarded | Hybrid |
|---|---:|---:|---:|---:|
| Expected action name, out of 56 | 28 | 23 | 25 | 25 |
| Wrong action name | 23 | 13 | 12 | 12 |
| Suggestions on unsupported requests, out of 145 | 83 | 44 | 37 | 37 |
| AI calls requested | 175 | 69 | 72 | 13 |

Reordered words restored two playback requests. For the other three
differences we checked the actual QML screen. Classic proposed the frame
range step for sh0010, sh0100 and sh0050, yet kept sh0040 selected and
returned no answer. The hybrid declined all three. The rest of this table
checks action names only. Identical prompts shared model replies within
each request.

| Amazon MASSIVE English text | Local only | Batched | Guarded | Hybrid |
|---|---:|---:|---:|---:|
| Right action, out of 1,050 | 13 | 62 | 33 | 28 |
| Wrong action on a supported request | 0 | 1 | 1 | 1 |
| Suggestions on unsupported requests, out of 1,924 | 0 | 13 | 1 | 1 |
| AI calls | 0 | 63 | 23 | 0 |

This [second vocabulary](batched-matching.md#unfamiliar-wording-outside-qml)
checks action names without running devices or checking their arguments.
The original local and batched configurations have no AI splitter.
The hybrid never reached a tie here. Its 28 correct actions still leave
most unfamiliar wording unsolved. In six cases where guarded got the
action right, the local splitter produced an incomplete plan. One other
request for a single action produced four playback steps. A useful next
experiment would send incomplete or unexpectedly long plans back to
classic and check the extra calls and errors on fresh wording.

## When the user asks the app to choose

A separate experiment tried batched matching only after an unresolved
request with an explicit choice in the first part. It kept the review
requirement. “Open any shot and get its latest version” and the version
with “a shot” succeeded **after review** from all three starting screens,
with a median of 545 ms and one judge call each. All six corresponding
requests to delete the version stopped without a call. These 12 checks
are separate from the 433. Neither this result nor the 209 automatic
successes justifies treating a guess as authorization to act.

## Reproduce

Use the [QML and model setup](batched-matching.md#reproduce-the-measurements)
with ClewKit based on `74b3113` and host `f5081ce`. Include ClewKit's
`tests` directory in `PYTHONPATH` for the saved screens. Use fresh paths
and append `--url http://127.0.0.1:11434 --model gemma3:latest` to live runs.

1. Run `python -m benchmarks.splitter.generalization.selective_run filter.jsonl --variant filter`.
   Repeat for `guarded` and `hybrid`, changing the filename too.
2. Run `python -m benchmarks.splitter.generalization.selective_run audit.tsv --compare filter.jsonl guarded.jsonl hybrid.jsonl`
   without model arguments.
3. Run `python -m benchmarks.splitter.generalization.selective_rewrites rewrites.jsonl`.
4. Run `python -m benchmarks.splitter.delegation.display massive.tar.gz display.jsonl --variant hybrid`.
   Repeat with `guarded` and a fresh output path.
5. Run `python -m benchmarks.splitter.generalization.selective_run choice.jsonl --variant delegated --delegated`.
6. Run `uv run pytest tests/test_selective_matching.py` for the offline regression checks.
