# Optional · Test your scenarios without an agent

Use the files from [the first lesson](README.md). This check fits in a
normal test run. It catches misspelled control names before you launch the
app, then tries each Examples row against a fresh instance of the host.

## Check the names your app supports

Save **`catalog.yaml`** at the project root. It is the same list your app
uses to build its controls; see [Widgets and the catalog](widgets.md). List stable names that your driver
understands. Values like `sh0040` come from your data and stay out of the catalog.

```yaml catalog.yaml
widgets:
  shot_list:
    elements: [row]
```

## Run the examples

Save **`check_shots.py`** and run `uv run python check_shots.py`. You should
see two case IDs. For pytest, call `discover_scenario_tests` at collection
time and parametrize on those cases. For unittest, pass the cases and a
replay callback to `clew.testing.unittest_suite`.

```python check_shots.py
from clew import Catalog, default_vocabulary
from clew.lint import lint
from clew.testing import discover_scenario_tests
from shots import ShotList

vocabulary = default_vocabulary()
vocabulary.define('shot "{code}" is active', "selected(shot={code})")
assert vocabulary.parse('shot "sh0040" is active') == vocabulary.parse('shot "sh0040" is selected')

checks = lint("scenarios", Catalog.load("catalog.yaml"), vocabulary=vocabulary)
assert checks.ok, checks.diagnostics
cases = discover_scenario_tests("scenarios", vocabulary=vocabulary)
assert len(cases) == 2
for case in cases:
    app = ShotList()
    report = case.replay(app)
    assert report.ok, report.problems
    assert app.selected == case.example_bindings["shot"]
    print(case.id)
```

The vocabulary extension is optional. It lets authors say “is active”
for the same fact the app already reports. Pass the same vocabulary to
loading, linting and planning when your features use custom phrases.

For a host with jobs, supply a clock you can advance in tests. Use the
`on_missing` replay callback to advance it when a required result is due.
