# Implementation plan: scenario visibility

**Status: implementation in local review, 2026-12-23.** This implements the
[visibility proposal](scenario-visibility.md), which explains the problem, the
`@only:` / `@hide:` syntax and the names.

## Implementation results

- The first regression run found that the repair fixture's exact phrase
  took the existing verified-route handoff when the requirement was missing.
  A second run reached the ranked planner, where the one-scenario fixture
  scored below the default BM25 cutoff. With a lower cutoff in the fixture,
  the same request confirms that only a `fill`-visible scenario repairs the
  requirement. Clearing the fact while the user is away confirms the same behavior
  in the tracker.
- The index API applies visibility directly. When an artifact has otherwise
  unchanged scenarios that are now hidden, the loader reports the visibility
  change and rebuilds from eligible scenarios.
- Generated Gherkin fixtures cover built-in features, a host extension,
  independent replay and agent collectors, mixed Examples tables, and
  picker-only libraries. Run
  `uv run pytest -q tests/test_visibility.py tests/test_telemetry.py`.
- The first full regression run exposed two telemetry expectations. The
  player now filters when the host refreshes the library, avoiding extra spans
  on an overlay render. The guide test checks that its filter span is a child
  of the guide span.
- The follow-up suite passed with MCP enabled. `uv run --extra mcp pytest -q
  --ignore=tests/test_docs.py` reported 3,539 passes and 15 optional fixture
  skips. `uv run pytest -q tests/test_docs.py` passed all 30 checks.

## Done when

- A scenario tagged `@only:picker` appears in the player list and nowhere else:
  no search match, repair step, agent prompt, pytest or unittest case.
- An untagged library gives the same plans, test IDs and index fingerprints as
  before.
- A misspelled name fails to load, with the file and line.

## Decisions made for this plan

- **`search` and `guide` stay independent.** `clew lint` warns when a scenario is
  visible to `guide` but hidden from `search`. This was offered to the owner as
  the default and can still change. It affects step 5 only.
- **Examples tables accept only `test` and `agent` in the first version.** Other
  features work on whole scenarios. Any other name there is an error.
- **Tags on both Feature and Scenario are an error.** One place per file avoids
  having to define how they combine.
- **Other tags are ignored**, as today. Only `@only:` and `@hide:` are ours.
- **Filter where a feature reads the library, never in `load_library`.** Lint,
  compare and loading by name need the full set.

## Steps

Each step ends with passing tests and can be committed separately. Steps 3 to 6
depend on 1 and 2, but not on each other.

### 1. Data and the shared filter

- New `src/clew/visibility.py`: a `Feature` enum with the six built-in names
  (`all` is shorthand, not a member), a frozen `Visibility` value that answers
  `allows(name)`, a tag parser that returns errors, and
  `visible_to(library, name)`.
- Accept `x-<name>` for host features. Reject `x-` alone and empty lists.
- `Scenario` in `model.py` gains `visibility` (default: everywhere) and
  `example_visibility`, one entry per row. Put the value type where `model.py`
  can import it without a cycle.
- Leave visibility out of `scenario_fingerprint`. The set of indexed keys already
  changes when `search` visibility does, so existing indexes stay valid.

### 2. Read and write the tags

- `loader._parse_feature`: read tags from the Feature, Scenario and each Examples
  table. Report errors as `Diagnostic`s with the tag's line. `parse_library`
  shares this path, so text-only hosts get it too.
- `writer.render_feature`: write the tags back. It currently writes one Examples
  table, so rows with different visibility need one table per group, in order.
- Test a load, write, load round trip, including mixed Examples tables.

### 3. Planner: `search` and `fill`

- `Planner.__init__` keeps the full library in `self.lib`, because plans, sessions
  and explicit step references look steps up there.
- Filter for `search` in three places: `_usable`, `index.verify(...)` and the
  steps given to `PhraseIndex`. Missing the last one would let a hidden scenario
  match by its example phrases. `_usable` must also reject hidden scenarios found
  in an old index.
- Filter for `fill` when `Library` builds `producers`. The planner and the
  tracker both call `curated_fill`, so this covers both. Keep `content_widgets`
  built from every scenario, because pin checks rely on it.
- Build indexes from the `search` subset in `load_libraries`, `clew index`,
  `thresholds.py` and `examples/external_save/host.py`. `load_libraries` must also
  verify prebuilt indexes against that subset.
- `SearchIndex.build` refuses an empty library. Skip folders with nothing
  searchable, and say so in `Libraries.notes`. `Planner.from_paths` should then
  say that no scenario is visible to `search`.

### 4. Tests and agentic runs: `test` and `agent`

- `discover_scenario_tests` gains `visible_to="test"`. `None` disables filtering.
- `discover_agent_tests` passes `"agent"`, so hiding from `test` does not hide
  from `agent`.
- Drop hidden rows but keep the original row numbers. If row 0 is hidden, row 1
  is still `-example-1`.
- `unittest_suite` takes discovered cases, so it needs no change. Test it anyway.
- Record the number left out on the discovery span, and log it.
- `clew evaluate` and thresholds measure the planner, so step 3 covers them.
  Check that an expected path naming a hidden scenario gives a clear error.

### 5. `guide`, `picker` and lint

- `planning_guide` lists only scenarios visible to `guide`, including in its
  “and N more” count.
- `Player.state()` lists only scenarios visible to `picker`. `Player.load` still
  accepts any name. The Qt overlay reads that list, so it follows.
- `clew lint` gains the `guide` without `search` warning.
- `clew compare` reports visibility changes, since they alter what users can reach.

### 6. Public API, docs and telemetry

- `tach.toml`: expose what hosts need from `clew.visibility`, with a comment above
  the section. Then run `privata` and `deadcode src --tach-config tach.toml`.
- Host-drawn pickers must call `visible_to(library, "picker")` themselves. State
  this in `docs/playback.md`.
- Document the syntax and names in `docs/getting_started.md`, and discovery in
  `docs/testing.md`. Use complete, runnable files, as `tests/test_docs.py` requires.
- Update the scenario format in `AGENTS.md`, the terms in `GLOSSARY.md`, and the
  status in both design notes and the index.
- Add `clew.visibility.filter` with the feature name, kept count and hidden count,
  and cover it in `tests/test_telemetry.py`.

## Tests to add

All run without an LLM. Put them in `tests/test_visibility.py` unless a closer
file exists.

| Case | Expect |
|---|---|
| One scenario per feature name, tagged `@only:<name>` | Each feature sees exactly its own |
| Unknown name, both tags, empty list, tags on Feature and Scenario | Error at the right line |
| Hidden from `search`, request equals its `# example:` phrase | No match |
| Hidden from `search`, visible to `fill` | Never matched, still repairs a requirement |
| Hidden from `fill` | Not inserted by the planner, nor by the tracker after a screen change |
| Index built before a scenario was hidden | Warning, and no match |
| Folder where nothing is searchable | Player works, planner error is clear |
| Hidden from `test`, visible to `agent`, and the reverse | Separate pytest results |
| First Examples row hidden | Remaining IDs unchanged |
| Hidden from `picker` | Not listed, loads by name |

## Checking the work

Run these as separate commands at the same time, since none depends on another.
The docs tests alone took 73 seconds on 2026-12-22.

```powershell
uv run pytest tests/test_docs.py
uv run pytest --ignore=tests/test_docs.py
privata
deadcode src --tach-config tach.toml
```

## Risks

- **Overlap with uncommitted work.** On 2026-12-22 the branch
  `feat/pytest-agentic-discovery` had uncommitted edits to `pytest_plugin.py`,
  `evaluation.py`, `cli.py`, `tach.toml` and `tests/test_telemetry.py`, which this
  plan also touches. Commit those first.
- **A missed filter leaks silently.** The one-scenario-per-feature test is the
  guard. Extend it whenever a feature name is added.
- **Downstream discovery.** Hosts with their own widgets need to use the
  picker filter. Calls to `SearchIndex.build` apply search visibility directly.

## Left out

Per-step and per-chunk visibility, folder-wide defaults, and rules based on user
role or app version. Add them only when something concrete needs them.
