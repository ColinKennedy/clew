# Private helpers in tests

A test can exercise a public API without making its own helpers public.
For example, only [the repeat guard tests](../../tests/test_repeat_guard.py)
use `_restore` to round-trip tracker state. A privacy check should catch that
helper and leave pytest discovery and shared helpers intact.

On ClewKit a41fbde, `privata` 0.11.1 reports no issues with both `src` and
`tests` in `tach.toml`. It skips files named `test_*.py` when looking for
private names. With the same configuration,
`privatable` 0.16.1 reports 88 functions across 50 test files, including
the original `restore`.

ClewKit installs `privatable` as a development dependency. The CI command
stays `uv run --locked privata`. It checks local helpers in test files
while preserving test entry points, fixtures and hooks. Prefixing the
88 names with underscores clears the findings. Three factories in
[the threshold tests](../../tests/test_thresholds.py) are loaded by name,
so their module references in the test data use the new names too.

On Windows with Python 3.12, `pytest --collect-only -q` with the MCP and
pytest extras collected the same 4,552 IDs before and after the renames.
The sibling host was unavailable in both runs.

## API-002 and test helpers

CI runs `privata` before `colint .`. A helper used only in one test
module, such as `_restore`, can take a tracker state without exposing
that choice to callers outside the module. Colint skips private functions
and pytest test functions. Colint 0.22.0 also recognizes pytest fixture
decorators because pytest supplies fixture arguments by name. Callbacks
can still need an exception when the caller determines their parameters.

To check the exceptions, remove just the API-002 comments in a temporary
checkout and run `uv run --locked colint .`. On the rebased branch before
the Colint upgrade (da09a94), the same source produces 125 warnings with
0.13.0 and 42 with 0.21.0. Making local helpers private and narrowing
other inputs leaves 17 warnings at 9d007db. With the signature changes
below, the same check finds 10 warnings with 0.21.0 and seven with
[0.22.0](https://github.com/ColinKennedy/colint/pull/28). Only the two
`index` fixtures and `artifact` drop out. Each remaining exception matches
one warning by file and line.

Nested functions can keep names such as `summary` in
[the tracker test](../../tests/test_c3.py). Their enclosing function
already limits their scope. With the original names of seven nested
helpers restored and API-002 ignores removed, 0.22.0 reports 14 warnings
and [0.23.0](https://github.com/ColinKennedy/colint/pull/29) reports seven
on the same files at fec7c8d. Converting slot values in the tool adapters
leaves six exceptions covering three callbacks and three file operations.

## Python inputs in 0.2.0

Callers with a mapping pass `values.items()` to `PlanTools.set_slots`,
`Session.bind`, `bind_text`,
`Planner.use_layouts` and `set_attributes`. Storage callers do the same for
changes to `commit` and for both inputs to `fork_many` that pair slots with
tokens or documents. Both MCP and `PlanTools.call` accept a JSON object
for `set_slots`, such as `{"values": {"shot": "sh0050"}}`. Each adapter
passes the object's items to the Python method. The [tool tests](../../tests/test_plan_review.py)
check both paths and reject an array of pairs on the wire.

In the QML host, the plan card and chat both bind a shot through this
interface. The five cases selected by `pytest tests/test_plan_review.py
-k "a_value_typed_on_the_card or typing_a_value_in_the_chat or slot or binding"`
pass against the worktree. A separate gap-filling test fails on
`Turn.DETOUR` both before and after the change.

ACP callers pass the elicitation capability
or `None` to `ask_plan_input`. See the [ACP tests](../../tests/test_acp.py)
and [telemetry tests](../../tests/test_telemetry.py).

The durable plan and restart tests both import `read`. Making it private
would hide a shared dependency. [The MCP resource helpers](../../tests/mcp_resources.py)
let these tests share assertions without importing another test module.
Callers pass `client.read_resource` so the helper only needs a callable.
