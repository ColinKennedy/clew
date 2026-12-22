# When a request needs the host's help

A sentence can start with a perfect match and end by changing the
record, imposing a condition or cancelling the whole thing. Acting on
the first few words can change the wrong data. Sending every sentence
to an AI would also make easy requests slower.

## Test plan

- [x] Freeze paired requests across the four [example apps](outcome-matching.md).
  Use existing records, scenarios and expected results. Vary the wording,
  length and position of the important detail.
- [x] Check the plain and conversational controls through execution. Give
  the host a chance only after the local checks fail. Count correct
  automatic completions as well as mistakes.
- [x] For a genuinely uncertain request, require the original text and
  a reason at the host boundary. Even a correct-looking prefix must
  leave the screen unchanged. Check short and paragraph-length versions.
- [x] Check clear retractions separately. A cancellation ends the request.
  A quoted instruction or a correction can still require interpretation.
- [x] Exercise a host retry with a scripted interpretation, recheck the
  resulting action against live records and pins, and test the host's chat.
- [x] Add the model-free tests to CI, run its commands locally and
  record wall time and limitations.

The fixtures are synthetic regression cases. They cannot establish how
often people speak this way or how well a particular AI will understand
the requests. A successful handoff counts separately from a completed task.

## First observations

After the [matching changes](outcome-matching.md) and before changing
the handoff, local matching finished 24 of 24 plain controls and 24 of
24 conversational variants. It declined all 24 rambling variants,
even though each still had one clear task. Only two exceeded the
splitter's clause limit. The rest were split but did not match in full.
Raising the size limit alone cannot solve this problem.

All 24 short and 24 long uncertain requests stopped. The original
message was available, but the generic guidance treated every miss as
an absent scenario. The host needs to know when the scenario exists
and the problem is the wording or verification of a particular record.

## How the host gets involved

- Local matching, lookup and pin checks go first. A failed match stays
  together. When every action requires a verified phrase, splitting an
  unrelated message cannot make a usable action. Skipping that call
  removed two redundant splits in 56 uncertain cases. A mixed library
  may still need a splitter to reach a step without examples.
- `Plan.handoff` and `propose_plan` provide the original words, a reason
  and active pins. `unverified_request` means the words did not establish
  one complete action sequence. `unverified_target` means a lookup did
  not confirm the requested record. `unverified_route` means the steps
  did not fit together on the current screen. A pin conflict reports
  `blocked_by_pin`. An uncovered ranked plan uses `no_match`.
- The host receives the handoff after local planning returns. It can use
  conversation history or a read-only lookup before deciding whether a
  rewrite is justified. A retry is a new request. ClewKit checks its
  records and pins, but only the host can verify that its interpretation
  preserved a condition in the original words.
- A terminal retraction produces an empty, cancelled plan. A quotation
  stays literal. There is no general test for sarcasm, implication or a
  mid-sentence correction. Those need interpretation when the complete
  request cannot be verified.

The reference app exercises a long message with two shot IDs in both chat modes.
It also retries a scripted cleanup in the same chat turn, opens the exact
shot and checks that a withdrawal reaches neither the splitter nor the
agent. The app owns that interaction. ClewKit makes no separate AI request
for the handoff itself.

A cancelled request originally left an empty proposal in Python. The
host had to clear it. ClewKit now closes the pending review itself and
returns a cancellation with no active proposal. During review the host
can check `is_withdrawal` before treating a chat reply as a correction or
value. A direct agent call can retry a handoff without presenting an
empty approval card to the user. The same check matters while a running
plan is waiting for input. In the reference app “Cancel” could be taken
as a project name and “Actually, never mind” went to the agent for help
choosing a project. Both now abandon the plan and clear the question.

## Can a longer, clear sequence stay local?

The [compound pairs](../../tests/fixtures/outcomes/compound.tsv) hold
the app and starting screen fixed. One message asks for two known actions.
The second adds a condition, a correction or another detail the host must
interpret. At the outset all 16 clear requests and all 16 uncertain
requests went to the host. A greeting, timing courtesy or closing thanks
could occupy a separate clause. The individual actions already matched.

The first attempt ignored separate greetings and thanks at an outside
boundary. It recovered 15 of 16. “For me when you get a chance” still
failed. The second attempt gives a whole sequence the same courtesy
handling as a single step. After the original match fails at an edge,
try the existing prefix or ending there. Require at least two complete,
unique commands in the remainder. Decline this shortcut for free text.
The local run completed 16 of 16 and deferred all 16 uncertain versions.
No scenario wording or list of courtesy phrases changed.

The tests also keep an explicitly authored “thank you” action, preserve
quoted text, and check eight requests over 1,024 characters. A length
limit must never turn the beginning of a paragraph into permission.

## Does the position of a restriction matter?

Some longer requests exceed the splitter's length or clause limit.
To rule out an accidental pass, keep a complete two-action instruction
and a two-sentence restriction within those limits. Place the restriction
before, between and after the actions in each of the four apps. Require
the original actions to work on their own. Both the release and the
branch declined all [12 restricted messages](../../tests/fixtures/outcomes/positions.tsv)
in all three modes. Each message contained 76 to 85 words and split
into four clauses. The branch delivered every message intact, with
no action, splitter or judge call. Removing the condition let both
actions run. These variations are outside the timed set below.

The matcher also distinguished a request from the contents of a note.
All 24 verbose variants and eight single-line copies of the paragraphs
matched locally as quoted values. The eight original multiline values
went to the host unchanged because these text slots reject line breaks.
Each test compares inputs of equal length. Length alone cannot tell
ClewKit when to seek help.

## Comparison with the release

We compared the release `763fdb4` with `a21c10b`, including the earlier
matching work. Each of the **184** messages used the same
scenario, starting records and expected result on both revisions.
There were 88 requests with a clear goal, 72 that needed interpretation
and 24 explicit cancellations. Counts are per pass. We repeated the
run nine times and got the same decisions each time.

| Clear goal | Finished locally before | Finished locally after | Median before | Median after |
| --- | ---: | ---: | ---: | ---: |
| Plain | 18/24 | 24/24 | 1.18 ms | 1.22 ms |
| Conversational | 18/24 | 24/24 | 1.22 ms | 1.27 ms |
| Two actions with a greeting or thanks | 0/16 | 16/16 | 1.02 ms | 2.43 ms |
| Long background story and a single goal | 0/24 | 0/24 | 1.46 ms | 2.00 ms |
| **All clear goals** | **36/88** | **64/88** | | |

The 12 gains in plain and conversational wording came from matching
the requested result. The remaining 16 came from recognizing a courtesy
around a complete sequence. The old sequence time ends at a refusal.
The new time includes both actions and checking their effects.

| Other messages | Before | After | Median before | Median after |
| --- | --- | --- | ---: | ---: |
| Short and uncertain | 24/24 stopped | 24/24 handed back | 0.73 ms | 0.98 ms |
| 50 or more words | 24/24 stopped | 24/24 handed back | 1.79 ms | 1.97 ms |
| Multiple paragraphs, 120 or more words | 8/8 stopped | 8/8 handed back | 2.68 ms | 2.84 ms |
| Two actions and an unresolved condition or change | 16/16 stopped | 16/16 handed back | 1.19 ms | 1.61 ms |
| Explicit withdrawal | 24/24 left a gap | 24/24 cancelled | 0.83 ms | 0.20 ms |

Both versions avoided acting on the 72 uncertain requests. The new
response tells the host what failed and preserves the complete message
and any pins. A cancellation no longer asks anyone to finish the work.

For the 24 long requests with a clear goal, the test host supplied the
known plain version on a second attempt. **18/24** then finished on the
release and **24/24** on the branch. This tests the retry, with the
answer provided. It leaves open how often a real host can recover the
intent and how long that takes. Discarding the opening sentences would
lose restrictions and changes of mind in other examples.

Wall time covers `PlanTools.propose_plan` through automatic execution or
return to the host, using in-memory drivers. It excludes setup, Qt and
any time a host takes to interpret a message. Reproduce it with
`uv run --no-default-groups --group test python -m benchmarks.splitter.generalization.conversation_run --repeat 9`.
To compare revisions, put each revision's `src` first on `PYTHONPATH`
and keep the benchmark and tests fixed. The [example app workflow](../../.github/workflows/outcome-tests.yml)
runs on pull requests and version tags. Its two pytest commands passed
locally on Python 3.11 and 3.14 with 2,438 tests on each version.
