# Names in ranked search

When a person asks to open song tr0060, a high scoring walkthrough for
tr0040 can win, even when review is skipped. A correction can also retain
the previous song. A useful fix must keep each requested record, ask when
the choice is ambiguous and still allow an explicit correction.

On cfb3948, two of the eleven planner and session cases in
[the regression tests](../../tests/test_typed_names.py) passed. For the
baseline we excluded the helper import and helper-only tests because that
module did not exist yet. Filtering conflicting steps and binding the
names from the request passed all eleven and eight helper cases offline.
These are constructed examples, not a measure of accuracy on real requests.

Three follow-up probes still chose tr0040 for a quoted song ID, an ID with
fewer digits and a choice between tr0040 and tr0070. We now compare runs
of digits regardless of width, retain the exact spelling and recognize a
quoted ID following its kind. Quoted message text stays out of the match.
When more than one ID fits, even a fixed step for one of them is unsafe.

The tracker now receives the requested name even with example defaults
disabled. An automatic start pauses for unresolved choices before acting.
All 24 cases passed with `uv run pytest tests/test_typed_names.py`.
Recognition is limited to identifiers shaped like the examples and
uppercase codes in context. The host still checks whether a record exists.
