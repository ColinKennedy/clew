# Check generated records before approval

A request can name a record that does not exist when the plan starts.
The host binds the new database ID to the same reference used by later
steps. A different version under the same parent cannot satisfy approval.
See [binding generated records](../recovery.md#bind-records-that-will-be-created-during-the-plan)
and [waiting for missing data](../recovery.md#defer-a-gap-until-its-data-exists).

## Regression measurements

The [runtime data tests](../../tests/test_runtime_data.py) load three
[authored scenarios](../../tests/fixtures/runtime_data), propose plans from
requests and run the plans through a driver backed by in-memory SQLite.
Each case runs with two sets of request values outside the Examples tables.

| Case | Runs | Exact guided routes | Completed | Wrong results blocked |
|---|---:|---:|---:|---:|
| Inspect and approve an existing asset | 2 | 2 | 2 | 0 |
| Create and approve an asset with no initial row | 2 | 2 | 2 | 0 |
| Create and approve a version of an existing asset | 2 | 2 | 2 | 0 |
| Resume approval after a detour adds a newer version | 2 | 2 | 2 | 0 |
| Create the wrong version and stop before approval | 2 | 2 | 0 | 2 |

The eight completed runs each verified that both actions used the same
database ID. In both wrong-result runs, an already-approved older version
existed under the correct parent. The tracker still stopped before the
approval step.

Run `uv run pytest tests/test_runtime_data.py --junitxml=runtime-data.xml -o junit_family=xunit1`
to export the per-case counts for guided steps, database actions, completed
plans and blocked wrong results. These counts measure the authored phrase
route and host integration with SQLite.
