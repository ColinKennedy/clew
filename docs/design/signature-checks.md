# Signature checks on pull requests

The API compatibility workflow runs
[tach-signatures](https://pypi.org/project/tach-signatures/) on every pull request. It compares
the public callables in `tach.toml` between the pull request's destination commit and GitHub's
proposed merge. For example, adding a required argument to `clew.replay.replay` fails the check.

A breaking change passes when `pyproject.toml` has at least a new minor version, because clewkit
is before 1.0. Run `uv lock` after changing the version.

To check committed and uncommitted work locally:

```powershell
uv run --locked tach-signatures git --base github/master --mode enforce --bump minor
```
