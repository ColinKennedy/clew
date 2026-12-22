# Waiting for a version saved in another app

A user opens an asset in Blender, saves a new model version, opens that
version for texturing in Photoshop, and registers the finished texture in an
asset database. During the Blender save the user is working outside the host.
The plan needs to preserve its place and continue with the version produced by
that work. The same wait can apply to the texture save.

ClewKit already supports deferring a gap until the driver observes concrete
facts. The host can call `Session.advance()` after refreshing. A paused plan
can resume from its current screen. The existing tracker and deferred-slot
baseline passed 28 tests with `uv run pytest -q tests/test_c5.py tests/test_deferred_slots.py`.

## Authoring a future version

The launch step succeeds when the editor opens for the selected asset. The
next step requires a newly published version for that editing operation. An
author can express this as a `Given` such as “a new model version is available
for the current edit of asset `<asset>`”, mapped to a host-defined fact.
Record an edit identifier when launching the editor. If the host reserves a
version reference, use that reference for the existence fact. If the database
assigns the ID on save, observe readiness against the edit identifier and have
the host resolve and bind the resulting version when it becomes available.
Reuse that bound version for Photoshop and registration. If there is no edit
identifier, a baseline and asset-scoped lookup can narrow the results. Ask the
user when concurrent saves make the intended version ambiguous.

## Refresh and continuation

Start with a `Given` requirement on the next step. A host can put the
readiness fact's name in `TrackingConfig.async_facts` (which defaults to
`finished`). A missing async prerequisite already blocks automatic progression
and a tracker tick that observes its arrival can offer to resume. A host
gap filler can also defer when it needs to wait before doing its own work.
Both paths already use the tracker. A `Given` needs a host fact definition
and ordinary layout metadata. To show the wait as a separate walkthrough row,
write observable `Then` results for that step and set `perform: wait` in its
layout entry. The tracker never sends the wait step to the driver to execute.
Keep `Given` requirements on any downstream steps that depend on the result.

Polling, an SSE-triggered refresh, and a Refresh button all update the host's
observed facts. An SSE event can invalidate the relevant asset data and trigger
a refresh. Verify the resulting facts through the driver before continuing.
Keep refresh available while the plan waits, including when it is a button.

Default to showing that the version is ready and letting the user choose
Continue. A host-provided opt-in can continue an approved, focused plan once the
wait clears. A detour can surface readiness while leaving the choice to resume
with the user. Preserve existing layout, pin and question checks on continuation.
`Session.advance()` can execute work and can resume a paused stepwise plan.
Hosts should use their own refresh observations for readiness-only updates.

## Several plans on one UI

Treat an observation as shared data and give one approved plan execution
ownership of the shared UI. Two independent plans can both show that their
requirements are ready. Only the owner may execute and switching ownership
requires a user action. Serialize ownership changes and advances through the
host UI dispatcher. Recheck ownership, revision and current facts when a queued
advance runs. Duplicate updates and reconnects should be safe to process again.

`Session.revise()` already pauses a running plan for review and carries forward
accepted completed steps. For a host that stores several plans, proposed
revisions share a plan identity with the approved revision. Suspend execution
during review. On approval, replace the runnable revision and invalidate queued
work for the old one. Key execution eligibility by UI surface, plan identity and
revision. An independent UI surface can have its own execution owner.

## Skipping a wait

`Session.jump_to()` can continue at a later step while a plan is waiting.
Skipping clears the previous wait and marks its step skipped. The destination
still checks its own requirements. Independent work continues, already
visible data is reused, and an ordinary missing fact can be recovered by the
gap filler. If the filler cannot supply the fact, the host gets a gap and
question with the missing fact. A claim of success without observable data
also leaves the step blocked. If the destination needs the same async fact,
it waits for that fact again.

The unittest checks eight cases on the same fake host, including curated
recovery, a jump after a detour, and a filler that defers until a save arrives.
In the gap failure cases, supplying a catalog version and rechecking resumes
the plan. The first deferred assertion expected the native `waiting_for`
field to hold the fact. The deferred gap stores its readiness by step key.
The corrected assertion verifies the stored readiness and the filler's retry.

## Regression coverage

Exercise each refresh source with manual and automatic continuation. Assert
that an older version or a save on another asset leaves the plan waiting, the
editor is launched once, and the correct version reaches the next step once.
Add host tests for duplicate and out-of-order SSE events, arrival during a
detour, two ready plans sharing one surface, and arrival before and after
approval of a revision. Use fake host data and drivers so the suite needs
neither external editors nor a model.

`tests/test_c5.py::test_external_save_refresh_and_continuation` exercises the
six refresh and continuation combinations with a fake host and an existing
deferred gap. Run the authored native-async case with
`uv run python -m unittest discover -s tests -p test_external_save_unittest.py -v`.
The first run failed during parsing because the fixture used the return value
of `Vocabulary.define()`. Registering the phrase on a separate vocabulary
instance fixed the fixture. All six subtests passed. The fake Photoshop save
writes a file, the fake host refreshes its data, and the real tracker offers
to resume. The manual case waits for an explicit answer. The automatic case
uses a test-host callback to accept the offer. The authored-wait test adds
partial, retracted, and restored results, plus skipping into a missing
prerequisite. Run all of these tests with
`uv run python -m unittest discover -s tests -p "test_*wait*.py" -v` and
`uv run python -m unittest discover -s tests -p "test_external_save*.py" -v`.

The [reference host](../../examples/external_save/) adds real HTTP refresh
requests, a browser SSE client, an explicit refresh control and an opt-in to
continue. It keeps editor launch, observation and database registration in
the host. [Execution routing](external-wait-routing.md) allows several plans
to show readiness on one surface and checks ownership and revisions before
continuing. The integration can run with fake editors and real temporary
files and SQLite. Actual Blender and Photoshop execution requires a local
installation and was outside the automated run.

In a browser check, opening chair and table and saving both models put both
plans in the ready state after one manual refresh. Continue opened Photoshop
for the focused table and left chair ready. SSE completed table after its
texture save with automatic continuation enabled. After switching focus,
polling completed chair from its texture save.

The sibling host repository also has `tests/test_live_external_save.py`.
Both manual and automatic cases passed with the shown Windows host shell.
A Qt timer observed the fake save on disk and the real traversal driver
revealed the job monitor. The test harness provides the file polling and
Continue button.

The first shown QML shell test did not render a chat plan. The follow-up
drives the real chat card and inputs the fake file arrival through the host's
job notification. Manual continuation offered to resume and required a Yes
click. The first automatic attempt accepted the offer but stopped on a
subsequent step in the stepwise plan. Running the normal walkthrough until
its next blocker fixed that case. The plan card's Auto-Continue checkbox
and MCP `configure_auto_continue` now share one session preference. The GUI
regression records screenshots of the actual plan while waiting and after
resuming. This fixture uses the job monitor scenario as a stand-in for the
DCC workflow.

The first local runs depended on developers selecting these files. ClewKit
had no push or pull-request workflow. The first CI draft listed individual
files. That selection passed 118 tests and 19 subtests locally plus four
host cases. A file list would miss future regressions in other modules.

The [test workflow](../../.github/workflows/tests.yml) runs normal pytest
discovery in ClewKit and, when configured, the [optional host](optional-host.md). The shared card preference test runs in ClewKit.
The Chat cases run with the sibling repository's default branch, this
ClewKit checkout, the scripted agent and offscreen Qt. Hosted runs require
the sibling repository to be accessible to the checkout action.

## Competing Chat plans

The first Chat test polled a file and completed one simulated review job.
It could not expose a race between two approved plans when an SSE event
announced the same result. The live test should deliver an actual event
to Chat, verify both cards reflect readiness, and check that only the
focused plan can execute the dependent action.

The Windows Chat run passed in both modes. A local HTTP server sent an
early announcement before the file existed, then repeated the notification
after the simulated save. The active card offered to resume or completed
according to Auto-Continue. The second card changed from waiting to ready
without running its step, even with Auto-Continue enabled on that session.
The first screenshot clipped the second title, so the test now gives both
cards room and lets Qt paint before saving proof.

Run `uv run pytest tests/test_live_external_save.py -k sse` from the
host checkout. The host supplies the stream and refresh callback via
`ChatRuntime.watch_external_saves`. The callback checks the file and reports
the simulated job result. The event alone cannot satisfy a wait.
`ChatController.watch_background_plan` registers the second session as a
read-only card. This test does not exercise switching the active plan.
