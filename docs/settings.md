# Configure the planning tools

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

Choose when a plan starts, how users move through it and how Clew
matches requests. Start with the defaults unless your app needs a change.

[Auto-run](#auto-run-short-plans-over-mcp) · [Approval](#run-through-on-approval) ·
[Matching](#choose-matching-over-mcp) · [Ranking](#configure-ranking-over-mcp) ·
[UI preferences](#prefer-a-ui-route) · [Revisions](#revising-a-proposal-over-mcp)

To require approval but run the file picker immediately after approval,
save **`approval.py`** beside [`adopter.py`](chat.md#add-chat) and run
`uv run python approval.py`.

```python approval.py
"""Run a plan as soon as the user approves it."""

from adopter import connect
from files import FileList

app = FileList()
tools = connect(app)
tools.configure_auto_run(0)
tools.configure_run_on_approve(True)
tools.propose_plan("pull up doc050")
assert app.selected is None
tools.approve_plan()
assert app.selected == "doc050"
```

## Configure step navigation over MCP

Call `configure_navigation` with `{"previous_step_action": "view"}` to change
the plan card's Previous button for the current session. `show_plan` returns
the active value when there is a proposal or plan. The setting applies to the
current card and future plans in the same session until it changes or the
session ends.

| `previous_step_action` | What Previous does |
|---|---|
| `restore` (default) | Restore the earlier step's saved completed view. If unavailable, use its first preview, then an adaptive view. |
| `view` | Adapt the earlier step to the current screen. If the host has no preview callback, use a saved view when available. |

Previous can still retry a skipped step. Next uses the adaptive view when
revisiting steps and runs pending steps in order when following the plan.
Viewing or restoring a step preserves the plan's execution progress.

## Auto-run short plans over MCP

`propose_plan` automatically starts fully curated plans matched by a strong
scenario phrase when their step count is at or below the configured limit.
Approximate, ranked fallback and partially uncovered plans remain proposals.
The running plan stops at required user actions, unresolved values,
confirmations and other tracker blockers. Scenario example values are
treated as missing during auto-run.

Use `configure_auto_run` with `auto_run_max_steps` to set the inclusive limit
for subsequent proposals in the current planning session. It accepts
non-negative integers. The default is `1` and `0` requires review for every
plan. The setting lasts until changed or the planning session ends.

Look for an `auto_started` event in the `events` from `propose_plan`. If present,
use `plan.status`, `events` and `plan.question` to report the result or request
input. The plan remains inspectable and revisable. Otherwise, use the
proposal's review flow. Python hosts that need a draft can call
`Session.propose` directly.

## Run through on approval

Use `configure_run_on_approve` with the boolean `run_on_approve` to set
whether approval runs through the plan until completion or the first blocker.
The default is `false`, which keeps the host's normal approval behavior.
The setting applies to subsequent approvals in this planning session until
changed or the session ends. It has no step-count limit.

Pass `run_through` to `approve_plan` to override that setting for one
approval. `true` runs through, `false` uses normal approval behavior,
and omitting the argument uses the session default. Run-through stops for
required personal actions, missing values, confirmations and other blockers.

## Deny and re-approve a plan

Call `deny_plan` to stop the current approved plan and keep its applied UI
actions. The response contains `result.denied_plan`. Use `reapprove_plan` with
that positive integer only when the user explicitly re-approves the plan.
It restores saved progress and removes the ID from the denied list. A
stepwise host waits for the next action. Views are captured again from
the current workspace.

The optional `denied_plan` argument to `revise_plan` accepts the same
positive integer and applies only to that call. It creates a fresh
proposal without changing the denied plan or carrying its progress.
When omitted, revision targets the current proposal or approved plan.
If neither exists, it uses the most recently denied plan as a starting
point for a fresh proposal. Denied IDs are available for the planning
session and are cleared when the host clears the conversation.

## Choose matching over MCP

Use `configure_matching` with `{"default_matching":"batched"}` to change future
proposals and revisions in this session. Other sessions keep their own settings.
Changing the default leaves the current proposal and any running plan intact.
The setting lasts until you change it or the session ends.

| Value | How Clew handles a request |
|---|---|
| `classic` | The default. Check the full phrase and its declared result locally. An optional Itemizer can split unrelated requests and a Judge can break ties in ranked search. |
| `batched` | Keep confident phrase matches local. Split other requests locally and send all uncertain matches in one call to the batch judge. |
| `ai` | Also ask the batch judge to check confident matches, even if there is only one candidate. |

For “Please use AI for this. Open any file and get its latest version,” the
host can call `propose_plan` with
`{"request":"Open any file and get its latest version","matching":"ai"}`.
The next call uses the session default again. To retry an uncovered
one-step request with AI, call `revise_plan` with
`{"rejected_steps":[1],"matching":"ai"}`.
Use `"matching":"classic"` to select the default algorithm for one call.
Omit `matching` to use the session default. Only set a persistent preference
when the user requests it.

Both `batched` and `ai` use at most one AI request **for matching**. There is no
separate AI split, retry, or second round of tie-breaking. The host can still
resolve a missing record or fill a gap later. Clew can stop before asking
the judge when a requested record is invalid, no candidate exists, or a pin
blocks a known step. The proposal reports the effective `matching` mode and
whether `batch_called` is true.

The local splitter keeps quoted text together. It handles up to six parts
and requests of up to 1,024 characters. If it cannot handle the entire
request, it leaves it uncovered. A UI preference can choose between matching
examples on different surfaces. It cannot bypass the host's record checks.

For unfamiliar wording, Clew compares short groups of letters against the
existing examples and offers similar phrases to the judge. It skips a guess
that would simply add or drop words such as a condition. A similar phrase
can describe a different action. When `plan.matching.requires_review` is true, show the
suggested steps to the user and wait for approval before calling `approve_plan`.
In Python, `Session.start_plan` leaves such a plan in
`session.proposal` without running it. Call `Session.approve()` after review.
The host still checks record IDs and ownership. The judge cannot invent IDs,
edit note text or select a step outside the supplied choices.

**Host setup.** Pass a `BatchJudge` as `batch_judge=` to `Planner`
or `Planner.from_paths`. If your existing `judge` also implements `judge_batch`, Clew uses it automatically.
`clew.local_llm.LocalLLM` supports both jobs. A host that supplies only a
classic Judge gets a clear error when it requests either new mode.
Setting `max_judge_calls` or the judge weight to zero disables judging.

The plugin receives one `clew.JudgeBatch` with the full request, questions
and any revision feedback. With `batched`, a request can include three
actions yet need a decision on only the second. The answer array then has
one entry. With `ai`, all three choices go in the same batch. Each question
holds the intent and the candidate sequences of steps in order.
The optional `phrases` tuple gives the
particular wording for each run. `batch.prompt()` provides a ready-to-send
prompt. Return one zero-based index per question in order, for example
`[1, 0, 0]` for three questions. `-1` means none of the choices fit.
One rejection, malformed answer or failed call blocks the whole proposal.
A failed revision leaves the previous plan available for correction.

Python hosts can set `Session(..., default_matching="batched")`, call
`session.configure_matching("classic")`, or override `matching` on
`propose` and `revise`. The corresponding planner methods accept
the same override when used without a session.

## Configure ranking over MCP

Before proposing a plan, call `configure_ranking` on the planning server
with the full list of desired categories and any relative weight overrides.
For example, `{"categories":["keyword","meaning","ui","followed","selection_continuity"],"weights":{"selection_continuity":0.1}}`
adds one experimental signal to the defaults. The [category guide](evaluation.md#choose-ranking-categories)
describes the scores. To replace the ordinary UI score, try
`{"categories":["keyword","meaning","ui_disruption","followed"],"ui_costs":{"hide":3,"expand":0.5}}`.

The response lists the selected categories, resolved weights, any unavailable
meaning signal and any enabled operation costs. Omitted weights keep their
current values. The change affects this session until reconfigured or the
host replaces the planner. It does not write a config file. The host keeps
control of its plugins and thresholds.

Empty lists, duplicate or unknown names, weights for unselected categories,
invalid numbers and selections without a usable positive weight fail before
the planner changes. Pending proposals and running or paused plans keep
their settings. Call the tool while idle. Hosts can also call
`PlanTools.configure_ranking` directly.

## Prefer a UI route

Pass `ui_surfaces` to `Planner` or `Planner.from_paths`. Map the widget IDs
already used in your layouts to the surface names you expose to your agent.
For example, derive `{"chat": "chat", "file_list": "standalone"}` from your
app's widget registry. Both `chat` and `chat/input` use the widget ID
`chat`. You can reuse the same scenario files and bundled search index.

Advertise your supported surface names in your agent's instructions. For
“chat first, standalone panels if needed,” call `propose_plan` with
`{"request": "Inspect file doc040", "ui_preferences": ["chat", "standalone"]}`.
The first name is the strongest preference. The agent needs your surface
names and can leave widget resolution to the app.

A non-empty list adds the `ui_preference` ranking category for this request.
It uses ranked search even when an authored phrase matches the request, so
other relevant routes can compete.
Adjust its relative weight in the host's ranking config or through MCP.
For example, call `configure_ranking` while idle with
`{"categories": ["keyword", "meaning", "ui", "followed"], "weights": {"ui_preference": 0.5}}`.
The list activates the category and the weight determines its influence.
Set the weight to zero to remove its influence.

Clew uses the `action` and `explanation` targets to favor matching surfaces when
shortlisting relevant candidates and when scoring the proposed route.
Unlisted or unmapped surfaces earn zero in this category. Search relevance
thresholds and pin checks still apply. This is a soft preference, so a
proposal can include steps on other surfaces.

To switch to the panels, call `revise_plan` with
`{"rejected_steps": [], "ui_preferences": ["standalone"]}`. Clew scores
unfinished work again from the current UI and carries forward completed work
and explicit rejections. Omit the list to keep the current preference or
send `[]` to clear it. A new proposal gets its own list. The proposal returns
`ui_preferences` so the host can use it when deciding where to render any
generated UI. See the [design notes](design/ui-preferences.md) for scoring.

## Revising a proposal over MCP

Send the user's correction in the same `revise_plan` call as the rejected step numbers,
for example `{"rejected_steps": [3, 4], "note": "Show this file's tasks instead of its versions"}`.
Check `outcome` and read the `guidance` in any remaining `issues`.

- With `outcome` set to `rejected`, the existing plan is still current. The host can ask a
  follow-up or submit the same rejected step numbers and note with `revised_intents`,
  the full ordered list of intents including the accepted ones.
- With `outcome` set to `applied`, the proposal contains the parts Clew could plan and
  lists the remaining work in `plan.matching.uncovered_intents`. The host can handle those parts or
  ask for clarification and revise the new proposal.

An unresolved correction adds a `step_rejected` issue to the reply, `show_plan`
and `plan_status`. A failed revision keeps `details.rejected_steps` in the current
numbering and prevents approval of that proposal until corrected. After a
successful revision, read the new
steps before revising again. The covered work remains available for approval.

A `cancelled` outcome ends that request without delegating any work. A
`denied` outcome identifies a stopped plan by `result.denied_plan`. Resume it
only after explicit approval with `reapprove_plan` and that ID. Reapproval
consumes the ID, so a late retry cannot repeat the action.

When you revise a proposal with no covered steps, write each named selection as its own
intent. The same handling applies when you reject an uncovered intent in a mixed proposal
and keep the current UI preferences. If a selection matches an authored phrase, its value
carries forward until another intent selects a different value for that slot.
