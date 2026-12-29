# Optional · Test your scenarios without an agent

Use the files from [the first lesson](README.md). This check fits in a
normal test run. It catches misspelled control names before you launch the
app, then tries each Examples row against a fresh instance of the host.

## Check the names your app supports

Save **`catalog.yaml`** at the project root. It is the same list your app
uses to build its controls; see [Widgets and the catalog](widgets.md). List stable names that your driver
understands. Values like `doc040` come from your data and stay out of the catalog.

```yaml catalog.yaml
widgets:
  file_list:
    elements: [row]
```

## Run the examples

Save **`check_files.py`** and run `uv run python check_files.py`. You should
see two case IDs. For pytest, call `discover_scenario_tests` at collection
time and parametrize on those cases. For unittest, pass the cases and a
replay callback to `clew.testing.unittest_suite`.

```python check_files.py
"""Lint the scenarios and replay each test case."""

from clew import Catalog, default_vocabulary
from clew.lint import lint
from clew.testing import discover_scenario_tests
from files import FileList

vocabulary = default_vocabulary()
vocabulary.define('file "{code}" is active', "selected(file={code})")
assert vocabulary.parse('file "doc040" is active') == vocabulary.parse('file "doc040" is selected')

checks = lint("scenarios", Catalog.load("catalog.yaml"), vocabulary=vocabulary)
assert checks.ok, checks.diagnostics
cases = discover_scenario_tests("scenarios", vocabulary=vocabulary)
assert len(cases) == 2
for case in cases:
    app = FileList()
    report = case.replay(app)
    assert report.ok, report.problems
    assert app.selected == case.example_bindings["file"]
    print(case.id)
```

The vocabulary extension is optional. It lets authors say “is active”
for the same fact the app already reports. Pass the same vocabulary to
loading, linting and planning when your features use custom phrases.

For a host with jobs, supply a clock you can advance in tests. Use the
`on_missing` replay callback to advance it when a required result is due.

## Collect headless replays in pytest or unittest

`discover_scenario_tests` uses `test` visibility for both runners. The agentic
pytest plugin uses `agent` visibility independently. Hidden Examples rows
keep their original row numbers, so filtering preserves the IDs of the rows
that remain. Pass `visible_to=None` to `discover_scenario_tests` to collect every
scenario and row for an explicit full-library run.

Install with `pip install "clewkit[pytest]"` for pytest. The base package
already includes `clew.testing` and works with Python's built-in unittest.
Save **`test_replay.py`** beside `files.py`. Both runners below use the same
cases. Choose one runner per invocation.

```python test_replay.py
"""Run the scenario tests with unittest."""

import unittest
from pathlib import Path

from clew.testing import ScenarioTest, discover_scenario_tests, unittest_suite
from files import FileList

cases = discover_scenario_tests(Path(__file__).parent / "scenarios", pattern="open_*")


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Add one test per scenario case."""
    tests.addTests(unittest_suite(cases, lambda case: case.replay(FileList())))
    return tests


try:
    import pytest
except ImportError:
    pass
else:
    @pytest.mark.parametrize("case", cases, ids=[case.id for case in cases])
    def test_replay(case: ScenarioTest) -> None:
        """Replay one scenario case on the file list."""
        report = case.replay(FileList())
        assert report.ok, str(report)
```

Run `python -m unittest test_replay` or `pytest test_replay.py`.
Use `pytest --collect-only -q test_replay.py` to list IDs or
`pytest "test_replay.py::test_replay[open_file-example-1]"` for the second row.
Discovery matches relative file stems against the glob, loads the feature and
layout sidecar and returns a case for each plain scenario or Examples row.
Each replay gets a fresh app. To compare agent guidance on those rows, see
[Collect agent attempts in pytest](evaluation.md#collect-agent-attempts-in-pytest).
