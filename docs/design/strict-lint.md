# Strict linting

ClewKit uses `strict = true` in `[tool.colint]`. This enables all rules and
makes warnings fail CI. On 6508e2f the explicit selection covers 16 of
Colint 0.23.0's 17 rules. Running `uv run --locked colint --strict .`
adds 52 API-001 findings and no findings from other rules.

API-001 asks callers to decide whether an operation should run. For example,
the CLI knows whether a plugin was requested. It can skip loading a missing
plugin and pass a real specification to the loader whenever it calls it.
Likewise, the tracker checks whether the driver supports receipts before
asking it to verify a result. Private helpers and callbacks that are local
to one operation stay inside that operation.

For draft substitutions, only `None` means a field is absent. A truthiness
check skips empty strings and changes the result when a slot value is
also empty. With `{"name": ""}`, both target elements and all four text
fields should turn `""` into `"<name>"`. The [recording regression test](../../tests/test_recording.py)
fails with the truthiness check and passes with the explicit `None` check.

## Exceptions

A check stays with its implementation when callers cannot make the
decision reliably or when the check defines the result. A local
`# colint: ignore[API-001]` on the condition records that choice.

- The plan decides whether to hand off a request or accept a pending
  choice. The recursive search owns its depth limit.
- Sessions own optional journals and layout stores. Telemetry compares
  both observations before recording a change.
- The overlay preserves geometry across repeated requests. The player
  accepts late animation callbacks. See the [overlay tests](../../tests/test_c8_qt.py)
  and [player tests](../../tests/test_c8_player.py).
- The saved-view test host accepts an empty snapshot. The benchmark
  splitter can decline a request.

Removing only these comments and running `uv run --locked colint .`
reports 11 findings, one per exception. With the comments in place
the same command passes. A standalone function with a leading
`if not task: return` before saving the task triggers API-001 and
exits with status 1 under this configuration.
