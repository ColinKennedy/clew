# clewkit build plan

Concepts and decisions are in [AGENTS.md](AGENTS.md). Milestones are in order. Each one ends with a "done when" check.

The core plans and verifies guided paths using host-supplied scenarios, target IDs and observations. The
host owns the entry point, rendering and layout, including where generated surfaces appear and how users
answer questions. The host is a reference consumer and integration testbed. The package and its public
interfaces work independently of that checkout.

For panel and scrolling changes, use the [regression checklist](docs/design/layout-regressions.md). See [GLOSSARY.md](GLOSSARY.md) for consumer and maintainer terms.

**Defaults:** Python 3.11 or newer, `uv`, package import name `clew` (distribution `clewkit`), the official `gherkin` parser,
`bm25s` for keyword search, `fastembed` (small model) for meaning search, `pytest`, matplotlib, promptfoo (Node) for
prompt variants.

---

## Optional saved views for MCP planning

[Design and rationale](docs/design/plan-view-restore.md) · [Host guide](docs/planning.md)

A user can continue from a changed screen or explicitly revisit a previous
view. Continuing already uses live observations. Only revisiting needs storage.

- [x] V1. Add an optional session provider and track handles at step completion.
  Preserve history across repairs and revisions. Release it on replacement,
  abandonment and shutdown. Keep observation independent of capture.
- [x] V2. Advertise one restore tool only for sessions with a provider.
  Report available views, handle refusals and trace provider operations.
- [x] V3. Connect the host card and MCP to one host provider. Keep layout,
  pin checks and GUI thread dispatch inside the application.
- [x] V4. Verify with an MCP-only consumer and executable host tutorial.
  Cover both provider configurations and run the QML integration tests.

Done when a user can leave step 3, continue from another screen without any
snapshot, or explicitly restore step 3 without executing it or moving progress.
A host that omits the provider keeps its existing tool list and responses.

## Status

| Milestone | Status |
|---|---|
| C0 | done |
| C1 | done |
| C2 | done |
| C3 | done |
| C4 | done |
| C5 | guided → A2UI gap → guided verified with offline ACP, including an A2UI form that supplies a missing fact |
| C6 | all seven detour cases pass through both host drivers with zero pin violations and unasked snap-backs |
| C7 | offline ACP matched all three cases at all five information levels. Claude quota blocked live verification. |
| C8 | done. Player, Qt overlay (drives host Q7) and browser bridge + demo on the real Player. |
| C9 | `weight_grid`, `clew sweep --grid`, opt-in plots, and agent/model labels on results and cached traces with a per-model sweep. The host runs two codex models live and writes the model × weights report. |
| R0–R4 | built, uncommitted: recorder, drafts and preview, writer, text loading, `load_libraries`, authoring tools, `clew.mcp_server`. The host supplies R3. |
| F1–F4 | implemented, see [layout and playback checks](docs/design/layout-regressions.md): `Step.placements` (hints are host information, never tracker decisions), `NoRoom` + `QuestionKind.NO_ROOM` + `Step.allow_moves`, `ObservedState.kept_open`, `PlanTracker.pin_conflicts` (delayed actions recheck pins), and a forward jump now runs every step during animation. |

---

## C0. Skeleton and interfaces

- `uv` project, `src/clew/`, pytest, lint/format config, `clew` CLI entry point.
- Core data model: `Scenario`, `Chunk`, `Step`, `Fact` (requires / results in), `Target` (action / explanation),
  `ObservedState` (visible and collapsed widgets, pins, selection, facts), `Pin` (`layout` | `all`).
- Plugin interfaces (typing Protocols, no implementations beyond test fakes):
  - `Driver`: execute a step or adapted step, and observe state.
  - `Itemizer` and `Judge`: itemize a request into intent steps, and judge between candidates (tiebreaker).
  - `GapFiller`: make a set of facts true under the given pins and intent. Returns when done.
  - `render_state` (optional, later).
- In-memory fake driver and fake reasoner for tests.

**Done when:** the package installs, the interfaces are typed, and a fake driver passes a smoke test.

Standalone verification builds the wheel and runs the core tests from a checkout without host.
The optional cross-repo scenario tests run when the reference app checkout is present.

## C1. Scenario loading and `clew lint`

- Parse `.feature` with step anchors (`# step: <id>`), doc-string tips, optional action and explanation.
- Parse `.layout.yaml`: `chunks`, `start`, per-step `action` / `explanation` / `show` / `hide` / `collapse` / `expand`,
  and `next_to` hints.
- Fact vocabulary: pattern-based step definitions that turn `shot "<shot>" is selected` into
  `selected(shot=<shot>)`. Unknown phrasing is a lint error.
- Data slots from `Examples`, kept as placeholders until bound.
- Visible-set replay: `start` + changes gives the visible and collapsed sets for every step.
- `clew lint`: anchor ↔ sidecar match, widget ids exist in the app's catalog (catalog passed in as a file),
  `action` ↔ `When` and `explanation` ↔ "looks at" agreement, slots match `Examples`, chunks consecutive, facts parse.

**Done when:** the host's `scenarios/` loads and lints clean, and broken fixtures produce the right errors.

## C2. Replay a named scenario with real data

- Bind data slots to real values (passed in by the host or resolved by the host's data lookup).
- Walk steps through a `Driver`: check *requires* against observed state before each step, and *results in*
  after it.
- Report per-step outcome: ok, requirement missing, or result not reached.

**Done when:** "open a shot" replays end to end against the fake driver, and against the host's in-process driver
once host Q4 is ready.

## C3. Plan tracking, detours and pins

- A plan is a list of steps tracked by **facts**, not a step counter.
- Each turn: observe, then pick one of: skip (already done), adapt in place, ask to resume, or pause (waiting on
  an async result, then notify when the result arrives).
- Adapt-vs-ask decision by widget change count, with a tunable threshold.
- Pins as hard constraints: filter or adapt steps that would touch them, never snap back through them, and ask
  when blocked.

**Done when:** fixture tests cover a user detour mid-plan, a step the user did on their own, an async wait with a
detour during it, and a pinned widget blocking a step.

## C4. Retrieval and ranking

- **Index build** (`clew index`): keyword index (bm25s), plus embeddings (fastembed) when a model is
  [asked for](docs/offline.md), over scenarios, chunks and steps,
  written as one versioned artifact per release. Loaded at runtime, never rebuilt there.
- Itemize via `Itemizer`. Retrieve at three levels (scenario, chunk, step) and prefer the longest good match.
- Requirement filter: *requires* vs previous *results in* (+ observed state). Gaps first try a curated step whose
  *results in* supplies the missing facts.
- Factors: keyword, meaning, UI continuity (change count vs actual screen), followed-before / same-chunk bonus,
  optional AI judge only when the top candidates are close.
- Weighted fusion with weights from config. Reject weak matches on raw scores **before** fusion.
- Whole-path beam search (beam width configurable).
- Every run can emit a **ranking trace** (all candidates, per-factor scores and ranks, chosen path) for C7.

**Done when:** multi-scenario fixture requests produce the expected step-ID paths, including a case where a
weaker first step wins because of a strong run after it, and ranking (without AI calls) runs in under 50 ms on
a 2-core VM-class machine.

## C5. Hybrid handoff

- Each plan step is labeled **guided** (clewkit runs it) or **gap** (low confidence, no match, or one missing
  requirement).
- Gaps go to the `GapFiller` with: facts to make true, intent text, pins. Afterwards, observe and verify. If it
  isn't verified, report it and continue or ask.
- A request with no usable matches becomes a single gap (all free AI).

**Done when:** a request mixing a covered workflow with an uncovered one runs guided → gap → guided against
host, and the gap's facts are verified.

The library calls the host's `Itemizer`, `Judge` and `GapFiller` interfaces. The host implements them with its ACP
client. The guided path calls the host's `Driver` with the step and its declarative targets. The driver
resolves and acts on those targets. The host may collect a reply through any interface and ask the session
to check the live facts again.

## C6. Detour management, end to end (with host Q6)

C3 builds the detour logic against fakes. This phase exercises it in a real host where the user moves through
guided steps, changes what they're looking at, and resumes the plan.

- **Host turn input:** the host routes requests as continue, detour, resume, start a new plan, or abandon.
  A detour pauses the plan while the host handles the unrelated request.
- **Plan state survives across requests and detours.** The host can present progress as done, current,
  paused or waiting.
- **Resume:** on user request or when the host presents an offer after an async result arrives. Re-observe first,
  skip steps the detour already completed, re-satisfy requirements through curated steps or the gap filler,
  and adapt the next step into the current view. Ask only when the change is large.
- **Detour kinds to cover:** hand-driven (the user clicks and re-docks), unrelated request in the host, detour during an async
  wait, a detour that completes the next step by accident, a detour that breaks a requirement (e.g. deselects
  the version), a pin set during the detour, and several detours in a row.
- **Seamlessness measures** (fed into C7): widgets changed on resume, number of "ask" prompts, steps redone,
  pin violations (must be 0), and snap-backs without asking (must be 0).

**Done when:** scripted detour simulations (Gherkin) for every detour kind above run against the host through both
drivers, each reaching the plan's final facts with zero pin violations and zero unasked snap-backs.

## C7. Agentic CI harness (local only)

- **Test cases in Gherkin:** user request (+ starting state, pins, optional detour events) → expected step-ID path.
- **Information ladder:** five levels from intent only to everything (AGENTS.md lists them).
- **Scoring:** edit distance between the actual and expected step-ID paths. AI judge only for gap steps.
- **Detour tests** injected mid-run, reusing C6's simulations and seamlessness measures.
- **Ranking cache:** store C4 ranking traces. `clew sweep` recombines factor weights over the cache with no AI calls,
  grading each step as if the earlier steps went the expected way. It never ships to the user runtime.
- Hold-out split, repeats per case, results as JSON.
- `clew plot`: matplotlib charts (score by weight combination, by ladder level, hold-out vs tuned).
- promptfoo provider wrapper for system-prompt variants.
- End-to-end runs (real agent through host) for the best few weight sets only.

**Done when:** one command runs the suite against the host, writes JSON results, and produces the charts. A weight
sweep over cached traces finishes in seconds.

From the host checkout, run `uv run --extra ci host-check --output .local/checks`.
The report contains ranking edit distances, a cached weight sweep, plots, and detour results for both
drivers. Add `--live` to run all five information levels through the configured ACP agent using the
top-ranked weights. Use `--repeats` to sample variation across agent runs.

`clew evaluate` can also run independently against a Gherkin fixture, a scenario directory and a built
index. `clew sweep` consumes its JSON cache and ranking config files. `clew plot` converts either JSON
report to a chart. The optional `--agent` and `--gap-judge` hooks take `MODULE:ATTR` values. The
`promptfoo/provider.mjs` provider takes `cwd`, `cases`, `scenarios`, `index`, `agent` and an optional
`level`. Run it from the host with `host.integration.evaluation:run_case` as the agent hook.

## C8. Interactive scenario playback and optional overlays (with host Q7)

- Define a toolkit-independent player and host plugin interface. The host supplies the scenario library,
  real or fake data bindings, UI setup, traversal driver, checkpoint capture and restore, and optional action
  animations. The host owns its layout and rendering choices, including dock positions and component visuals.
- Provide an opt-in Python overlay via `clewkit[qtpy]` for Qt hosts, including QML applications backed by Qt.
  Define a browser adapter against the same player commands and state, with a reusable overlay for vanilla
  JavaScript and React hosts. Keep Qt and browser UI dependencies optional.
- Give both overlays a searchable scenario picker, Start that becomes Next during playback, Previous,
  step selection, autoplay and speed controls. Forward jumps run every intervening step in order. Backward
  navigation restores a coherent host checkpoint so the user can play forward again.
- Reuse plan tracking to observe the live host before advancing. Apply verified action results, preserve
  pins, and allow users to interact with the host while the overlay is open. Define an animation lifecycle
  that lets a host show incremental actions, such as typing, then complete the current action atomically
  when Next is pressed and move on to the next step.
- Give the overlay an upper-left kebab drag handle and allow resizing. Animate it to a single handle
  about one second after the pointer leaves. Hover and click the handle to animate it open at its saved
  position and size.

**Done when:** the player has toolkit-independent tests for forward and backward navigation, detours and
interrupted animations. The Qt overlay drives host Q7, and the browser adapter drives a small host demo
through the same playback controls.

## C9. Host-tunable weights and the model axis

- **Weights belong to the host.** Every ranking factor weight and threshold is settable from the host at runtime
  (a `RankingConfig` passed in code, or a config file the host points at), not only inside clewkit's own CI.
  Hosts can run their own threshold tests with the same `evaluate` / `sweep` tools.
- **Graphing stays opt-in.** Plots need the optional extra (`clewkit[ci]`, matplotlib). Without it, results are
  still written as JSON and the CLI says how to enable plots.
- **The AI model is a tuning axis.** Evaluation results and the ranking cache record which agent and model
  produced them (itemizing, tiebreaker, gap filling). Live runs repeat per model. The offline weight sweep then
  runs per model on that model's cached traces, so the report shows score by model × weights. clewkit only
  records an opaque model label the host supplies; choosing and running models stays in the host (host
  passes the ACP agent and model).
- **promptfoo stays optional,** for comparing system-prompt variants across models in its viewer. Its provider
  passes the agent/model label through. Weight sweeps don't need promptfoo.

**Done when:** the host runs the live evaluation for two models, sweeps weights per model from the cache, and
produces a model × weights report (JSON always, plots with the extra) without changing clewkit code.

## Later / maybe

- `render_state` hook used in CI failure reports (expected vs actual sketches).

## R. Scenarios the user makes (R0–R4)

**Split of work.** ClewKit owns the *format* (loader, writer, vocabulary), the recorder, the draft/preview review step and the MCP tools. The host owns everything about *where*: where a saved scenario goes, when saving happens, how scenarios are found and loaded (files, a database, a backend server), and what "save as scenario" looks like. ClewKit never needs a file system to do its part; file helpers are conveniences.

**Decisions.** Retroactive: the recorder keeps a rolling log and the user says "make a scenario from what I just did". Records stay raw and noisy; sanitizing is a separate step the user reviews as a preview before anything is written. Wording is a template draft; the host's AI may rewrite it. Values stay concrete (`sh0040`) until `generalize()`. On a key clash the user's scenario is kept as `<source>/<key>`. User scenarios are badged. Those loaded as `user_folder` have a fixed priority over shipped copies, which the host can outrank; other folders are ranked neutrally ([decision](docs/design/personal-scenarios-and-step-layouts.md)). A search index is optional: folders are indexed in memory; a prebuilt index is recommended (better, faster) and used when given. An agent may save without confirmation; the save result carries the preview so a host can show it.

| Phase | What | Status |
|---|---|---|
| R0 | `Recorder`: the host reports action + state after; `describe()`, `draft(ids)`, `edit`/`drop`/`rename`/`generalize`, `preview()` | built |
| R1 | Writer: `render_feature`/`render_layout` (text, no files), `write_scenario` (convenience), `Vocabulary.render`; round-trips every fixture scenario | built |
| R2 | `load_libraries(*paths)`: scenario folders and index folders mixed; in-memory index when none; clash rename; `SearchIndex.combine`. To add: load from text (`parse_scenario(feature, layout)`) so a host with no files can build a library | built |
| R3 | ClewKit: `Planner.from_paths`, `Session.use_planner`, typing records collapse, chosen records are kept. The host (`integration/authoring.py`): every action forwarded to the recorder, the agent saves through the registered tools, a user folder (`--user-scenarios`, default `~/.host/scenarios`), the Scenarios box and chat planner read it, titles badged "· mine", the planner reloads after a save | built |
| R4 | `AuthoringTools` (`clew.authoring`): recording, drafts, preview and save as JSON tools; `definitions()` for any host's own MCP server or agent; `clew.mcp_server` (`register`, `build_server`, `python -m clew.mcp_server`) as the ready-made server (optional `mcp` package). Recording works the same from Python, host-forwarded or chatbot-reported (`source`), and via the `record_action` tool. Save goes through a host sink. To do: the host's "describe what is open" request | built (`describe_ui`; `catalog=` makes unknown widgets or elements a preview problem) |

Decided: the host forwarding every action is the best integration, and the chatbot reporting its own is also supported; both use the same `Recorder.record`, and a repeat report of one action is marked `duplicate`.

## Cross-repo validation

| clewkit milestone | host integration coverage |
|---|---|
| C0–C1 | `scenarios/` and the widget catalog file (Q3) |
| C2 | in-process driver (Q4) |
| C3 | async job and pinning (Q3) |
| C5 | ACP-backed `GapFiller` / `Itemizer` / `Judge` (Q4) |
| C6 | the hybrid chat flow (Q4) and detour support in the app (Q6) |
| C7 | both drivers, a larger scenario library (Q5) and detour simulations (Q6) |
| C8 | the host scenario overlay, host-defined layouts and action animations (Q7) |
| C9 | host weight config and live runs per ACP agent/model |

## Open questions / risks

- The fact vocabulary design (how small can it stay?) shapes everything after C1.
- Scenario coverage decides quality. Authoring cost is the main risk.
- Starting values for the reject threshold and beam width need tuning data from C7.
