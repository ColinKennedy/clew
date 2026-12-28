# Python spacing

The [lint workflow](../../.github/workflows/lint.yml) runs
`uv run --locked make-space check .` from the repository root. For example,
an assignment followed immediately by an `if` block needs a blank line.
The check reports the location and leaves files untouched. On exit code 1,
the GitHub error tells contributors to run `uv run --locked make-space fix .`
and commit the changes. Other failures keep their original exit code.

On the same checkout of `37a0016`, make-space 0.1.0 reported 9,482 missing
blank lines across 288 files before the fix and zero afterward. The diff
contained only blank line insertions. A temporary file with the example
above produced MS102 and the fix command, and stayed unchanged.
