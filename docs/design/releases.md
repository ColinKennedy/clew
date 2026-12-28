# Releases

Every merge into `master` is released to PyPI and GitHub. Each pull request into `master`
therefore raises `version` in `pyproject.toml`, and runs `uv lock` so the lockfile matches.
For example, a fix on top of 0.1.1 is released as 0.1.2. A change that breaks a
[public signature](signature-checks.md) needs at least a new minor version.

The `Version bump` workflow fails a pull request whose version is not higher than the one on
`master`, or whose tag already exists. It compares with the current tip of `master`. Two pull
requests can still pass with the same version if neither is rechecked after the other merges.
Requiring branches to be up to date before merging prevents that. Without it, the second
release fails and a new version bump is needed.

The `Release` workflow builds the wheel and source distribution from the merged commit, tags
it `v<version>`, publishes to PyPI and creates a GitHub release with the same files. If it
fails part way, rerun it.

## One-time setup

PyPI needs a [Trusted Publisher](https://docs.pypi.org/trusted-publishers/) for the project
`clewkit`: owner `ColinKennedy`, repository `clew`, workflow `release.yml`, environment `pypi`.
Before the first release, add it as a pending publisher.
