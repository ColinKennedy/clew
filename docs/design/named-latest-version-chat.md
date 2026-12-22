# Opening a named shot's latest version from chat

After selecting ORBIT with a short automatic plan, the user typed
“show sh0060 latest version” twice. The version panes stayed empty and Chat
showed neither an outcome nor a question. The request should verify the named
shot within ORBIT and select its actual latest version, even immediately after
a quiet completion. An unresolved shot must never select the current shot by
mistake.

## Attempts and observed results

A QML regression reproduced the silent transcript by returning `continue`
from the turn classifier for the new request. The old host forwarded that
classification to an already completed plan, so nothing ran. A new request
after a quiet completion now goes through planning directly. Explicit plan
commands still use their existing paths.

A direct phrase containing `<shot>` on the generic latest-version step was
rejected by the scenario loader because that step has no shot slot. ClewKit
now recognizes the compact named-owner wording and uses the same verified
shot selection and latest-version route as the possessive wording. An
unverified ID cannot fall back to the current shot.

The three-message comparison also found that the former vocabulary proposed
`click sh0060` for review. The following message then revised that proposal
instead of acting on a selected shot. Before adding the two phrases, the run
ended with ORBIT selected and no shot or version after 12.809 seconds.
host now declares both commands as curated phrases. Its regression
checks selection after each of the three separate chat turns.

The first no-ClewKit comparison selected the expected records through native
MCP tools and rendered no A2UI. That measured the free agent, but it did not
exercise A2UI rendering. The comparator now requires generated presentation
in the A2UI branch and records how many turns rendered a surface.

## Verified comparison

On one live Windows run with the desktop Codex defaults, both modes reached
`ORBIT / ORBIT_sh0060 / ORBIT_sh0060_comp_v002`. ClewKit finished the three
turns in 0.627 seconds without agent calls. The no-ClewKit mode applied the
same selections and rendered three A2UI surfaces in 48.777 seconds. Each
mode started with a new workspace. The timer covered all three chat turns,
including agent startup on first use, and excluded app setup and shutdown.
Windows reported a disconnect during ACP shutdown after the measured result.

Run `uv run python checks/compare_chat_commands.py --output .local/three-chat-commands-a2ui.json`
from the host. The report includes per-turn times, selected IDs, replies and
generated surfaces. The test suite uses the fake agent to check the named
request and the three consecutive commands without a model.
