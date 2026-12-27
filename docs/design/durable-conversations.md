# Durable conversations

## Live plan selection

Create a `clew.workflows.PlanBook` with a factory accepting a new plan ID
and returning fresh version 2 PlanTools. Call `propose(request)`, then
`summaries(offset=0, limit=25)` and `open(plan_id)`. Each approved run
has its own session. One-based step numbers are for display. The plan
and occurrence IDs follow retained steps through revisions. Live sessions
need no database. HostState.capture returns JSON and reopen restores it.
The QML card disables actions when browsing an earlier version.

On a server scoped by the host to one authorized chat, use
`clew.mcp_server.register_book(server, book)`. Clients call `create_plan`,
`list_plans` (offset starts at zero and limit accepts 1–100) and
`plan_command` with the ID, revision, planning action and named arguments.
Each selection applies to one call. Never share a book across accounts.
See [the two-client boundary](../../tests/test_workflows.py).
