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

## Identifiers that sound polite

BM25 drops “please” and phrase matching can trim it. For “open asset please”
with an example named “chair”, check whether the plan preserves the name.
If the request is ambiguous, review should prevent acting on the wrong asset.

Offline probe with meaning search off and an itemizer returning the request
unchanged. A lone open step returned a gap. Adding an unrelated delete-song
scenario let ranked search select the action `open asset "<asset>"` with
`selected(asset=<asset>)` and example chair. Without alternative phrases,
`Session.propose` left asset unbound by default for both “open asset please”
and ‘open asset "please"’. With example defaults enabled both proposed chair.
“Open the asset table” behaved the same way. Ordinary lowercase words fall
outside [typed name recognition](../../src/clew/typed.py), so this does
not isolate stopword removal as the cause.

Adding the phrase `open asset <asset>` let [the matcher](../../src/clew/phrases.py)
capture please in both forms before trimming. Without a host resolver the
proposal still returned a gap. No actions ran. No runtime change here.
Future regression tests should check the final binding or a pause for review
on both paths, including a control like “open asset chair please”.

### Comparing recovery after ranking

Try preserving the winning route and checking the original words against
its selection action. Count a positive only for the right step and value.
For negatives check that no asset is supplied, including by example.
Keep ordinary requests, polite suffixes, missing names and unrelated
requests in the comparison. Run existing matcher and ranking tests too.

Baseline with [the asset fixture](../../tests/test_asset_names.py), an
identity itemizer, live-data stand-in and example defaults enabled.
Ranked search alone proposed chair as a default on all 14 positives
(including two requests where chair happened to be correct) and eight of
ten negatives. Authored phrases supplied all 14 names and stopped eight
negatives. Both alternatives with “or” fell through to the ranked default.
The nine difficult requests use six names. Five controls use three more.

First attempt kept BM25 and the beam unchanged. For a single ranked
selection, match the original request to the action after ranking and run
the existing host checks. Suppress the example on refusal or extra words.
All 48 proposal checks passed (24 requests on each path). A follow-up
ranked probe still defaulted on “open the asset please”, ‘please open the
asset "then"’ and an unmatched opening quote. Pine with a comma and please
followed by thanks worked. Two quoted alternatives, trailing “now” and
an extra delete command stopped. “open asset please and thank you” also
stopped because the whole ending can be politeness. A bare “open asset”
kept the marked default as intended.

Second attempt also accepts an article before the kind and recognizes the
command preceding a broken quote solely to block its default. Kept this
version. [The regression suite](../../tests/test_asset_names.py) passed
24/59 checks on 80a24c0 and 59/59 with the change. Run
`uv run pytest tests/test_asset_names.py` with the same tests on both.
The first 48 checks repeat the same 24 requests across two configurations.

| Configuration and checks | Baseline | With recovery |
| --- | ---: | ---: |
| Ranked, correct verified selection | 0/14 | 14/14 |
| Ranked, no asset supplied on negatives | 2/10 | 10/10 |
| Authored phrases with ranked fallback, correct verified selection | 14/14 | 14/14 |
| Authored phrases with ranked fallback, no asset supplied on negatives | 8/10 | 10/10 |

The new negative counts include eight reviews and two gaps for ranked
search, two reviews and eight gaps for authored phrases. These measure
whether a wrong value can reach the step. They do not measure route
rejection alone. The other 11 checks cover four executed targets and
facts, five pauses before automatic execution, behavior without a resolver
and an itemizer that drops the name. No AI or timing measurements.

With `CLEW_HOST_ROOT` pointing at an archive of host bbd35e9, both runs
passed all 1,336 existing tests. Reproduce with
`uv run pytest tests/test_{c3,c4,c5,phrases,typed_names,batch_matching,selective_matching,matching_trials,matching_effects,ranking_categories,plan_review,thresholds,host_requests}.py`
in a shell supporting brace expansion. Within
[host requests](../../tests/test_host_requests.py), both passed 245 execution
and 17 rewrite cases (258 distinct requests), 386 refusals and 1,108
modified requests that must stop (1,464 distinct negative wordings combined).
The modifier checks are grouped into 277 pytest cases. These are offline
checks, including existing recorded model answers where configured.

The new check applies to one fresh classic ranked intent and one simple
selection with an unresolved slot. It reuses the host resolver, guards and
pin checks. A verified binding follows phrase rules, so changing it requires
a new request. Existing typed IDs, revisions, batch search and multi-step
routes keep their prior behavior. We did not try changing the stopword list.
It would affect retrieval across requests and would still leave binding
unverified. Other word orders and fixed-record competitors need separate
tests before widening this rule. A real asset named please and a polite
request ending in please can be identical. Here a verified literal wins
when it fills the action's otherwise empty slot.

The configured checkout of the optional host (0aea1dd) introduced a
separate compatibility problem. All 379 failures there access the missing
`PhraseMatch.qualifier` field, with exactly the same failing test IDs and
957 passes before and after. The compatible archive above predates the
host change cba218a. No host files or global configuration were changed.

### Backtick delimiters

A request like “open asset `for me`” should preserve the space and omit
the delimiters just like double quotes. The tokenizer currently treats
backticks as ordinary characters. Check single and doubled backticks,
unclosed names and references inside quoted comments.

Before the change, 14 of the first 22 backtick checks failed. Eight
malformed inputs already withheld a value under the test resolver.
Sharing a backtick span pattern across the tokenizer and ranked name
reader passed all 22. Next check possessives, numbers, alternatives,
punctuation and code inside messages. A second quoted ID after “or”
must not disappear just because only the first one follows the kind.

The next run passed 33/37 checks. Three batched cases needed a test
judge installed (it fails if called). One snippet ended with an inner
backtick touching the closing pair, making a triple delimiter. Keep the
equal-length rule and separate the delimiters in the test. All 37 passed
after those fixture changes. Further probes lost one choice in both
mixed bare/backtick and backtick/double-quote alternatives, and lost a
bare reference after “read” or “for”. Keep alternatives in the same
record context, recognize common reference words and accept a comma
before a polite suffix. All 41 backtick checks now pass offline.

Kept one to three matching backticks on a single line. The tokenizer
preserves punctuation, case, interior spaces and shorter backtick spans.
Possessives go through the existing owner checks, and quoted numbers
still require the host to disambiguate short and full IDs. Quoting does
not bypass host checks or slot restrictions. Multiline Markdown and
arbitrary code containing angle brackets remain outside the slot grammar.
See [the host guide](../planning.md) and run
`uv run pytest -k backtick tests/test_asset_names.py tests/test_typed_names.py tests/test_phrases.py tests/test_possessives.py tests/test_numbered_selections.py`.

The broader run with the same bbd35e9 host archive passed 2,715 tests.
It includes the 1,336 checks above, the asset suite, updated backtick
tests, possessives, numbered selections, request regressions and docs.
These are pytest cases, including repeated requests across configurations.

Full regression check after adding backticks. With host bbd35e9 and Qt
offscreen, `uv run --locked --extra mcp --extra pytest pytest -q` passed
3,389 tests and 19 subtests on each of Python 3.11.9, 3.12.13 and 3.14.6.
The two skipped tests passed separately on each interpreter with
`CLEW_MASSIVE_ARCHIVE` set to the [MASSIVE 1.0 archive](unfamiliar-wording.md#reproduce-the-study)
and `pytest tests/test_display_requests.py -k massive`. These are the same
3,391 tests repeated on each version. The configured host still failed on
exactly the same 379 test IDs with the same missing field as before.
The clean Python 3.11 wheel passed discovery without pytest and the six
installed-package tests with the pytest extra. All four lint checks in
[the workflow](../../.github/workflows/lint.yml) passed.

### Verification on current master

The earlier qualifier mismatch is resolved on a890a21. The tokenizer
now lives in `_phrase_text.py` and serves both phrase and outcome matching.
With the port applied, the full Python 3.14.6 suite above passed 4,746
tests and 19 subtests, including MASSIVE and a clean archive of host
3fcf4b9. The local host had a concurrent scenario format edit that stopped
collection, so this result covers the committed host format only.

On Python 3.11 and 3.12 the five backtick test modules above plus
`test_qualified_selections.py`, `test_outcome_projects.py`,
`test_conversation_handoff.py`, `test_outcome_matching.py` and
`test_request_regressions.py` passed all 2,680 tests on each interpreter.
All four lint checks passed on the port.
