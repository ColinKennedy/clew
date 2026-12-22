# Auto-run short guided plans

“Pick ORBIT from the projects view” produces a one-step plan. host
currently asks for approval and an advance to select the named project.
A useful improvement runs a strong one-step match on the original
request, stops at required input, and keeps the plan available for
inspection and revision.

## Implementation and verification

The planning tools use the planner's strong phrase-match evidence. Ranked
fallbacks and approximate suggestions remain proposals. The session's tracker
executes eligible plans, verifies effects, respects pins and stops at input or
other existing blockers. Example defaults cannot silently supply values.
The inclusive limit ships with a default of one, and zero restores review
for every proposal.

The first full ClewKit run exposed review-only tests that assumed every MCP
proposal remained a draft, and the first auto-run response omitted matching
metadata. The response now preserves that metadata, and tests that exercise
the review flow explicitly set the limit to zero. A separate runtime test
checks the new default and the unchanged behavior of another session.

The headless tests cover running one or several steps, pausing at a personal
action or an unresolved slot and resuming after a detour. The host's
`test_strong_single_step_runs_from_chat_and_mcp` verifies the ORBIT request
through ordinary chat and the MCP-backed `/plan` flow after changing projects.
host declares the original wording as a phrase for its curated ORBIT
selection. Both routes produce a completed plan card without an approval click.

Run `uv run pytest tests/test_short_plan_auto_run.py tests/test_deferred_slots.py`
from ClewKit and `uv run pytest tests/test_plan_review.py` from the host.

## host presentation

The completed card and generic notice added chat clutter for a one-step
selection. The host now handles an immediately completed auto-run by
keeping the selected project and omitting the card and the proposal tool
row. An auto-run that needs input and a plan that needs review still
get a card. The plan stays accessible through the planning tools.
The same ORBIT regression checks the transcript for both entry points.

## Run through on approval

Longer proposals in a stepwise session used to require an advance for every
step even after approval. Accepting a six-step request with no personal
actions should be enough to run it when the user explicitly chooses that
behavior. ClewKit keeps it off by default. The host uses four as its limit for
strong matches, keeps ordinary approval stepwise, and uses Ctrl-click to
request run-through for a single approval. Both routes stop for blockers.

The QML regression selects ORBIT and stops with the card on step two when
that step requires a manual action. A normal two-step request finishes
without a card, and Ctrl-click completes the six-step numbered-shot
proposal. Headless tests verify that run-through preserves accepted progress
when approving a revision after a detour.
