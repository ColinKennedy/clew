# Authored wait steps

An editor save can hold up a walkthrough while the user works elsewhere.
ClewKit already waited when a downstream `Given` named a configured async
fact. Authors could use that behavior without a separate row, but could not
give the external wait its own numbered step and jump past that step.

Use `perform: wait` on the layout entry and describe the observed results
with Gherkin `Then` and `And`. This entry accepts no prerequisite, action,
look target or layout change. The tracker offers to resume after the driver
observes all the results. The wait itself makes no driver execution call.
Its results are excluded as candidates for curated gap repair. If the user
jumps past the wait, downstream requirements still use ordinary verification
and gap recovery and may ask the host for missing information.

The first test reached gap recovery but used the wrong event kind in its
assertion. With `NEEDS_GAP_FILL`, it verified the request contains the missing
save fact. A partial-arrival case also covered a result disappearing before
another arrived. Pending async facts are now restored when checking the whole
condition exposes a missing result, so the tracker can react when it returns.

Run `uv run python -m unittest discover -s tests -p test_authored_wait_unittest.py -v`
to exercise serialization, partial arrivals, resume, and jump with a missing
downstream result. The existing loader and tracker suites passed 50 tests.
Replay checks the wait's current observation and reports missing results.
Hosts own refresh timing and whether their UI auto-accepts the resume offer.
