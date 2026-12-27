# How an agent can guide someone through an app

A user asks an editor to open file **doc040**. The editor can show
the steps. The agent can ask Clew to run them. Only the file picker
can tell Clew which file is selected.

A **driver** performs a step and reports what happened. An app with a
working Python driver can keep it when it adds MCP tools for chat.
The [file picker example](../README.md#connect-the-driver) shows how
the app checks locks, selects a row and reports the current selection.

## Planning capabilities by interface

- **ACP** (Agent Client Protocol) lets an editor and an agent exchange
  messages, questions and checklists. The editor decides what to show.
- **MCP** (Model Context Protocol) lets an agent call Clew tools such
  as `show_plan` and `advance_plan`. The app’s driver performs the actions.
- **Python** lets an app use Clew directly and supply its own code for
  actions, screen checks and controls.

You can use all three together. A dash means that interface has no
built-in way to do the job. For example, a user can ask for a change in
ACP chat and the agent can call Clew’s `revise_plan` tool over MCP.

| What do you want to do? | ACP native | Clew MCP | Python API |
|---|---|---|---|
| Show steps and progress | Yes, if the agent sends a checklist | Yes | Yes |
| Ask for missing information | Yes, with form support | Yes | Yes |
| Replace a rejected step and keep the rest | — | Yes | Yes |
| [Continue at a chosen step](../progress.md#pause-and-resume) | — | Yes | Yes |
| Restore a saved layout | — | Yes, if the app saves views | Yes, if the app saves views |
| Browse a plan’s saved history | — | Yes, with storage | Yes, with storage |
| Run a step and check the result | — | Yes | Yes |
| Write a custom driver | — | — | Yes |
| Change how Clew ranks steps or reads the screen | — | Ranking settings | Yes |
| Build interactive plan cards | Editor decides how they look | App builds the controls | Yes |

Clew’s ACP helpers handle chat changes and forms. An agent that wants
to display a native ACP checklist still has to send it itself.

## Why the chat ID matters

Two chats can share the folder `/work`. When the user reopened
`chat-42`, Clew at 7d7daf5 asked for the plans belonging to `/work`.
The Python ACP library (1.1.0) takes the folder first when loading a
chat and the ID first when resuming one. Clew now looks up the argument
named `session_id`. The [SDK test](../../tests/test_acp.py) checks that
the agent and the plan display both receive `chat-42`.
See [how to connect an ACP client](../forks.md#connect-an-acp-client).

## What the agent can tell before it acts

A client can label `show_plan` as safe to read. It has to treat
`approve_plan` as a possible change because approval can start work.
The app still checks permissions. With MCP Python 2.4.0, **31 of 31**
tools now say whether they can make changes, up from **0 of 31** at
7d7daf5 on the [same server](../../tests/test_protocol_integrations.py).
That count covers authoring and planning with the optional tools off.

The client can also see which fields a reply contains and which inputs
each command needs. For example, `answer_plan` needs a yes or no.
A saved plan can offer fewer commands if the app lacks a feature.

## What if the user answers an old question?

Suppose the user opens a form, then the list of available files changes. Clew checks
the plan and asks the app for the allowed choices again before accepting
the answer. An outdated answer can’t change the new plan. Only one form
can be open per session when the agent and editor share the same
[form handler](../chat.md#ask-the-user-which-file-to-open).

The MCP test uses a real client. The ACP test simulates the editor’s reply.
Neither checks how a particular editor draws the form.

## How long progress messages last

[Progress messages](../evaluation.md#show-progress-while-clew-tests-edits)
end with the tool call. The first early-stop test omitted the agent’s
required `edits` field and failed. Returning an empty set of edits instead
produced one update for the original scenarios and stopped. A plan waiting
for a later save uses [plan updates](../responses.md#subscribe-to-plan-changes-over-mcp).

## Why we rejected the YAML driver

We built and tested a [prototype](https://github.com/ColinKennedy/clew/tree/ef9ef887ff4265bf5aee5a040320a24d7fbf3fda/examples/mapped)
that let a developer name an app’s MCP tools in a settings file. For
example, Clew could call `select_file` and read `selectedFile` from
`get_ui_state`. We wanted to know whether that would save developers
work and whether handing steps to Clew would make chat faster, cheaper
or more reliable.

| What we hoped to gain | What we found |
|---|---|
| Connect an existing app without writing code | The file picker was built for the experiment. The independent project picker in `qml_test` already had MCP tools, but they used HTTP and expected a full control address. The prototype started a local process and supplied a row ID. We had to write an [adapter](https://github.com/ColinKennedy/clew/blob/ef9ef887ff4265bf5aee5a040320a24d7fbf3fda/benchmarks/drivers/pickers.py) as well as the settings file. |
| Run steps faster | Median time per checked selection rose from 5.35 to 19.46 ms in the file picker and from 16.38 to 29.08 ms in the project picker. Starting the extra server added several seconds. |
| Get more consistent results | Each driver got 200 of 200 selections right. All 18 chats passed. We saw no reliability advantage on these tasks. |
| Use fewer model tokens | Asking Clew to run both selections in one call took two model turns instead of five. Median token counts fell by 55–62% compared with the agent handling each action. Python supported the same shortcut. Neither driver used model tokens during replay. |

See the [timings, chat results and test limits](../../benchmarks/drivers/yaml-driver.md).
The chat sample has only three runs per setup per app. We timed a
combined tool call for known steps. The full planning conversation was
outside the test.

**We rejected the YAML driver.** The app still needs code to act,
report state and enforce locks. Maintaining a second configuration format
and checking whether each tool still accepts the configured arguments
would add work without a demonstrated saving for an adopter. The app can keep its Python driver and expose Clew’s
planning tools to chat over MCP.

Reconsider if an independently developed app can use its existing MCP
server unchanged and a side-by-side comparison shows that configuration
takes meaningfully less work to write and maintain than a Python driver.

## Future work for ACP v2

**Wait for the final specification.** An editor could show “Open file”
as done, “Wait for a save” as in progress and “Review the saved file” as
pending. Clew would still check that the file was saved before continuing.

[ACP v1](https://agentclientprotocol.com/protocol/v1/agent-plan) already
lets an agent send several checklists if the editor advertises `plan`
support. Otherwise it has one checklist. In the [v2 preview](https://agentclientprotocol.com/protocol/v2/agent-plan)
editors must accept checklists, Markdown plans and removals. They can
still choose whether to display them. Each update replaces one whole
plan, identified by `planId`.

Recheck these cases when v2 ships. They haven’t been tested with a v2 agent.

- [ ] Revise one checklist and cancel another. Keep the right steps visible in each chat.
- [ ] [Resume an active chat](https://agentclientprotocol.com/protocol/v2/session-setup). Check which app and folder are connected even if the resume request fails.
- [ ] Reopen with and without chat history. Restore cards from saved plans. Replaying a completed job must never submit it again.
- [ ] [Lose a reply](https://agentclientprotocol.com/protocol/v2/prompt-lifecycle). Check the job receipt before retrying. The agent may have forgotten the request ID used to prevent duplicates.
- [ ] Cancel a turn during a save. Check separately whether the user abandoned the walkthrough. A second save notification must never restart a cancelled plan.
