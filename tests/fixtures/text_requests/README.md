# Saved text requests

This is the input and the expected behavior from the
[delegated request study](../../../docs/design/delegated-requests.md).
The snapshot was checked against the recorded results from ClewKit
`2db4cae` and host `ef0c128`. The original 433 requests and the 85
targeted requests also have a [per-request audit](../../../benchmarks/splitter/delegation/audit.jsonl).
All fixtures are local. A test run never generates its own expected answers.

## Reading a failure

Use the case name from pytest, for example
`uv run pytest -k reference-11`. The same name selects the individual
planner and workflow tests and any related checks of changed wording.

- `requests.tsv` pairs each request with a starting screen and an outcome.
  `refuse` means the local plan must contain no action. The 32 `unsolved`
  requests contribute only to the four checks that change the wording of
  each supported request. They may start working without breaking the suite.
- `screens.jsonl` contains the visible widgets, selections and facts for
  each starting screen. For the original replay these are observations from
  the app. The other studies used smaller sets of facts.
- `outcomes.jsonl` lists each expected step in order, its targets, required
  selections, results, answer field and bound values. A `choice` must wait
  for a real record. The test host supplies `sh0010` in the selected project,
  or in ORBIT if none was selected. Workflow results also specify the final
  selection and any new note or reply. `executed` records exceptions where
  an already satisfied step should be skipped.
- `examples.tsv` pairs each authored phrase with a concrete request. Every
  row runs with the full library. A `recover` row also runs after removing
  that phrase and rebuilding the index.
- `scenarios/` preserves the 11 original walkthroughs and their layouts.
  The copy omits QML widget aliases so that the planner can run with
  ClewKit alone. Both suites replay this fixed vocabulary. A separate
  test also uses the sibling app's current scenarios. `versions.json`
  maps shot codes in each project to their latest version. The optional
  workflow tests look up actual records in the test app instead.

## Extending the checks

Add a uniquely named row for a new success, or replace its `unsolved`
label. Reuse a screen and outcome only if every relevant field matches.
Verify the actions and record IDs independently, then update the counts
in `test_frozen_coverage`. Keep the old cases when adding a new wording.
If an expected result must change, explain the user-visible reason in the
change that updates it. Avoid regenerating answers from the planner under test.

To run only these tests and the separate home display checks, use
`uv run pytest tests/test_request_regressions.py tests/test_host_requests.py tests/test_display_requests.py tests/test_deferred_slots.py`.
