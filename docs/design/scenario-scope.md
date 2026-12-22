# How much should a scenario cover?

**Write one scenario per independently meaningful user goal. Give each
reusable run of steps within a longer workflow a named chunk.** Use this
as authoring guidance for libraries that supply plans to host apps. There
is no recommended step limit.

## Where a walkthrough can go too far

Imagine a walkthrough that opens a shot, plays its latest version, reads
the notes, adds a note and marks the task complete. A user asks “Play the
latest version of this shot and mark the task complete.” The plan should
open the shot if needed, play the version and complete the task. It should
leave the notes alone. Posting a note would be an unwanted edit even if
the task ended up complete.

## How to choose a boundary

Start with focused scenarios such as “Play the latest version”, “Add a
note” and “Mark a task complete”. For each, declare what must already be
true and what changes. If playback requires a selected shot, that fact
lets the planner reuse an existing selection or find a step that supplies
it. Splitting a file alone cannot supply a missing prerequisite.

Keep a longer scenario when people ask for the whole workflow, such as
“Review a shot and submit feedback”. Name consecutive chunks such as
“Watch the latest version” and “Write and send feedback”. This preserves
the curated sequence while letting the planner find either part. A useful
test for a boundary is whether a user could reasonably stop there or
continue with a different task.

## What the planner can already do

[The index builder](../../src/clew/index.py) creates separate search entries
for scenarios, chunks and steps. A whole scenario includes action and look
text from every step. Unrelated capabilities may make that entry less
specific. A named chunk gives the same steps a narrower search entry
without requiring a second copy of the scenario.

In [the planning tests](../../tests/test_c4.py), `test_longest_match_wins`
checks that picking a version, checking its status and playing it match
one chunk. This demonstrates that a longer workflow can supply a shorter
plan. It does not establish which library structure matches more requests.

Give each capability several natural [example phrases](../planning.md#write-alternative-phrases).
In an [early prototype](fast-path-plan.md#which-words-helped), using all
examples instead of the first per action increased coverage from 17 to 37
of the same 75 requests, including verified skips. That experiment varied
wording and left the question of scenario length open.

## What would change this advice

Compare focused scenarios with longer workflows covering the same actions,
both with and without named chunks. Hold the step text, example phrases,
facts, starting screens and planner settings fixed. Use the same requests
for single goals, whole workflows and combinations that skip intermediate
actions. Check the action sequence and final state. Count unwanted edits
separately and report which requests needed review or AI.

If chunked workflows match focused scenarios on partial requests and
unwanted actions while improving whole workflows, prefer them where they
avoid duplicate authoring. This comparison remains untested. The decision
changes authoring guidance only.
