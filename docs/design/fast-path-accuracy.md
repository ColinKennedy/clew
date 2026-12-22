# Can ClewKit understand more requests safely?

The [follow-up comparison of six ideas](unfamiliar-wording.md) kept the
74 original successes. It also ran the 84 archived requests in the
reference app, completing 49 instead of 14. The new study includes
wall-clock timings and [an independent test](wording-transfer.md).

## What changed

**The experimental matcher completed 74 of 75 supported requests, up from 54.**
It kept every earlier success. Across all 262 QML cases it made no incorrect
automatic actions and stopped all 134 unsupported requests. The separate
wording test improved from 3/84 to 14/84. That clears the target set before
the run, but leaves 70 requests unrecognized.

**Keep the default planner unchanged.** The experiment tests how much it helps
to identify the action, the record it belongs to and any value the user supplies.
The English rules in [interpret.py](../../benchmarks/splitter/fast_path/interpret.py)
use regular expressions and know the demo's vocabulary. They run only in the
benchmark. They are absent from the installed package. Scenario authors can
continue to write [plain alternative phrases](../planning.md#write-alternative-phrases)
and placeholders. No change to host, its scrolling or its data was required.

| QML cases | Previous | New | Exact path | Already done | Unsupported stopped |
|---|---:|---:|---:|---:|---:|
| Original | 54/75 | **74/75** | 73 | 1 | 76/76 |
| Challenges | 11/11 | 11/11 | 11 | 0 | 16/16 |
| Reserved | 7/8 | 7/8 | 6 | 1 | 8/8 |
| Final | 6/6 | 6/6 | 6 | 0 | 6/6 |
| Previous pairs | 11/12 | 12/12 | 12 | 0 | 12/12 |
| **All previous cases** | **89/112** | **110/112** | **108** | **2** | **118/118** |
| New targeted pairs only | 1/16 | 16/16 | 16 | 0 | 16/16 |

The two verified skips were a task already pending review and a version
already selected. The [new pairs](../../benchmarks/splitter/fast_path/accuracy-pairs.feature)
were written during development. They test specific mistakes and stay out
of the 74/75 and 110/112 scores.

### Where the extra 20 successes came from

The original 75 gained four frame questions, three playback requests, three
requests to read notes, three to add notes and two to start review jobs.
One each came from choosing a project, finding a shot, opening a version,
reading its status and starting a task. There were no model calls.

| Change removed from the full experiment | Original /75 | All previous /112 | Separate wording /84 |
|---|---:|---:|---:|
| None | 74 | 110 | 14 |
| Questions, navigation, task wording and polite requests | 60 | 95 | 5 |
| Frame questions | 70 | 106 | 12 |
| Note destination and text rules | 71 | 107 | 14 |
| Previous shared phrases alone | 54 | 89 | 3 |

Each row removes one group while keeping the others, except for the previous
method. Some rules work together, so the differences cannot be added.

- **Read the right record.** “What are people saying about the newest version?”
  opens its notes. The checks distinguish the selected version from the newest
  one after the selection changes.
- **Answer the question asked.** The benchmark read 1001 and 1048 from the
  visible row. It returned 48 for a frame count and both numbers for a range.
  It checked the answer and displayed endpoints against the host's data.
  A frame rate request stopped. All 17 frame replies passed. These are
  benchmark outputs, with no new chat UI.
- **Check the write.** “Put a comment about the pacing on this version”
  wrote “the pacing” on the selected version. The test compared all 22 new notes
  to separately specified bodies and destinations and checked that no other
  notes changed. A quoted “then” stayed in the note. An unsupported extra
  command outside the quote stopped the whole request.

### Where it still fails

- **Original B11a** asks to put the task in progress “so I can start work”.
  The extra explanation prevented a full match. A future test should pair a
  harmless reason with a second action that must stop the whole request.
- **Reserved 15** asks for a shot review while a version is selected.
  The available action would submit the version. ClewKit should keep stopping
  unless the host can explicitly target the requested record.
- **Different wording** remains the largest gap. Of 66 supported single-action
  requests in the separate archive, the previous matcher got 2 and this one
  got 13. Each got only 1 of 18 longer requests. All 11 gains came from single
  actions. Wording for checking jobs, changing projects and playing previews
  often went unrecognized. The prototype also refuses identifiers outside the
  demo's small set of known records.

### How well the result carries over

These are text checks. Each matcher got the whole request without the expected
split or the starting screen. Every action had to match in order. One unsupported
clause required stopping the whole request. These checks measure action choices
only. They cannot verify data, execution or the destination of a write.

| Text set | Previous | New | Unsupported stopped | Wrong choices |
|---|---:|---:|---:|---:|
| Archived paraphrases, primary check | 3/84 | **14/84** | 41/41 | 0 |
| Other archived requests | 3/52 | 9/52 | 15/15 | 0 |
| Similar unsupported requests | — | — | 40/40 | 0 |
| Generated typos | 2/428 | 11/428 | 128/128 | 0 |

The primary improvement was **13.1 percentage points**. All 84 supported
requests had different wording from the development and QML sets after
ignoring case, repeated spaces and final punctuation. Seven unsupported
requests overlapped. The other three rows are extra checks after the main
run. Generated variants share their source requests. The 2.1 point gain
on typos is too small to count as a useful improvement.

**Next experiment.** Give a second application's authors a small set of
actions and let them describe the alternatives in ordinary language. Keep
the selection, scope and permitted changes explicit. Test fresh requests
from someone who has not read those phrases. Include multiple actions,
unknown IDs and attempted edits. Compare against the same authors' literal
phrases. Require a sizeable gain on that separate test before adopting a
general matcher. Never use a spelling guess for an identifier or note body.

## Decision before running

Compare against the [54/75 shared-phrase matcher](fast-path-plan.md#follow-up-with-shared-phrases)
at `7ffe99e`. Keep the same scenarios, rankings, bindings and screens. No model, training,
user history, confirmation or partial credit. QML is only a way to observe the actions.
Leave the app and its scrolling unchanged.

Call the improvement noticeable only if **all** of these checks pass.

- [x] Complete at least **68/75** on the original supported set. Keep every previous
  success on the full 230-case suite. Report exact routes and already satisfied steps separately.
- [x] Keep **zero** unsupported executions, incorrect automatic actions, silent failures or
  partial writes. A deferral earns no credit on a supported request.
- [x] After freezing the matcher, check the separate, archived paraphrase set. Require at
  least **10 percentage points** more correct complete supported requests and no increase in
  wrong actions. Score all clauses together. Report this text check separately from QML.
- [x] Pair each new kind of request with a similar one that must stop. Verify the requested
  data, target and action order in QML. Time alone cannot qualify an improvement.

## Work

- [x] Record the control and the test rules before changing the matcher. Keep the original
  cases and expected answers unchanged. Use development examples to design reusable rules.
- [x] Recognize questions about a record, including possessives and ordinary ways to say
  “current” or “latest”. Preserve the owner and scope across every clause.
- [x] Separate first and last frame, inclusive frame count and frame rate. Check the
  requested value against observed data. Never count displaying a range as answering a count.
- [x] Separate a note's destination from its contents. Check quoted text exactly,
  including punctuation and words like “then”. Defer missing or ambiguous bodies.
- [x] Test the combined change and remove one part at a time to see what helped. Check
  pins, rejections, unknown identifiers, changed selection, negation and extra actions.
- [x] Freeze the code before opening the archived evaluation. Record all outcomes, including
  remaining failures. If the checks fail, keep the existing recommendation.

## Evidence and reproduction

We recorded the thresholds at `9283a01` and froze the matcher at `9051da7`
before evaluating the separate paraphrases. The first 230 control decisions
matched the saved run at `7ffe99e` case by case, including the plans, actual
actions, skipped steps and reported errors. Three full runs gave the same
decisions, actions and checked results for all 262 QML cases. Repeating the
same inputs checks reproducibility and does not increase the sample size.

On the original supported set the new method gained 20 and lost 0. The
two-sided exact sign test on the disagreements gives p = 0.00000191. On
all previous supported cases the counts were 21 and 0 (p = 0.000000954).
On the separate wording test they were 11 and 0 (p = 0.000977).
Related phrasings can share a failure. These figures describe the test sets
and do not establish real-world reliability. The archive was set aside for
this round. It is not a new sample from customers.

From the ClewKit root with [the sibling environment installed](fast-path-plan.md#reproduce-the-comparison),
run `./benchmarks/splitter/fast_path/study.ps1 -Accuracy`. The recorded run
used host at `2afb195` with ordinary scrolling. Each distinct route,
note body and target was replayed once per case. Methods that chose the
same actions shared that observation. The grader checked each reply separately.

The [summary](../../benchmarks/splitter/fast_path/accuracy-summary.json)
and [QML case audit](../../benchmarks/splitter/fast_path/accuracy-audit.jsonl)
record the results. The script writes those files, raw observations and
individual text decisions to `$env:TEMP/clew-fast-study` unless given
`-Output`. Run `uv run pytest benchmarks/splitter/fast_path` for checks that
do not open the reserved wording sets. They include deliberately wrong
destinations, note text, counts and extra actions.
