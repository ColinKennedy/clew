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
and pytest test functions. Shared fixtures and callbacks can still need
a local API-002 exception when the caller determines their parameters.

To check the exceptions, remove just the API-002 comments in a temporary
checkout and run `uv run --locked colint .`. On the rebased branch before
the Colint upgrade (da09a94), the same source produces 125 warnings with
0.13.0 and 42 with 0.21.0. Making local helpers private and narrowing
other inputs leaves 17 warnings across the repository without the
exceptions. Each remaining exception matches one warning by file and line.
