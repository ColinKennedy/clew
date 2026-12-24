# Plan review, rejection and retry (design notes)

For what happens after approval, see [Interactive plan walkthrough](interactive-plan-walkthrough.md).
It covers personal actions, one-step advancement, saved views and the remaining binding TODO.
The earlier live results below describe the review and retry work before manual advancement.

The owner's notes, kept close to their own words. Prose only: `tests/test_docs.py` skips
`docs/design/`. Status and decisions are at the end. Put new notes from the owner in this folder.

## Why

- An AI agent should handle "please help me open shot 40". If one scenario fits fully, use it. If
  several are needed, synthesize steps from different scenarios.
- When that happens, the fake data in the scenarios must be replaced with the user's real data,
  like a mad-lib (the fake shot becomes their shot).
- The steps must visibly run through the UI, but not so fast that the user only sees step one then
  the end. They must be presented in a way the user is happy with.

## The plan widget in the chat

- The chat shows a widget listing every planned step, whether the plan came from one scenario or a
  synthesis of several.
- The user can **reject** any step ("these steps are bad"). Maybe the synthesis did not do what they
  wanted.
- They can also type to the AI why ("it's doing something I didn't expect", "I want to update Z, not
  delete it").
- The AI passes both the reasoning and *which* steps are the problem back to clewkit, so clewkit can
  find another match that is closer to what they are attempting, and they get a second attempt.
- The plan is only useful if the user can give feedback on its steps and clewkit gets another
  chance at a better run.

### Browsing plan versions

When a correction replaces “Open panel 2” with “Open panel 3”, the card shows only the
replacement. The user should be able to compare both versions in the same card. Show `Plan v1`
for the initial plan, reveal both arrows after a revision, and disable the arrow at each end.
Browsing an earlier version should leave the current plan available to resume.

QMLTest retains the last `show_plan` snapshot for each replaced version with its chat row.
The shared `PlanCard` takes those snapshots in `earlierVersions`, ordered oldest first, and
continues to take the current payload in `plan`. Earlier versions show their own steps,
progress, bindings, guidance, and questions. Their controls cannot submit changes. The
latest editors stay mounted while the user browses, so a correction or value in progress
is still there on return. Applying a revision selects the new version. A binding change,
approval, progress update, or a request for clarification creates no extra version.

The [shared QML test](../../tests/test_qml_plan_card.py) clicks through three versions and
checks arrow boundaries, snapshot fields, and draft isolation. The host's
`test_chat_retains_revisions_in_their_own_plan_row` checks the chat model and real QML card
with published plan payloads. It covers a repeated proposal, approval, discarding a
revision of a running plan, and browsing an older row after a new plan arrives.

`uv run pytest tests/test_qml_plan_card.py tests/test_docs.py -q` passed all 61 tests.
The focused host test passed. The full host planning flow could not start with this
checkout pair. Its play-version sidecar uses `__version__`, and a temporary copy with
`version: 1` reached a second setup blocker because the host imports `is_withdrawal`
from a ClewKit checkout that does not export it.

For the desktop restart, the symptom was a missing ClewKit toggle and `/plan` asking for
an index even though the previous session used one. ClewKit master `402b7cb` has both
the withdrawal parser and the sidecar schema that the current QMLTest master expects.
The desktop preview uses that commit with the version-navigation card applied in a
separate worktree. The keyword index was rebuilt from QMLTest's current `scenarios/`
with `clew index scenarios --output .local/plan-version-master-index --no-embeddings`.
The desktop opened with the ClewKit checkbox visible and checked. The same master
preview passed the host's version-history test and its typed-correction flow. Both
variants of `test_correct_one_shot_in_a_two_version_plan` timed out waiting for an
initial card for the two-shot ORBIT request.

After rebasing to `b3a1d41`, the preview runs directly from the rebased checkout.
The shared card and host tests now browse v1 while v2 is current, apply a revision,
and assert that v3 immediately replaces the displayed steps. All 33 shared QML card
tests and the four focused host cases passed, including both previously failing
two-shot corrections. A fresh desktop window opened with ClewKit checked.

## Typing values straight into the plan (minor, the host only)

- If a step requires a value such as a shot name, the first step that needs it should show a field.
  The user types "shot blah" there and does not have to use the AI chat.
- If they do use the chat, the AI can fill the field in for them.
- This is a host-only proof of concept, a nice visualization.

## What using it feels like

- The user says "I like this plan" and starts it. It walks the steps.
- A step that needs user input **stops and waits** for them to do it, then moves on when they choose.
- **Detours matter.** The user may go to another screen and come back, or from the other screen just
  say "continue", because the plan still knows the last step. They should be able to say "from
  wherever I am, keep going at step 4". Step 4 runs. If it needs something that was on screen before
  the detour and no longer is, clewkit says so, and the fix is offered as a decision to the host's
  AI (the host's, or whatever the consumer has).
- **Detours are a core feature, not an edge case. Say it everywhere.** The owner has repeated this
  more than once.

## Mix of fixed and interactive

The run is part deterministic and part interactive. It steps through automatically, but every step
can take user input, and that input can lead somewhere else. clewkit must react to that and do
different things.

## When no scenario covers the request

- If someone asks for something the scenarios do not cover, clewkit must say so plainly: "I can't
  do this, no scenario covers it."
- That is **not a dead end**. It means clewkit cannot handle it, and the calling AI agent (the host's
  ACP agent here) takes over. The agent must know it is allowed to keep trying other approaches, or
  ask the user a follow-up question.
- Ideally this is visible in the MCP calls themselves (the tool result says what is not covered and
  what the agent may do next). If it can only be done on the host side, say what that
  implementation would be.
- Implemented in clewkit: `propose_plan` returns `uncovered_intents`, a `covered` flag and a
  `guidance` text. `approve_plan` on a plan with nothing covered fails with that same guidance.
  Partly covered plans can still run; the agent handles the uncovered parts.

## Decisions (2026-12-20)

1. Rejection means: the user marks the bad steps and clarifies, and clewkit regenerates only the bad
   steps knowing which ones were bad.
2. A rejected step is banned only for that user's request. Never forever. The goal is more than one
   chance at a good multi-step plan.
3. Steps the user did not reject stay.
4. The typed note goes to the Judge and, where it helps, the Itemizer (optional "guided" methods).
   The MCP must expose all of it.
5. Where the proposal lives in the API was left to the implementer.
6. Continuing at step N must work from any screen, after any detour.
7. Also required: revising a plan that is already running, and bans that also stop a rejected step
   from coming back as an automatic repair step during a run.
8. Work order: finish clewkit with regression tests, then build the host UI, then verify it live
   in the host.

## Where it lives

- clewkit: `Session.propose / revise / approve / bind / jump_to`, `Planner.replan`, `Rejection`,
  `Feedback`, `PlanTools` (MCP).
- host: the plan widget (per-step reject toggle, note box, slot fields) and the live checks.

## Status (2026-12-20)

Built and tested in clewkit: propose, revise (also while running), approve, bind, jump, discard;
bans apply to automatic repair steps; guided Itemizer/Judge; MCP tools including `show_plan`;
"not covered" guidance. Built and verified live in host: the plan widget in the chat (tick bad
steps, note, try again, slot fields, approve, continue at a step, uncovered requests go to the agent).

Lessons from the live run (all fixed): a rejected step inside a whole-scenario match must be
dropped without throwing away the accepted steps; a step that already ran must not be matched to a
new intent; a typed value followed at once by a click must queue both actions, not drop one; plan
text must show the user's real values, not `<shot>`.

The host MCP server now also exposes the plan tools (`UiServer.add_planning`), so an agent can
propose and revise plans and the chat card follows. Also checked live with a real Claude agent
(plan, approve, wander off, continue at a step; an uncovered request got a follow-up question).

`revise_plan` accepts the marked steps and their correction in one call. If ClewKit needs
help interpreting the correction or preserving accepted steps, it returns `needs_guidance`
and keeps the plan available for a follow-up. A host can supply an ordered `revised_intents`
list with the original rejection. When the updated intents have no curated match, the result
identifies the uncovered work for the host.

## Guided rejection verification (`big_block`)

Both checks passed on 2026-12-20.

### 1. Verify the correction with a real agent

- [x] Start host with Claude or Codex and request “Open sh0040 and show its latest version.”
- [x] Mark the version steps and submit “Actually, show me the shot description and frame
  range instead” with the rejection in one action.
- [x] If ClewKit requests clarification, follow the guidance and record the retry. Verify
  that the revised card retains the accepted steps in order and the `sh0040` binding,
  drops the rejected steps, and includes `inspect_shot/read-shot-frames`.
- [x] Confirm nothing runs before approval. Approve and verify that the app shows the
  description and frame range for sh0040. Record the agent, both plans and the outcome.

The offscreen QML run used a real Codex ACP agent. We rejected steps 3 and 4 together,
including the status badge because it belonged to the version request. Codex applied the
correction without a follow-up and retained the shot binding.

| Step | Original proposal | Revised proposal |
| --- | --- | --- |
| 1 | `browse_project/choose-project` | `browse_project/choose-project` |
| 2 | `inspect_shot/open-orbit-shot` | `inspect_shot/open-orbit-shot` |
| 3 | `review_version/open-latest` | `inspect_shot/read-shot-frames` |
| 4 | `review_version/read-status` | — |

An earlier run proposed opening the shot twice. The tracker skipped the duplicate.
We updated the host's guided itemizer prompt to group details viewed together and
leave prerequisites to the planner. On the repeat run above, all three steps ran
after approval. The visible details row for `ORBIT_sh0040` showed “Explosion plate”
and frames 1001–1048. No version was selected.

### 2. Cover the host retry through the host's MCP server

- [x] Extend the MCP test in the host's `tests/test_plan_review.py` using the same shot
  request. Send the rejected step numbers and a note the scripted agent cannot resolve.
- [x] Assert `revision_status == "needs_guidance"` and `revision_applied == false`.
  Check that the card retains the original proposal, numbering and bindings.
- [x] Retry `revise_plan` with the same numbers and note plus the full ordered
  `revised_intents`, preserving accepted intents and replacing the version request with
  the frame-range request. Assert that the revision applies once and the card matches
  the MCP response. Check the same accepted steps, binding and replacement as above.
- [x] Run `uv run pytest tests/test_plan_review.py` in both repositories.

The scripted agent could not resolve “Show the shot details.” The host supplied the
accepted shot intent and “look at the shot description and frame range” on retry.
The card advanced from revision 0 to 1 and matched the MCP response before approval.
The plan-review suites passed in clewkit (33 tests) and host (10 tests).

### Host decision

Keep the explicit clarification path for now. The real agent handled the specific
correction in one turn. Revisit automatic retries if live sessions show users
repeatedly having to clarify corrections the host can resolve itself.

## Denying the whole proposal

A user saw a two-step proposal remain in Chat after pressing Discard.
The decision belongs beside Approve. Deny should close the proposal even
when Chat previously completed a different request without a card. Any
already applied actions should remain in place.

Both desktop regressions failed before the fix. A fresh denial left a
visible “Plan closed” shell. After a quiet completion, returning to the
hidden earlier plan suppressed the update, so the proposal still looked
active. The host now publishes the closure in both cases, hides the closed
card, and retains its snapshot for conversation export. Deny uses the
existing discard operation, so it leaves the workspace unchanged.

The offscreen test `test_deny_closes_the_proposal_without_running_it`
clicks Deny alongside Approve with a step marked, both in a fresh chat and
after selecting ORBIT. Ordinary approval and Ctrl-click approval also pass.

## Denying an approved plan

An approved plan could be revised or abandoned, but the card did not let
a user stop the plan and return to it later. For example, after opening a
shot and deciding the remaining version steps are wrong, Deny should stop
traversal while keeping the selected shot. A correction should start a
fresh proposal without inheriting the denied run's progress. Re-Approve
should restore the original plan's progress from the current workspace
before any revision can change that plan.

The earlier revision path retained the accepted steps of its source plan.
Applying that path to a denied run would constrain the replacement, so
denied corrections now use the prior request only for interpretation and
plan freshly against the live state. The archive retains tracked progress
until Re-Approve and releases the previous saved views when the plan closes.

The QML regression approves a shot plan, advances it once, denies it, and
uses New Plan to request a different shot. The new proposal has all steps
pending and the original card stays denied. Re-Approve restores the
original card and its next pending step without replaying the completed
action. A headless test covers a workspace detour and checks that revision
only carries the earlier progress after explicit re-approval.

The card keeps Deny and Re-Approve in a footer that stays visible while
collapsed. The expanded correction field and its action now share a row.
The standalone Starting view button was removed from the card. Saved
views are still available through the existing host navigation tools.
