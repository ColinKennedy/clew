# Additional test of new wording

## Result

**This failed the test.** The full method chose the right action for 16 of
1,050 supported requests, a gain of 1.5 percentage points. It chose the wrong
action once and declined the other 1,033. It stopped on all 1,924 requests for
other actions. It would have needed 105 correct choices and zero mistakes to pass.

| English test requests | Literal examples | All four ideas | Wrong choices | Unsupported stopped |
|---|---:|---:|---:|---:|
| All requests | 0/1,050 | 16/1,050 | 1 | 1,924/1,924 |
| Without annotated names or values | 0/309 | 10/309 | 1 | 685/685 |
| Distinct requests | 0/1,050 | 16/1,050 | 1 | 1,920/1,920 |

Each comparison started from the same 51 examples. Sharing words alone
correctly handled two requests, combining examples handled two, removing
polite endings handled none and matching questions handled 14 with one error.
Without question handling the other three together got four right. Adding
the questions raised that to 16. There were no lost successes. The paired
sign test for all four together gave p = 0.000031. The improvement still
fell well short of a useful size.

All 16 correct choices were questions. None of the 352 playback requests
matched. Only six of the 741 supported requests with a name, date or
other annotated value matched the right action. We did not check whether
the app could supply that value. Removing all requests with annotated values
still left only 10 successes. The single disagreement was row 8188. The
reference says calendar, while the prototype took the question about
today's date to be a date/time query. We counted it as wrong.

This is a separate test of a small, hand-written English vocabulary. The
prototype used the [display examples](../../benchmarks/splitter/generalization/transfer.feature)
and the four language ideas. It did not use the earlier QML-specific matcher,
look up records, validate requested values or perform actions. These results
cannot estimate the success rate for a deployed app. They do show that this
small vocabulary does too little for a new domain.

The [code and examples](../../benchmarks/splitter/generalization/transfer.py)
were fixed in `8695682` before scoring. The [results](../../benchmarks/splitter/generalization/results.json)
include each action and each comparison under `public`. Four repeated
requests were in the unsupported group. See the [main study](unfamiliar-wording.md#reproduce-the-study)
for the command. The script checks the published archive's SHA-256 digest
and evaluates only the English test rows. No dataset text is redistributed here.

## Plan recorded before scoring

The 201 reserved rewrites improved on six requests, all of them the same
command with different shot numbers. That leaves a different question open.
Can the language ideas help on independently written text from another domain?

Use the English test partition of [MASSIVE 1.0](https://github.com/alexa/massive)
from [Amazon Science](https://www.amazon.science/code-and-datasets/massive),
licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Use all 2,974 rows. No training rows, model, phrase mining, hand labelling or
changes to reference labels. Read only field names, partition counts and
intent names until after the Gherkin and evaluation code are committed.

- [x] Use four media actions (music, radio, podcasts and audiobooks) and
  seven read-only queries (alarm, calendar, date/time, email, lists, news
  and weather). Score all other actions as requests to stop.
- [x] Start from a small collection of ordinary example comments, kept the
  same in every comparison. Reuse the frozen word substitutions, example
  combination and polite endings. Port the answer-first idea to the new
  app's displayed information. No shot or job vocabulary in the new examples.
- [x] Compare individual additions and their combination. A meaningful result
  requires at least ten percentage points more correct supported requests
  across this full set without lost successes or wrong choices. Also report
  raw gains, wrong choices, unsupported matches and results for requests
  without named values. Do not filter by success. Keep repeated utterances
  in the main score and report distinct strings separately.
- [x] Freeze before scoring, publish the first result and do not tune on it.
  This is a test of choosing the right action from text. It does not verify
  arguments or execution. Record lookup and developer suggestion review are
  tested separately in [the main study](unfamiliar-wording.md).
