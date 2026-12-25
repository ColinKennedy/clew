# Host recovery implementation plan

The aim is to give a chatbot enough evidence to recover without
duplicating an action, overriding a decision or dropping part of a
request. The [design](../docs/design/host-recovery-plan.md) describes
the public responses. [Offline measurements](../benchmarks/recovery/README.md)
cover the original failure modes.

## Review sequence

The first change includes the common issue contract, repeat protection,
authored and generic warnings, strict lint, the plan card and verified
results. The remaining changes build on that contract. Each group covers
three diagnostic cases.

### PR 1 · Execution and verification

**Offline checks.** Hold back the expected selection, force a read failure before and after dispatch, and simulate a driver that writes and then raises. Count driver calls through refresh, advance, jump, resume, restore and late success.

### PR 2 · Matching and pins

**Offline checks.** Run the same shot request with zero, one and three pins, then add a valid alternative surface. Include explicit render requests, user bans and record mismatches as controls.

### PR 3 · Wording, identity and choice

**Offline checks.** Use a conditional request, an unknown ID, a known ID under the wrong parent and two records with the same display name. Confirm no prefix executes and no example value is substituted.

### PR 4 · Coverage, prerequisites and gaps

**Offline checks.** Split a request into supported and unsupported parts. Fail the filler, then resolve the gap after a detour. Test a required personal action, a deferred slot and an ordinary skippable gap separately.

### PR 5 · User decisions and revision

**Offline checks.** Test a withdrawn compound request, a rejected completed step and a denied running plan. Verify retained progress, request-scoped bans and the step numbering on both outcomes of a revision.

### PR 6 · Waiting and tool failures

**Offline checks.** Check a delayed result after a detour, a plugin calling back into the session and an invalid step number through both Python and MCP. Verify that no retry spins or changes the plan.

## Acceptance criteria

For each group, compare the same inputs on the parent and feature
branches. Check the immediate response, subsequent status, Python and
MCP representations, existing fields and actual driver calls. Include
a successful recovery and a case that remains blocked. A higher match
rate cannot justify a wrong action or duplicate submission.
