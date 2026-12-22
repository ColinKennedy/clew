# When a request needs the host's help

A sentence can start with a perfect match and end by changing the
record, imposing a condition or cancelling the whole thing. Acting on
the first few words can change the wrong data. Sending every sentence
to an AI would also make easy requests slower.

## Test plan

- [x] Freeze paired requests across the four [example apps](outcome-matching.md).
  Use existing records, scenarios and expected results. Vary the wording,
  length and position of the important detail.
- [ ] Check the plain and conversational controls through execution. Give
  the host a chance only after the local checks fail. Count correct
  automatic completions as well as mistakes.
- [ ] For a genuinely uncertain request, require the original text and
  a reason at the host boundary. Even a correct-looking prefix must
  leave the screen unchanged. Check short and paragraph-length versions.
- [ ] Check clear retractions separately. A cancellation ends the request.
  A quoted instruction or a correction can still require interpretation.
- [ ] Exercise a host retry with a scripted interpretation, recheck the
  resulting action against live records and pins, and test QML-test chat.
- [ ] Run the model-free tests in CI and record wall time and limitations.

The fixtures are synthetic regression cases. They cannot establish how
often people speak this way or how well a particular AI will understand
the requests. A successful handoff counts separately from a completed task.

## First observations

At `62a9551`, local matching finished 24 of 24 plain controls and 24
of 24 conversational variants. It declined all 24 rambling variants,
even though each still had one clear task. Only two exceeded the
splitter's clause limit. The rest were split but did not match in full.
Raising the size limit alone cannot solve this problem.

All 24 short and 24 long uncertain requests stopped. The original
message was available, but the generic guidance treated every miss as
an absent scenario. The host needs to know when the scenario exists
and the problem is the wording or verification of a particular record.
