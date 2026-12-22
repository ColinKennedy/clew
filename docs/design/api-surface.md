# Public API surface: review and recommendations

Status: some recommendations are applied. The rest are open.

**Applied:**

- Drop `Reasoner` and `Planner.from_files`.
- Hide `_Lock`, `query_vectors`, `_on_progress` and `_choice_hook` from public signatures.
- Group the `Session` view methods as `session.views` (`saved`, `previewed`, `restore`, `show`, `restore_preview`,
  `clear`, `supported`, `previews_supported`).
- Drop `Session.start` and keep `start_plan`.
- Remove the host's `clew.telemetry` imports and take telemetry off the public list.
- Correct `tach.toml` (section 1). Restoring `source_roots` also uncovered nine `deadcode` findings that the cut-off
  header had hidden. They are fixed.

**Open:** everything else, including the rest of section 2, the plugin contracts in section 3, the hidden `choose`
hook, and section 5.

Counts and usage below describe the code before this work (commit 367531a, with the host's working copy).

## The request

The owner's note, from the host's `TODO.local.md`:

> - Check API boundaries and signatures and snippets
> - TODO: looks like tach.toml exposes too much public stuff. Justify the existence of every class and function
>   and look for ways to consolidate so there's less API surface area

The first follow-up was to recommend changes without making any. The owner has since approved the items listed above.

**Summary:** the public API is listed in two places that disagree. Several groups of names have no outside user
and can become internal. The planner and session have overlapping entry points that can go. The AI plugin contracts can
shrink a little, but `Judge` and `BatchJudge` do different jobs and should stay separate.

## How usage was measured

Every name in `tach.toml` and in `clew/__init__.__all__` was counted where it is imported: host
(`src`, `scenario_tests`, `checks`, `benchmarks`, `tests`), the Python blocks in clewkit's `docs/`, clewkit's
tests, and clewkit's own `src`. "No outside user" below means neither host nor the docs use the name. A name the
docs tell readers to call counts as used, even without an import line.

## Checks that already pass

- `uv run pytest tests/test_docs.py`: 25 passed.
- The pytest and unittest snippets in AGENTS.md match the current signatures of `discover_scenario_tests`,
  `unittest_suite`, `ScenarioTest.replay` and `ReplayReport.ok`.
- `privata` and `deadcode src --tach-config tach.toml` both pass with the current list. They don't pass once the
  section 2 names are removed (see section 2).

## 1. Fix the API list itself

- **The `tach.toml` header is broken.** Commit ef49101 cut the header comment off mid-sentence ("`source_roots`
  and `") and deleted `source_roots = ["src"]`. Restore both from the version before that commit.
- **There are two lists of public names, and they disagree.** `__all__` has 98 names and `tach.toml` has
  111. 48 names (not counting `__version__`) are in `__all__` but not in `tach.toml`. 13 names that host imports are
  missing from `tach.toml`. Eight of those are in `__all__`, and five are in neither list: `loader.find_scenarios`,
  `loader.parse_library`, `ranking.Library`, `mcp_server.register` and `mcp_server.register_planning`.
  Make `tach.toml` the single source of truth: it should list every name a host may import, including types that
  appear in public signatures (for example `SlotResolver`, `MissingRequirementHook`, `GapHook`, `Question`,
  `TrackedStep`, `TrackerState` and `LintReport`). `__all__` then becomes the core subset of that list.
- **Add the names host really imports:** `plugins.NoRoom`, `plugins.GapFiller`, `model.WidgetChange`,
  `model.Placement`, `authoring.AuthoringTools`, `authoring.ToolFailure`, `authoring.folder_sink`,
  `recording.Recorder`, `loader.find_scenarios`, `mcp_server.register` and `mcp_server.register_planning`. Also
  add `bridge.BridgeServer`, which `docs/overlays.md` uses.
- **A known leak:** the host's `benchmarks/fast_path_fixtures.py` imports `loader.parse_library` and
  `ranking.Library`, which are internal. Either give benchmarks a public helper (for example, build a library from
  feature text) or list them with a comment saying they are benchmark-only.

## 2. Make these internal (no outside user)

| Names | Reason |
|---|---|
| `bench.BenchReport`, `bench.bench`, `bench.markdown` | Only the `clew bench` command uses them |
| `config.DEFAULT_CATEGORIES`, `config.EXPERIMENTAL_CATEGORIES` | Used only inside clewkit and its tests |
| `run_scoring.grade_run` | Only the CLI (`clew grade`) uses it |
| `schemes.check_target`, `schemes.handler`, `schemes.parse_reference`, `pyscheme.PythonScheme`, `qml.QmlDiagnostic` | Used by lint and tests. Keep `schemes.Reference` and `schemes.SchemeDiagnostic`, because outside scheme plugins need them |
| All of `telemetry.*` | Helpers for clewkit's own code. AGENTS.md says the host owns OpenTelemetry. The host imports `span` in `acp/chat.py` and `acp/prompt.py`; the owner decided to remove those imports |
| `planning.plan` (the module-level function) | A one-line wrapper around `Planner(...).plan(...)`, used by one test |
| `ranking.curated_fill`, `binding.resolve_bindings`, `model.WILDCARD`, `loader.check_scenario`, `libraries.load_libraries`, `libraries.Libraries` | In `__all__`, but nobody outside clewkit imports them, and no public signature needs them |
| `loader.load_scenario` | Only tests use it. Remove, or keep only if it is meant as an authoring tool and gets documented |

Two groups that look unused must stay public, because the docs tell users to call them:

- `evaluation.ranker_weight_effects` (`docs/evaluation.md`), with its result types `RankerWeightPoint` and
  `RankerCaseResult`.
- `phrases.suggest_phrases` (`docs/planning.md`).

**This is more than a list edit.** A trial in a scratch copy removed an earlier version of this table's names from
`tach.toml`, including the two groups above. Both checks failed:

- `privata` said `ranker_weight_effects` could be made private.
- `deadcode` reported the `weight` and `user_inputs` fields in `evaluation.py` as never used.

Keeping the ranker names listed should avoid the first failure. Run both checks after each removal, and expect to
rename, delete or annotate names in `src` as well.

## 3. Trim the AI plugin contracts

Today there are six judge and itemizer contracts plus two data classes: `Itemizer`, `GuidedItemizer`, `Judge`,
`GuidedJudge`, `BatchJudge`, `Reasoner`, `JudgeBatch` and `JudgeQuestion`.

- **Drop `Reasoner`** (applied). One object can be passed as both `itemizer=` and `judge=`.
- **Keep `Judge` and `BatchJudge` separate.** They do different jobs:
  - `judge` ranks close candidates for one intent, and clewkit adds that ranking to its own scores.
  - `judge_batch` picks one candidate per question. A single `-1` declines the whole request.
  - Having a batch judge is also what allows `batched` and `ai` matching, so merging them would change which modes a
    the host supports.
- **Fold `GuidedJudge` into `Judge`** as `judge(intent, candidates, feedback=None)`. Existing judges need the new
  argument, so the host and `clew.local_llm.LocalLLM` must change at the same time.
- **Merge `GuidedItemizer` into `Itemizer` only with another way to signal support for feedback.** clewkit checks for
  `itemize_guided` to decide whether a correction can produce new intents. Without it, a retry keeps the same intents.
  A plain `feedback=None` argument would hide whether the plugin uses it.
- **Keep `SlotGapFiller` separate.** Python protocols can't have optional methods. Adding `resolve_slots` to
  `GapFiller` would mean fillers without it no longer match.
- **Settle the hidden `choose` hook.** `session.py` has a private `_Chooser` protocol. If the host's gap filler has a
  `choose(slot, intent, state)` method, `Session` calls it to pick a value instead of calling `fill`. The host's
  `AcpGapFiller` relies on this. `docs/planning.md` describes the method, but not the protocol behind it, and the
  protocol is in neither API list. Either move it to `clew.plugins` under a public name, or remove the hook. Making it
  public is the smaller change, because removing it breaks the host and the documented example.

## 4. Fix signatures

- **Private types in public signatures.** `Planner.plan(locks: Sequence[_Lock])` exposes a private type, and
  `PlanTracker(...)` takes `_on_progress` and `_choice_hook`. Either move them behind an internal factory or make
  them public properly. (Applied: hidden.)
- **`query_vectors` (a numpy array) on `Planner.plan` and `Planner.plan_request`.** This leaks how the index works
  inside. Move it to an internal method. `evaluation.py` passes cached vectors, so it needs that internal route.
  (Applied.)
- **`Planner.from_files` and `Planner.from_paths` overlap.** Keep `from_paths`, which already handles a folder with
  or without a prebuilt index. The CLI and the docs use `from_files` and need updating. One difference: `from_files`
  warned when the index was out of date, while `from_paths` raises `IndexFormatError`. `clew evaluate` and `clew bench`
  now stop and say to rebuild the index. (Applied.)
- **`Session` has three ways to start a plan:** `start`, `start_plan`, and `propose` followed by `approve`. Drop
  `start`, which only plans the request and calls `start_plan`. Keep `start_plan` public: host plans first, works
  out slot values from that plan, then starts it, and `start(request)` can't do that. `docs/planning.md` uses
  `start_plan` too. (Applied.)
- **`Session` has 32 public methods, and `PlanTools` mirrors about 20 of them.** The view-history methods
  (`view_step`, `restore_step_view`, `restore_view`, `saved_views`, `viewed_steps`, `clear_views`,
  `supports_views`) move to a `session.views` object. This groups names rather than removing them. (Applied.)

## 5. Smaller merges to consider

- **`local_llm`:** most hosts need only `from_env` and `LocalLLM`. `ChatBackend`, `OpenAICompatBackend` and
  `LlamaCppBackend` can stay public for custom servers, but could be documented as advanced.
- **`evaluation`:** 14 names, and the host uses most of them from one script. The result types (`Result`,
  `SweepResult`) are fine. `label_name` and `factor_effects` could become methods on the result types.

## Suggested order

1. Done: the applied changes listed under Status, with the matching host changes.
2. The rest of section 2, running `privata` and `deadcode` after each group.
3. The `choose` hook, then folding `GuidedJudge` into `Judge`, together with the matching host changes.
4. The `Itemizer` merge, only if there is a clear way to signal feedback support. Then section 5.

## Appendix: every public name

This covers every name in `tach.toml` and in `__all__`. Columns: **Q** is the number of host files that import
the name, **D** says whether the docs import it, and **T** is the number of clewkit test files that use it.

Verdicts:

- **Keep:** a host or the docs use it.
- **Contract:** a host implements it. The host doesn't import it because Python checks protocols by shape, but it
  is the interface.
- **Signature type:** it appears in a public signature or a public attribute, so hosts may need it for type
  annotations.
- **Internal:** stop listing it. It stays importable but can change freely.
- **Merge** or **Drop:** see section 3.

### Configuration and evaluation (`clew.config`, `clew.evaluation`, `clew.matrix`, `clew.bench`, `clew.run_scoring`, `clew.plotting`)

| Name | Q | D | T | Verdict |
|---|---|---|---|---|
| `config.RankingConfig` | 6 | yes | 19 | Keep |
| `config.Matching` | 0 | no | 0 | Signature type (`Session`, `Planner`, `PlanTools`) |
| `config.FactorWeights`, `config.Fusion` | 0 | no | 2 | Signature type (fields of `RankingConfig`) |
| `config.weight_grid` | 1 | yes | 2 | Keep |
| `config.DEFAULT_CATEGORIES`, `config.EXPERIMENTAL_CATEGORIES` | 0 | no | 1 | Internal |
| `evaluation.AgentRun`, `Case`, `Guidance`, `load_cases`, `evaluate`, `sweep`, `write_json` | 1–5 | yes | 2–5 | Keep |
| `evaluation.Result`, `evaluation.SweepResult` | 1 | no | 0–1 | Keep (result types) |
| `evaluation.factor_effects`, `evaluation.label_name` | 1 | no | 1 | Keep for now. Could become methods on the result types |
| `evaluation.ranker_weight_effects` | 0 | yes | 3 | Keep (documented) |
| `evaluation.RankerCaseResult`, `RankerWeightPoint` | 0 | no | 0 | Signature types (what `ranker_weight_effects` returns) |
| `matrix.Condition`, `conditions`, `run_matrix` | 1 | no | 0–1 | Keep |
| `bench.BenchReport`, `bench`, `markdown` | 0 | no | 0–1 | Internal (CLI only) |
| `run_scoring.RunEvent`, `RunRecord`, `RunState`, `record_state` | 1–3 | partly | 0–1 | Keep |
| `run_scoring.grade_run` | 0 | no | 1 | Internal (CLI only) |
| `plotting.try_plot` | 1 | no | 2 | Keep |

### Scenarios, loading and authoring (`clew.model`, `clew.loader`, `clew.lint`, `clew.schemes`, `clew.vocabulary`, `clew.binding`, `clew.writer`, `clew.recording`, `clew.authoring`, `clew.libraries`, `clew.index`)

| Name | Q | D | T | Verdict |
|---|---|---|---|---|
| `model.Fact`, `ObservedState`, `Pin`, `PinScope`, `Scenario`, `Step`, `Target` | 2–9 | mostly | 5–28 | Keep |
| `model.Screen`, `model.WidgetChangeKind` | 1–2 | no | 3–9 | Keep |
| `model.WidgetChange`, `model.Placement` | 1 | no | 2–9 | Keep. Add to `tach.toml` |
| `model.Chunk` | 0 | no | 3 | Signature type (`Scenario.chunks`) |
| `model.WILDCARD` | 0 | no | 0 | Internal |
| `loader.load_library` | 14 | yes | 14 | Keep |
| `loader.find_scenarios` | 1 | no | 0 | Keep. Add to `tach.toml` |
| `loader.parse_library`, `ranking.Library` | 1 | no | – | Known leak (host benchmarks). See section 1 |
| `loader.ScenarioError`, `loader.Diagnostic` | 0 | no | 0–3 | Signature types (errors and lint results) |
| `loader.load_scenario` | 0 | no | 6 | Tests only. Remove or document |
| `loader.check_scenario` | 0 | no | 1 | Internal |
| `lint.lint`, `lint.Catalog` | 1–2 | yes | 3–4 | Keep |
| `lint.LintReport` | 0 | no | 0 | Signature type (return of `lint`) |
| `schemes.Reference`, `schemes.SchemeDiagnostic` | 0 | no | 0 | Contract for outside scheme plugins |
| `schemes.check_target`, `handler`, `parse_reference` | 0 | no | 1–2 | Internal |
| `pyscheme.PythonScheme`, `qml.QmlDiagnostic` | 0 | no | 1 | Internal (loaded through entry points) |
| `qml.QmlScheme` | 1 | no | 1 | Keep |
| `vocabulary.default_vocabulary` | 0 | yes | 3 | Keep |
| `vocabulary.Vocabulary`, `vocabulary.UnknownPhrase` | 0 | no | 1 | Signature types (`load_library(vocabulary=)` and its error) |
| `binding.bind_scenario`, `bind_step`, `slots_of` | 0 | no | 1–2 | Internal, unless authoring tools need them. |
| `binding.SlotResolver`, `binding.UnboundSlots` | 0 | no | 0–1 | Signature types (`ScenarioTest.replay` and its error) |
| `binding.resolve_bindings` | 0 | no | 0 | Internal |
| `writer.write_scenario`, `writer.WriteError` | 0 | no | 1–3 | Internal, unless hosts save reviewed recordings themselves |
| `recording.Recorder` | 1 | no | 2 | Keep. Add to `tach.toml` |
| `recording.Draft`, `Preview`, `Record` | 0 | no | 0 | Signature types (what `Recorder` returns) |
| `authoring.AuthoringTools`, `ToolFailure`, `folder_sink` | 1–3 | no | 2–5 | Keep. Add to `tach.toml` |
| `authoring.ToolDef` | 0 | no | 0 | Signature type (`PlanTools.definitions`) |
| `libraries.load_libraries`, `libraries.Libraries` | 0 | no | 0–1 | Internal (`Planner.from_paths` covers it) |
| `index.SearchIndex` | 8 | yes | 20 | Keep |
| `index.Embedder`, `index.IndexFormatError` | 0 | no | 2 | Signature types (index loading and its error) |

### Planning, sessions and tracking (`clew.planning`, `clew.session`, `clew.plan_tools`, `clew.tracking`, `clew.phrases`, `clew.ranking`, `clew.mcp_server`)

| Name | Q | D | T | Verdict |
|---|---|---|---|---|
| `planning.Planner` | 8 | yes | 19 | Keep. Fix its signatures (section 4) |
| `planning.Plan`, `PlannedStep`, `StepKind`, `StepRole` | 3 | no | 5–6 | Keep |
| `planning.Rejection` | 0 | no | 1 | Signature type (`Plan.rejections`) |
| `planning.plan` | 0 | no | 1 | Internal (one-line wrapper) |
| `ranking.curated_fill` | 0 | no | 1 | Internal |
| `session.Session`, `session.Turn` | 2–4 | yes | 6–14 | Keep. Simplify `Session` (section 4) |
| `session.Proposal` | 0 | no | 0 | Signature type (return of `Session.propose`) |
| `plan_tools.PlanTools` | 3 | yes | 8 | Keep |
| `mcp_server.register`, `register_planning` | 1–2 | no | – | Keep. Add to `tach.toml` |
| `tracking.PlanTracker`, `PlanStatus`, `EventKind`, `QuestionKind`, `StepProgress`, `TrackerEvent`, `TrackingConfig` | 1–9 | partly | 0–16 | Keep |
| `tracking.TrackerState`, `TrackedStep`, `Question`, `GapRequest`, `GapHook` | 0 | no | 0–6 | Signature types (tracker state, `Session.pending_gap`, the `PlanTracker` hook). Add to `tach.toml` |
| `phrases.PhraseMatch`, `PhraseResolution` | 1 | yes | 3–6 | Keep |
| `phrases.PhraseResolver` | 0 | no | 1 | Contract (`Planner(resolve_phrase=)`) |
| `phrases.suggest_phrases` | 0 | yes | 2 | Keep (documented) |

### Plugins (`clew.plugins`)

| Name | Q | D | T | Verdict |
|---|---|---|---|---|
| `Driver`, `DriverError`, `NoRoom` | 1–4 | partly | 1–4 | Keep. Add `NoRoom` to `tach.toml` |
| `GapFiller`, `GapFillResult` | 1–4 | partly | 2–8 | Keep. Add `GapFiller` to `tach.toml` |
| `SlotGapFiller`, `SlotFillRequest`, `SlotFillResult` | 0–1 | no | 0–3 | Contract. Keep separate from `GapFiller` (section 3) |
| `TurnClassifier` | 0 | no | 1 | Contract |
| `ViewProvider` | 0 | no | 0 | Contract (`Session(views=)`). The host implements it in `integration/history.py` |
| `Feedback` | 1 | no | 2 | Keep |
| `Itemizer`, `GuidedItemizer` | 0 | no | 0–1 | Contract. Merge only with a way to signal feedback support |
| `Judge`, `BatchJudge`, `JudgeBatch`, `JudgeQuestion` | 0–1 | no | 0–1 | Contract. Keep `Judge` and `BatchJudge` separate |
| `GuidedJudge` | 0 | no | 0–1 | Merge into `Judge` |
| `Reasoner` | 0 | no | 1 | Drop (applied) |
| `session._Chooser` | 0 | no | 0 | Hidden contract, in neither list. The host and the docs implement `choose` by shape. Make public or remove |

### Players, overlays and other extras (`clew.playback`, `clew.overlay.qt`, `clew.qt`, `clew.bridge`, `clew.replay`, `clew.testing`, `clew.local_llm`, `clew.telemetry`)

| Name | Q | D | T | Verdict |
|---|---|---|---|---|
| `playback.Player`, `ActionAnimator`, `AnimationHandle`, `Checkpoint` | 1 | partly | 0–5 | Keep |
| `overlay.qt.PlayerOverlay`, `qt.QML_IMPORT_DIR` | 1 | yes | 1–2 | Keep |
| `bridge.BridgeServer` | 0 | yes | – | Keep. Add to `tach.toml` |
| `replay.replay`, `replay.ReplayReport` | 2–3 | partly | 1–3 | Keep |
| `replay.StepOutcome`, `StepStatus`, `OnProblem`, `MissingRequirementHook` | 0 | no | 0–2 | Signature types (`ReplayReport` fields and `replay` arguments) |
| `testing.ScenarioTest`, `discover_scenario_tests`, `unittest_suite` | 1–3 | yes | 1–2 | Keep |
| `local_llm.from_env` | 2 | no | 1 | Keep |
| `local_llm.LocalLLM` | 0 | no | 2 | Keep (documented extra) |
| `local_llm.ChatBackend`, `OpenAICompatBackend`, `LlamaCppBackend` | 0 | no | 0–1 | Keep as advanced: needed to build a `LocalLLM` by hand |
| `telemetry.span` | 2 | no | 1 | Internal, once the host's imports are removed |
| `telemetry.traced`, `annotate`, `state_change`, `extract_context`, `configure_from_env` | 0 | no | 0–1 | Internal |
