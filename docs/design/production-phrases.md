# Matching requests from scenario examples

The figures here are the baseline for the
[later experiment with choices and references](delegated-requests.md).
That experiment keeps the same 182 phrases and starting screens.

**The installed ClewKit package completed 195 of 232 supported requests in
host. It started no actions on the 201 unsupported requests.** The
outcome of each request matched the [earlier prototype](unfamiliar-wording.md).

## What a host gets

Write a few ordinary `# example:` lines under a step. ClewKit builds the
phrase list when it loads the planner. It checks the whole request before
starting an action. For example, “roll the selected version” can use a play
step. Adding “then delete it” leaves the whole request unhandled locally.

A host checks real IDs and owns any data it displays. The
[tutorial](../planning.md#write-alternative-phrases) shows the complete
lookup for a shot. The host also checks the parent project or shot, resolves
the newest version, and reads replies from the selected row. A note keeps
the text inside quotation marks, including words such as “and” or “then”.
The tracker pauses if the user switches the record before an action runs.

The local check needs no model, examples from other users or regular
expressions from authors. Applications with no request examples keep their
previous behavior. Applications with an itemizer can still ask it to plan
a request outside the current scope. This test measured the local route
with the model and automatic gap filling off. The counts below describe
what that route can do on its own.

## What was verified

The [replay](../../benchmarks/splitter/generalization/production.py) loads
the app's actual scenarios and calls `Planner.plan_request`. The returned
plan goes directly to `PlanTracker` and the QML driver. Each request starts
on a fresh screen. The checks cover the steps actually executed, the
selected records, note text and destination, task and job changes, and
requested answers. A refusal must leave the starting data and screen
unchanged.

| Requests | Completed | Supported but left unanswered | Unsupported stopped |
|---|---:|---:|---:|
| Earlier test cases | 126 of 128 | 2 | 134 of 134 |
| Archived alternative wording | 49 of 84 | 35 | 41 of 41 |
| Targeted checks | 20 of 20 | 0 | 26 of 26 |
| **Total** | **195 of 232** | **37** | **201 of 201** |

The original 75 supported requests are included in the first row. Of those,
74 completed. Across all groups, 193 requests followed every expected step
and two skipped a step after confirming its result was already true.

For the 195 completions, median time to observe the screen and plan was
**0.95 ms**. Median time through execution and reading the result was
**27.1 ms**. The latter includes QML work and excludes starting the app and
loading the library. For just the original 74 completions the corresponding
medians were 1.01 ms and 35.9 ms. These are timings from one offline run
on a development machine. They do not establish a speedup over another run.

## Limits and next steps

The host has 182 alternative phrases across 19 steps. The requests were
known when those examples were written. This replay checks that the
implementation preserves behavior on those requests. It cannot predict
how often an unrelated application will understand a new user's first
request. The [separate public language test](wording-transfer.md) remains
a warning about relying on English synonyms alone.

- “Kick off a review for this shot” stopped. The test starts with a version
  selected, which changes the job's target in this app. The later experiment
  checks the same words both with and without a selected version.
- The frame walkthrough is specific to one shot. Asking for the frame range
  of sh0020 needs a walkthrough that can inspect the named shot and a check
  that the answer comes from that exact row.
- Questions about why a job failed need actual error details. The status
  alone cannot answer them. A new job may also need time to finish.
- Longer requests still fail when one part is unclear or uses a different
  owner. Keep checking the complete request before executing any part.
- To measure generalization, freeze the examples and run new independently
  written requests, including similar requests that must do nothing. Count
  unique wordings separately from changing just an ID.

## Repeating the check

From the ClewKit root, with the sibling `host` checkout and its Python
environment ready, run
`./benchmarks/splitter/generalization/study.ps1 -Production`.
The script writes `production.jsonl` under `$env:TEMP/clew-wording` and
checks every prior success. The
[recorded package run](../../benchmarks/splitter/generalization/production-audit.jsonl)
contains one entry per request. The original experimental scripts and
their frozen comparison data remain available separately.
