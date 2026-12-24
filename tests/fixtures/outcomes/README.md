# Four small example hosts

Each directory contains a normal scenario and a corresponding layout.
The projects share a two-record driver in [test_outcome_projects.py](../../test_outcome_projects.py).
Use `uv run pytest tests/test_outcome_projects.py`. No model or sibling project is needed.
The [GitHub Actions workflow](../../../.github/workflows/outcome-tests.yml) runs all four
on pull requests and `v*` tags with Python 3.11 and 3.14. To use the same minimal
environment, run `uv run --locked --no-default-groups --group test pytest -q tests/test_outcome_projects.py tests/test_conversation_handoff.py`.

The requests were written for this experiment before the scenarios and
matcher changes. They are synthetic. Newsroom and dispatch are development
projects. Helpdesk and mixer are reserved for the first evaluation after
development. Each project has 24 supported requests and 24 that must stop.
The latter include changes to the wrong record, negation, conditions, unknown
values, read versus write, and instructions containing an extra action.
These hosts only support working on one record at a time.

Each row gives a case ID, the initial selection, the intended record,
the required result, and the user's words. A dash in the start column
means there is no selection. Dashes in the target and result columns
mean the entire request must stop. A refusal leaves a single gap for
the host. The explicit withdrawal in mixer-46 leaves no work at all.
Proposing a partial action fails the test.

The test runs each successful proposal through the tracker. It checks
the targets in order, the answer key, the final selection and the value
of **both** records. The driver never reads the expected result.
`automatic.txt` lists the requests that must keep working. The rest
may stop or succeed, but every new success must pass the same checks.
Add successful IDs to the list after verifying a gain. Keep requests,
scenario wording and expected outcomes frozen during an experiment.

## Korean requests

`korean.tsv` has a Korean version of all 192 requests, by case ID. They are
machine translated into wording a person would type and have not been reviewed
by a Korean speaker. `korean-refused.txt` lists other things each app cannot
do, for `refused_requests`. None of them is also a test request. The requests
and the `# example(ko):` lines were written before any result was seen.
Newsroom and dispatch helped choose the rules and cutoffs. Helpdesk and mixer
did not.

[test_korean_apps.py](../../test_korean_apps.py) runs them with the example
lines alone and with [similar wording](../../../docs/languages.md) turned on.
Neither needs a model. A third test adds the [optional
model](../../../docs/languages.md#optional--add-a-model) and is skipped if
its file is not on this computer. CI downloads it in a job of its own.

## Conversation variants

Each row of `conversation.tsv` points to one successful case above.
The plain, casual and rambling versions have the same intended result.
The uncertain and verbose versions require interpretation before acting.
Their shared case ID gives the starting screen only. It does **not** give
permission to carry out the original action. `paragraphs.json` adds longer
examples with multiple paragraphs, quotations, or late changes of mind.
Keep all the original spaces, punctuation, line breaks and identifiers
when returning any of these to the host.

In `compound.tsv` the first message has a complete two-step instruction.
The second can start the same way, but a real condition, change of target
or additional action requires the host's attention.

In `positions.tsv` each pair of actions works on its own. The same
two-sentence condition appears before, between and after those actions.
All 12 messages fit the ordinary splitter limits. The app lacks the
information needed to check the condition, so no action may run.
