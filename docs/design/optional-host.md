# Optional host integration

The tutorial and CI used a specific test checkout as if it were a product
dependency. For example, a fresh clone could not run CI without access to
that second repository. The goal is to let a standalone checkout run its
own tests and keep host integration available through local configuration.

ClewKit now runs pytest independently. Set the GitHub Actions repository
variable `CLEW_HOST_REPOSITORY` to an accessible `owner/repository` to
include the host suite. CI checks it out alongside ClewKit as `host`.

Locally, use `../host`, put a trusted absolute checkout path in the ignored
`.clew-host` file, or set `CLEW_HOST_ROOT` to override both. The integration
fixture reads the package name from the project's pyproject.toml. Set
`CLEW_HOST_PACKAGE` when the import name differs. A compatible host supplies
the existing data, workflow, scenario replay and benchmark fixtures.
Run the PowerShell studies with `-HostRoot` when using a custom path.
Promptfoo derives the environment prefix from the hook package unless the
provider sets `envPrefix`.

The first local run with the configured host passed all 1,040 cases in
`tests/test_host_scenarios.py`, `tests/test_host_requests.py`,
`tests/test_matching_effects.py`, `tests/test_c1.py` and `tests/test_c2.py`.
The host remains optional and its integration helpers stay outside the wheel.
