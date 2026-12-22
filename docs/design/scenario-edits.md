# Reviewing changes to scenarios

An author shortening a tip can change search results. Changing an Examples
row can change which record a replay opens even when the index still loads.
We want to show the author what changed before running the app.

## Why we dropped extra operation labels

In the December 20 QML experiments, authors marked operations such as
opening a shot. The hope was to reject unsupported requests. A model could
still turn “make a contact sheet then play the version” into a request to
open and play a version. Checking the translated action let it run.

The compact, suggestion and comparison experiments replayed the same
151 requests with the same recorded Gemma interpretations. Each completed
72 of 75 supported workflows, refused 62 of 76 unsupported requests cleanly,
ran UI actions for 13 and silently missed one. Their outcomes matched
request by request. These are three repeats of one set. In the
[separate comparison of checks](intent-splitter-results.md#qml-evaluation),
adding both checks to Gemma reduced unsupported executions from 13 to 8
but cut supported completions from 72 to 54. Reconsider only if both
measures improve on the same requests.

- Combining the label and step header saved 22 lines across 11 features
  (229 to 207). All 134 replay calls matched. Without labels there is
  no reason to introduce the extra syntax.
- Ignoring all quoted values suggested two wrong task statuses. Keeping
  the status yielded 9 correct suggestions and 13 abstentions on 22 steps.
  A separate publishing test gave 3 correct and 4 abstentions on 7 steps.
  Neither final run suggested a wrong label. Both required human review
  and neither measured author time saved.

## Comparing edits

The original probe changed a phrase, action, tip, Examples value and
target separately. The index fingerprint caught three of five changes.
Comparing loaded inputs found all five and ignored an ordinary comment.
These were deliberate edits, not an estimate of real-world regressions.
The new tool should reproduce those checks with today's scenario format
without requiring labels or a model.

`clew compare` now compares the loaded steps by ID, their order, chunks,
starting widgets, replay rows and generated search text. It flags all
five edits and ignores the comment in the [offline tests](../../tests/test_comparison.py).
The old probe depended on a prompt built from operation labels. We left
that part out. A difference asks for review and cannot predict whether
the host will accept a target.
