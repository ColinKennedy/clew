# Which features can see a scenario?

**Status: implemented on the local visibility branch, 2026-12-23.** The
[implementation record](scenario-visibility-plan.md#implementation-results)
tracks validation. The original parser check confirmed Gherkin could carry the
tags on a Feature, Scenario and Examples table.

## The problem

Every feature sees every scenario. A guided tour meant only for the scenario
picker is also indexed for search, listed in the agent's prompt, and collected
by pytest and unittest. The owner asked for per-feature visibility covering the
vector search, agentic runs, unit tests (including pytest and unittest
discovery) and the scenario widget in host apps, with one syntax for all
features.

A useful improvement lets an author write “picker only” once, in the scenario,
and have every feature obey it without its own setting.

## Syntax

Use a Gherkin tag. The loader ignores unrelated tags in scenario files.

```gherkin
@only:picker
Feature: Welcome tour
```

- `@only:a,b` means visible to these features and no others.
- `@hide:a,b` means visible everywhere except these features.
- No tag means visible everywhere, so existing files keep their behavior.
- Using both on one item is an error. So is an unknown name, because a typo
  would otherwise expose the scenario silently.
- The tag can sit on the Feature or Scenario, or on one `Examples` table to
  affect only its rows. A table can narrow what the scenario allows, never widen it.
  The plan limits tables to `test` and `agent` in the first version.

## Feature names

| Name | Controls |
|---|---|
| `search` | Matching a request: embeddings, keywords and example phrases together |
| `fill` | Borrowing a step to repair a missing requirement |
| `guide` | The task list `planning_guide` puts in the agent's prompt |
| `picker` | The scenario list in the player and host widgets |
| `test` | `discover_scenario_tests`, used by pytest and unittest |
| `agent` | `discover_agent_tests` and other agentic runs |
| `all` | Every name above. `@hide:all` marks a draft |
| `x-<name>` | A host's own feature, such as `x-docs`. ClewKit passes it through |

## Rules

- Visibility controls discovery. It is not access control. Loading a scenario
  by name still works.
- `clew lint`, `compare` and `audit-duplicates` always see everything, so a
  hidden scenario cannot rot unnoticed.
- Threshold tests and `clew evaluate` measure the planner, so they should see
  what the planner sees.
- App state, user role and app version do not belong here. Express those as
  `Given` requirements.

## Implementation

- `Scenario` carries the parsed visibility, and one shared
  `visible_to(library, name)` helper does the filtering. `load_library` keeps
  returning everything.
- Keyword, vector and phrase search use the searchable subset. The planner
  and tracker choose repair steps from the separate `fill` subset.
- `discover_agent_tests` calls `discover_scenario_tests`. The feature name must
  be passed through, or hiding a scenario from `test` also hides it from `agent`.
- The player filters its list and keeps explicit lookup available.
- `render_feature` writes the rules back and preserves Examples row order.
- Discovery traces report how many cases were filtered.

## Alternatives considered

- **A `visibility:` key in the layout sidecar.** The sidecar describes the
  screen, and it cannot address one Examples table.
- **Separate folders per feature.** Already possible, but a scenario visible to
  two of three features would need copying.
- **Per-step or per-chunk visibility.** Gherkin cannot tag steps. Left out until
  something concrete needs it.

## Decision

`search` and `guide` are independent. Lint warns when the guide advertises
a scenario search cannot find. Picker-only walkthroughs hide from both.
