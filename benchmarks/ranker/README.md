# Deterministic host ranker experiments

## Baseline

The 11 host replay cases supply 22 step intents from their authored action
or look text. The matching index has 43 documents. Retrieval uses BM25 and
local BAAI/bge-small-en-v1.5 vectors. No judge, itemizer or gap filler runs.
All 968 plans (88 settings including repeated baselines, 11 cases each)
matched the previous saved sweep on routes, grades, gap counts and missing facts.

At default weights, 9/11 routes match exactly and mean route match is 93.94%.
The two extra gap markers are predicted job waits in check_job and
inspect_failed_job. There are no other guidance gaps. One step requires
personal input in update_task. All 11 routes match after omitting wait markers.
Keep raw grading unchanged across experiments.

The earlier UI operation cost trial changed five scores and zero routes across
the eleven cases with combined costs of 2 for show, 3 for hide, 2 for collapse
and 0.5 for expand. The four individual overrides also gave zero route gains.
Reject this change. The sample has little coverage of hiding and expanding.

## Acceptance criteria

For parallel evaluation, require identical ordered reports and lower elapsed
time including worker startup. For ranking changes, require higher mean route
match without losing exact routes, required input or expected waits, and check
median planning latency against the unchanged planner. A tie in quality fails.
Treat these authored examples as a regression check. A gain on them would
still need validation on independent requests before changing the defaults.

## Process parallelism

With the sibling host checkout and a populated offline embedding cache,
run these commands in PowerShell from this worktree.

```powershell
$env:PYTHONPATH = "$PWD/src"
../host/.venv/Scripts/python.exe -m benchmarks.ranker.parallel ../host/scenarios ../host/.local/runtime-ranker-retest/index .venv/parallel.json
```

Windows, Python 3.14.6, 968 plans per run. Cases and index were loaded and
the model warmed once. Each timed call includes query embedding, scoring,
grading, and any worker startup and shutdown. The order alternated by round.

| Workers | Round 1 | Round 2 | Round 3 | Median |
| --- | ---: | ---: | ---: | ---: |
| 1 | 11.668 s | 11.873 s | 11.977 s | 11.873 s |
| 4 | 5.341 s | 5.213 s | 5.302 s | 5.302 s |

All six reports were identical including ordering and per-case details.
Four processes gave 2.24× throughput. Enable this via `jobs=4` for large
sweeps. Keep serial execution as the default for smaller workloads. The
earlier candidate-level threading experiment took 65 ms versus 24 ms for
483 checks, so individual plans continue to run sequentially.

## Ranking trials

Use the same environment and run
`../host/.venv/Scripts/python.exe -m benchmarks.ranker.quality ../host ../host/.local/runtime-ranker-retest/index .venv/quality.json`.
The benchmark runs the planner in the selected checkout. Each candidate was
tried alone in a disposable copy. No trial changed the default ranking.
Times cover 36 decisions with a ready planner and precomputed query vectors,
two runs of nine timed batches each. Compare medians. Small differences may
be timing noise. The full sweep times above include more work.

| Baseline sample | Exact | Mean route match |
| --- | ---: | ---: |
| Authored replay cases | 9/11 | 93.94% |
| Separately written requests | 2/2 | 100% |
| Held-out request | 1/1 | 100% |
| Individual steps from recorded screens | 19/22 | 88.64% |

The last group reuses the replay scenarios and their actual preceding steps.
It is a diagnostic, not independent validation. The baseline median is
311.28 ms per batch. All three individual-step misses were first steps.

### Selection continuity — rejected

Count each change between known concrete selections of the same kind as one
extra UI operation. Ignore wildcards and unbound slots. No winning score or
route changed across 36 decisions. Median 316.30 ms. This sample provides
no evidence of an accuracy gain.

### Prerequisite readiness — rejected

Replace the count of missing ordinary prerequisites with the fraction
missing for each step and scale any curated fill cost by that fraction.
Keep the existing charge for job completion and add no new penalty.
Zero winning scores or routes changed in 36 decisions. Median 316.67 ms.
The test did not establish a benefit for partial readiness.

### Chunk continuity — rejected

Keep the existing continuity score of 1 for consecutive steps in the same
chunk or in an unchunked scenario. Lower it to 0.75 for consecutive steps
outside a shared chunk. Retain 0.5 for later nonconsecutive steps. This
changed two scores in open_shot, one full plan and one recorded step, with
zero route changes. Median 313.97 ms.

| Trial | Median per 36 decisions | Exact route gains | Mean route match change |
| --- | ---: | ---: | ---: |
| Original ranker | 311.28 ms | — | — |
| Selection continuity | 316.30 ms | 0 | 0 pp |
| Prerequisite readiness | 316.67 ms | 0 | 0 pp |
| Chunk continuity | 313.97 ms | 0 | 0 pp |

All trials preserved the original planned waits and personal interactions.
There is no accuracy evidence to justify changing runtime ranking. The
three recorded first-step misses are a project choice, a version-opening
step that also returned a status check, and a task choice. Tests with
competing initial steps are the most useful next addition to this sample.

## Optional categories

The later opt-in implementations expose independent normalized scores. The
trials above concerned refinements to existing scores, so those timing data
do not measure the new categories. With four workers the unmodified defaults
reproduced all 968 saved results in 5.60 seconds. A separate run with all
eight categories evaluated 168 settings and 1,848 plans in 9.44 seconds.
The combined base weights still yielded 93.94% mean route match, two
predicted waits, no guidance gaps and one required user action. Each timing
is a single run. These configurations are intended for further host testing.
