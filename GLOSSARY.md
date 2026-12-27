# ClewKit glossary

Start with the first section to connect a host. The full glossary includes that
section and all entries below it. Optional public APIs are grouped by task.
Maintainers and agents should also read the internal terms. This describes the
current code. See the [layout and playback checklist](docs/design/layout-regressions.md) for regression cases.

## Minimum for a downstream host

- **Host** — Application that owns the UI and decides how to act on steps.
- **Scenario** — Human-written workflow that supplies reusable steps.
- **Scenario visibility** — Gherkin rules that control which ClewKit or host features discover a scenario.
- **Step** — One authored action or observation with optional checks.
- **Target** — Stable address that tells the host which control or row to use.
- **Action target** — Target that identifies where the user should interact.
- **Explanation target** — Target that directs attention after an action.
- **Fact** — Structured statement the host reports so ClewKit can check it.
- **Requires** — Facts that must hold before a step can run.
- **Results in** — Facts checked after a step to confirm its effect.
- **Driver** — Host adapter that executes steps and observes the live UI.
- **ObservedState** — Fresh host snapshot used to decide what to do next.
- **Pin** — User lock that limits what automation may change.
- **replay** — Runs one bound scenario in order and checks each step.

## Optional public APIs by task

### Author and load scenarios · C0–C2

- **Feature** — Gherkin file holding the readable workflow and examples.
- **Step anchor** — Comment that links a step ID to its layout entry.
- **Sidecar** — Companion layout YAML that supplies targets and widget changes.
- **Chunk** — Consecutive steps grouped so search can match a whole task.
- **Tip** — Text explaining what to do or where to look at a step.
- **Catalog** — Host registry of widget and element IDs used to lint targets.
- **Element** — Named part of a widget that a target can address.
- **Key** — Value that distinguishes one row from others in a list.
- **WidgetChange** — Declared visibility change for the host to apply.
- **WidgetChangeKind** — Chooses show, hide, collapse or expand for a widget.
- **next_to** — Optional placement hint the host may follow or ignore.
- **Placement** — Hint the tracker hands the driver beside the counted changes, even for an open panel.
- **Screen** — Visible and collapsed sets used to predict layout changes.
- **Visible** — Open widgets, including folded ones, used to detect closures.
- **Collapsed** — Open but folded widgets that may need expansion.
- **Selection** — Current IDs by kind, used to identify the active records.
- **PinScope** — Layout protects placement and visibility. All adds content.
- **Vocabulary** — Phrase rules that turn authored conditions into facts.
- **default_vocabulary** — Builds the standard phrase rules for a host to extend.
- **UnknownPhrase** — Signals a condition that no vocabulary rule can parse.
- **WILDCARD** — Accepts any value when a particular record is optional.
- **Slot** — Placeholder such as `<shot>` for data supplied at run time.
- **Examples** — Sample binding rows that let one outline run on several inputs.
- **Binding** — Concrete value that replaces a named scenario slot.
- **SlotResolver** — Host lookup that supplies values for unresolved slots.
- **slots_of** — Finds placeholders so callers know which values to supply.
- **resolve_bindings** — Combines input sources to obtain the required slot values.
- **bind_step** — Substitutes slot values into one reusable step.
- **bind_scenario** — Applies bindings across a workflow for a concrete run.
- **UnboundSlots** — Reports missing values before replay touches the UI.
- **check_scenario** — Collects loading problems for review before execution.
- **load_scenario** — Reads one feature and sidecar into a typed scenario.
- **load_library** — Loads a directory into scenarios keyed by relative path.
- **Diagnostic** — Locates an authoring problem so it can be fixed.
- **ScenarioError** — Carries loading failures when a scenario cannot be built.
- **LintReport** — Groups validation findings for scenario authors.
- **DriverError** — Reports an execution or observation failure to ClewKit.
- **NoRoom** — Driver error meaning no spot exists unless the user's own panels move.
- **allow_moves** — Step flag set after the user agreed to a temporary move.
- **kept_open** — Observed widgets the user reopened, whose optional fold or close is declined.
- **MissingRequirementHook** — Lets a host supply missing facts before replay retries.
- **OnProblem** — Controls how replay proceeds after a failed step.
- **StepStatus** — Identifies success or the reason a replay step failed.
- **StepOutcome** — Records one replay result and available UI snapshots.
- **ReplayReport** — Collects step outcomes so callers can inspect replay failures.

### Plan and run requests · C3–C6

- **Request** — User's original instruction sent to the host reasoner.
- **Intent** — One ordered goal used to search for matching steps.
- **Reasoner** — Host plugin that splits requests and ranks close matches.
- **itemize** — Splits a request into intents using host-provided logic.
- **judge** — Orders close candidates to help the planner break ties.
- **SearchIndex** — Saved search data used to find relevant scenario text.
- **IndexFormatError** — Reports an index format the loader cannot use.
- **Planner** — Searches the library for a route from the observed state.
- **plan_request** — Calls the reasoner to split text before planning a route.
- **plan** — Builds a route from intents that are already separated.
- **Plan** — Initial route combining curated steps and possible gaps.
- **PlannedStep** — One route entry carrying a scenario step or a gap.
- **StepKind** — Distinguishes guided work from a gap the host handles.
- **StepRole** — Records why a guided step or gap was added to a plan.
- **Guided** — Uses an authored step so the driver can act predictably.
- **Gap** — Unmatched intent or missing condition delegated to the host.
- **curated_fill** — Finds authored steps that supply a missing requirement.
- **GapRequest** — Carries intent, missing facts and pins for host assistance.
- **GapHook** — Callback allowing the tracker to request help during a run.
- **GapFiller** — Host plugin that handles an uncovered goal or missing fact.
- **GapFillResult** — Host outcome used alongside checks of observable facts.
- **Session** — Coordinates planning, tracking and gap filling across turns.
- **Turn** — Host direction to continue, pause, resume, revise, replace or abandon.
- **PlanTracker** — Observes the host to choose the next action or pause.
- **pin_conflicts** — Rechecks a step against live pins before a delayed action runs.
- **TrackerState** — Mutable progress for one run, including inserted steps.
- **TrackedStep** — Pairs a planned entry with its progress during execution.
- **StepProgress** — Marks how far a single tracked step has progressed.
- **PlanStatus** — Indicates whether a run can advance or needs attention.
- **TrackerEvent** — Reports a decision or result for the host to present.
- **EventKind** — Classifies tracker messages so the host can handle each one.
- **Question** — Pending decision the host presents before proceeding.
- **QuestionKind** — Identifies which decision the user needs to make.
- **TrackingConfig** — Sets runtime rules for asking, waiting and repairing a plan.
- **ask_threshold** — Maximum widget changes allowed per step without asking.
- **Async fact** — Condition expected later so the tracker knows to wait.
- **Pause** — Suspend execution and keep progress until the user resumes.
- **Resume** — Rechecks live conditions before continuing a paused route.

### Interactive playback · C8

- **Player** — Advances a named scenario and coordinates playback controls.
- **HostPlugin** — Supplies scenarios, setup, driver and snapshots to the player.
- **Checkpoint** — Host snapshot used to restore a previous playback position.
- **SettlingHost** — Optional host that can finish pending jobs during a jump.
- **ActionAnimator** — Host adapter that starts, finishes or cancels a visual action.
- **AnimationHandle** — Reports animation progress so the player knows when to commit.
- **OverlayController** — Connects playback controls to the player across toolkits.
- **OverlayView** — Collects display state for a playback widget to render.
- **StepRow** — Describes one step in the overlay's navigation list.
- **Cue** — Describes an action or look for the overlay to explain.
- **CUE_COLORS** — Supplies consistent colors for the overlay's visual cues.
- **PlayerOverlay** — Optional Qt widget for controlling interactive playback.
- **Browser bridge** — Connects browser controls to a running Python player.

### Search configuration and evaluation · C4, C7, C9

- **RankingConfig** — Configures retrieval, scoring and the route search limits.
- **FactorWeights** — Sets how strongly each signal influences route selection.
- **Fusion** — Chooses how candidate scores or ranks are combined.
- **Embedder** — Converts text to vectors so search can compare meanings.
- **beam_width** — Limits distinct partial paths kept at each intent position.
- **Case** — Pairs a test request with an expected route for comparison.
- **Guidance** — Chooses which scenario details an evaluated agent receives.
- **AgentRun** — Captures an agent's attempt so evaluation can score it.
- **evaluate** — Runs cases across variants and records comparable results.
- **weight_grid** — Generates weight combinations for a systematic comparison.
- **sweep** — Rescores cached candidates under different weight settings.
- **Model label** — Host-supplied identity used to group runs for comparison.
- **Route score** — Measures how closely the observed path follows the expected one.
- **ExpectedEnd** — Checks the final state against a case's required outcomes.
- **Gap judge** — Optional evaluator that assesses work outside curated steps.

### Scenarios the user makes · R0–R4

- **Recorder** — Rolling memory of actions the host or chatbot reports, with the state after each.
- **Record** — One reported action; carries its source and noise flags (`no_change`, `repeated`, `duplicate`).
- **Draft** — Reviewable scenario built from chosen records. Edits return a new draft.
- **Preview** — Exact `.feature` and `.layout.yaml` text a draft would save, plus problems; writes nothing.
- **generalize** — Turns concrete values in a draft into `<slots>` with an Examples row.
- **write_scenario** — Writes a scenario's two files into a folder (a convenience; hosts may store text anywhere).
- **parse_scenario** — Loads a scenario from its two texts, for hosts that keep no files.
- **parse_library** — Loads many scenarios from `{key: (feature, layout)}` texts.
- **Vocabulary.render** — Turns a fact back into the Gherkin phrase that parses to it.
- **load_libraries** — Loads any mix of scenario folders and search indexes; indexes bare folders in memory.
- **Libraries** — Result of `load_libraries`: scenarios, where each came from, and one combined index.
- **Step layout** — A user's saved screen for a step: panels to show, hide, collapse or expand, with an optional neighbor. It holds until a later step changes the panel. The scenario is not edited.
- **USER_PRIORITY** — Fixed priority of scenarios in the user's folder. The host can give shipped ones more.
- **SearchIndex.combine** — Merges several indexes into one; meaning scores need the same model throughout.
- **Planner.from_paths** — Builds a planner straight from folders and indexes.
- **Session.use_planner** — Swaps the planner between plans, e.g. after the user saves a scenario.
- **AuthoringTools** — The recording, draft, preview and save tools as JSON calls; one behaviour for every route.
- **ToolDef** — Plain tool definition (name, schema, handler) a host adds to its own MCP server or agent.
- **ToolFailure** — A tool call that cannot be done; the message says what to change.
- **folder_sink** — Sink that saves a scenario into a folder without replacing files.
- **Sink** — Host function that stores a finished scenario wherever it chooses.
- **describe_ui** — Tool that asks the host what is open and selected.
- **clew.mcp_server** — Ready-made MCP server for the authoring tools (needs the `mcp` package).

## Internals for maintainers and agents

### Tracking and planning · C2–C6

- **Drift** — Change in visible or collapsed sets since the last action.
- **Effective change** — Operation that alters the predicted visible or collapsed sets.
- **Adaptation** — Revises a step's widget changes to fit the live screen.
- **Tick** — One tracker decision cycle that executes at most one step.
- **Match** — Guided step chosen because it directly serves an intent.
- **Context** — Extra guided step kept to preserve a matched sequence.
- **Fill** — Guided step inserted to establish a required fact.
- **Requirement gap** — Requests a fact when no suitable curated fill was found.
- **Intent gap** — Delegates an unmatched goal with no known result facts.
- **StepKey** — Scenario key and step ID used to distinguish repeated names.
- **Library** — Lookup tables for steps, transitions and possible fact suppliers.
- **Dry execution** — Simulates an action so playback can animate before committing.
- **Resume offer** — Signals that a wait ended so the user can choose to return.

### Retrieval and scoring · C4, C7, C9

- **Document** — Indexed text for a scenario, chunk or step used in retrieval.
- **Fingerprint** — Scenario signature used to detect a stale search index.
- **BM25** — Scores keyword matches between an intent and indexed text.
- **Embedding** — Numeric text representation used to compare meanings.
- **Cosine similarity** — Compares vector directions to estimate semantic similarity.
- **Coverage** — Share of intent words matched to reject weak keyword hits.
- **Candidate** — Possible sequence scored for inclusion in the route.
- **Span** — Number of consecutive intents covered by one match.
- **UI continuity** — Rewards candidates that require fewer widget changes.
- **Followed** — Rewards steps that follow earlier choices in a scenario.
- **RRF** — Reciprocal rank fusion combines ranks across scoring factors.
- **Beam search** — Extends several partial routes to compare later consequences.
- **Pruning** — Drops weaker or equivalent partial routes to bound search work.
- **RankingTrace** — Records candidates and scores to explain a chosen path.
- **CachedStep** — Stores candidate evidence for offline weight comparisons.
- **Edit distance** — Counts insertions, deletions and substitutions between routes.
- **Hold-out** — Cases reserved to check whether tuning generalizes.
- **Information ladder** — Varies context across five levels to measure agent performance.

### host integration · Q2–Q7

- **ACP** — Agent Client Protocol connects chat and planning to an agent.
- **MCP** — Model Context Protocol exposes UI operations as callable tools.
- **A2UI** — Declarative component format for agent-generated displays.
- **Direct driver** — Calls the host in process to execute and observe steps.
- **MCP driver** — Uses the UI tool server to execute the same traversal remotely.
- **Scenario setup** — Host JSON that supplies starting data, dock layout and focus.
- **Viewport** — Visible portion of a list used to measure row visibility.
- **Fake clock** — Advances simulated jobs deterministically during tests.
