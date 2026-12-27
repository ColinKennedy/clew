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

## Storage providers

The host chooses whether to save plans, which storage provider to use and
who can access the data. ClewKit calls the provider when a plan needs
saving or reopening. It has no login or identity service.

`Conversation(owner, chat, slot)` identifies a record. A local app can use
`Conversation("desktop", "review")` without a login. A shared service must
check access before supplying a key. Knowing a key proves no permission.

Use `clew.persistence.SQLitePlanStore(path)` for a private database.
A fresh token guards each write, including after deletion and
recreation. A service implements PlanStore for documents and RowStore for
partitioned reads and atomic changes. SQLite uses a composite key per
record and removes child rows with their parent. Compression provides no
encryption. Protect the file, exports and backups as user data.

Run `clew storage inspect FILE`, `stats FILE`, `validate FILE` or
`export FILE --plan ID` against a local file. Use `--owner` and `--chat`
to narrow inspection and export. These commands open SQLite read-only.
Treat even redacted exports as sensitive.

An installed provider registers an argparse callback in the `clew.storage`
entry point group. The entry name becomes its command. The callback
registers nested commands and sets a handler taking the parsed namespace
and returning an exit code. Applications can also supply providers to
`clew.storage_cli.storage_main(argv, providers)`. The [test provider](../../tests/test_storage_cli.py)
accepts `clew storage studio --profile local jobs inspect --job R-1234 --json`.
