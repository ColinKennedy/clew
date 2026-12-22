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
- [ ] Run the model-free tests in CI and record wall time and limitations.

The fixtures are synthetic regression cases. They cannot establish how
often people speak this way or how well a particular AI will understand
the requests. A successful handoff counts separately from a completed task.

## First observations

Before the handoff change, local matching finished 24 of 24 plain controls and 24
of 24 conversational variants. It declined all 24 rambling variants,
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
empty approval card to the user.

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
