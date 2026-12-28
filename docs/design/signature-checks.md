# Signature checks on pull requests

## Problem

A pull request could change how a public function is called, such as adding a required
argument to `clew.replay.replay`, and break hosts without anything in CI saying so. privata
and deadcode check which names are public, not their signatures.

## Decision

The API compatibility workflow runs
[tach-signatures](https://pypi.org/project/tach-signatures/) on pull requests, set up as that
project does for itself. It compares the public callables in `tach.toml` between the pull
request's destination commit and GitHub's proposed merge, and fails on a breaking change unless the version in `pyproject.toml` has at least a new minor number
(clewkit is before 1.0). After bumping the version, run `uv lock` too.

To run it on committed and uncommitted work:

```powershell
uv run --locked tach-signatures git --base github/master --mode enforce --bump minor
```

## Results

Tried with tach-signatures 0.1.1 by adding a required argument:

| Change | Result |
|---|---|
| None | passes |
| `clew.replay.replay`, same version | fails, exit 1 |
| `clew.replay.replay`, version 0.1.0 to 0.2.0 | warns, exit 0 |
