# Results from the rejected YAML driver experiment

We hoped developers could connect an existing app by naming its MCP
tools in a YAML file. The independent app needed extra code, direct
Python calls were faster and both drivers verified every selection.
We [rejected the YAML driver](../../docs/design/protocol-review.md#why-we-rejected-the-yaml-driver).
This report preserves the measurements from the prototype.

## How long does one selection take?

| App | Driver | Median | 95th percentile | Correct | Median setup |
|---|---|---:|---:|---:|---:|
| File picker | Python | 5.35 ms | 7.11 ms | 100/100 | 0.04 s |
| File picker | YAML and MCP | 19.46 ms | 25.06 ms | 100/100 | 3.49 s |
| Project picker | Python | 16.38 ms | 22.67 ms | 100/100 | 1.54 s |
| Project picker | YAML and MCP | 29.08 ms | 36.79 ms | 100/100 | 6.11 s |

The local MCP connection added about **13 to 14 ms per selection**.
The difference was larger at startup because the YAML driver also
starts another program and discovers its tools. A long-running chat
can pay that cost once. Neither driver called a model during replay.

[Each session](times.jsonl) starts a fresh process. We ran four sessions
per app and driver, alternating which driver went first. Each session
warms up with four selections, then alternates between two IDs 25 times.
We timed Clew’s `replay` from binding the example to checking the result.
Both drivers read the selection before acting, check it again immediately
before writing, then read it back. A wrong result or an unchanged selection
stops the run. The 95th percentile is the 95th fastest of 100 trials.

Setup covers loading and indexing the scenario, connecting to the app
and reading its initial state. It excludes starting the benchmark worker,
importing the benchmark and preparing the fixtures. These small tests
don't establish which driver handles failures or complex workflows better.

## What happens in chat?

We gave Claude the same two IDs and asked it to select them in order,
checking each result before moving on. We changed which tools it could use.

- **Agent** gives Claude a tool to make a selection and a tool to read it.
  Claude decides when to call each.
- **Clew with Python** gives Claude one test tool, `run_steps`, which runs
  both selections in order and checks each with Clew’s `replay`.
- **Clew with YAML** offers exactly the same tool. Inside it, Clew talks
  to the app over a second MCP connection.

| App | Who runs the steps | Time | Turns | Total tokens | Output tokens | Passed |
|---|---|---:|---:|---:|---:|---:|
| File picker | Agent | 10.201 s | 5 | 9,241 | 228 | 3/3 |
| File picker | Clew with Python | 9.059 s | 2 | 4,136 | 89 | 3/3 |
| File picker | Clew with YAML | 13.426 s | 2 | 4,138 | 89 | 3/3 |
| Project picker | Agent | 12.438 s | 5 | 11,055 | 242 | 3/3 |
| Project picker | Clew with Python | 11.145 s | 2 | 4,342 | 190 | 3/3 |
| Project picker | Clew with YAML | 15.734 s | 2 | 4,156 | 97 | 3/3 |

The combined call used **55% fewer tokens** in the file picker and
**61–62% fewer** in the project picker. Direct Python finished about
one second sooner than the agent in both apps. Starting the YAML setup
took enough time that those chats finished about three seconds later
than the agent. Three chats per case give a first estimate only.

The [raw chat trials](chat.jsonl) contain three fresh chats per row.
The table reports medians. We rotated the order of the three approaches
and reversed the two IDs in the middle round. A pass requires that the
app reported both requested IDs in order and the CLI reported no error.
We checked observations independently of the agent’s final text.

The timer includes starting Claude Code 2.1.358 and its local tools,
model time, verification and shutdown. These are short, fresh sessions.
An app that stays open can reuse connections. Each trial used
`claude-haiku-5-5`. Total tokens include input, cache writes, cache reads
and output as reported by the CLI. Cache reads count again on each turn,
so this is a measure of token traffic. Billing rates vary by token type.

**What this tells us.** One call for two checked actions reduced the
number of model turns. Either driver can do that. Another app could
provide the same combined tool itself. This experiment uses a small
test tool and already specified actions. It doesn’t measure Clew’s
planning accuracy, the full chat interface or the cost of approvals.

## What we ran

- The [Clew file picker](https://github.com/ColinKennedy/clew/blob/ef9ef887ff4265bf5aee5a040320a24d7fbf3fda/examples/mapped/browser.py) saves the
  selection to disk. Both drivers use its existing functions.
- The second app is the local `qml_test` checkout at `8a7e5f6` with
  local changes. We used its real project picker and controller offscreen,
  with sample data. We checked the controller’s reported state.
  Frame painting time was outside the scope of the test.
- The app’s existing MCP server uses HTTP and expects a full control
  address. The prototype started a local program and supplied a row ID.
  We wrote a [small adapter](https://github.com/ColinKennedy/clew/blob/ef9ef887ff4265bf5aee5a040320a24d7fbf3fda/benchmarks/drivers/pickers.py) for the experiment. Both routes
  call the same controller methods. This isolates the cost of the driver
  and leaves out the app’s built-in chat, animations and extra guidance.
- Windows, Python 3.14.6, MCP Python 2.4.0. Timings depend on the machine.
  Other checks ran during some of the live trials.

## Inspect or repeat the experiment

The [original scripts and commands](https://github.com/ColinKennedy/clew/tree/ef9ef887ff4265bf5aee5a040320a24d7fbf3fda/benchmarks/drivers#run-it-again)
and [driver implementation](https://github.com/ColinKennedy/clew/blob/ef9ef887ff4265bf5aee5a040320a24d7fbf3fda/src/clew/mcp_driver.py)
are preserved at commit `ef9ef887ff4265bf5aee5a040320a24d7fbf3fda`.
Use that revision to rerun the experiment. The optional live comparison
calls Claude and consumes account tokens.

The raw [timings](times.jsonl) and [chat trials](chat.jsonl) remain here.
Run `git lfs pull` if your checkout only contains pointers. Each timing
row records setup and 25 verified selections in nanoseconds. Each chat
row includes the requested IDs, the IDs read back from the app, wall time
in seconds and the four token counts used to calculate the totals.
