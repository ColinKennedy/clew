# Scenario refinement system prompt

The [packaged tutor](../../src/clew/refinement_tutor.md) is the shared
system prompt for the CLI and MCP, including example files and guidance
on scenario visibility, UI preferences and [repeat protection](../getting_started.md#ask-before-repeating-an-action).

The tutor distinguishes actions that create work from steps that observe
it. Submitting a job twice can create two jobs. Checking its status twice
does not. The tutor covers the Gherkin directives and schema version
for a protected action, including the wording required by strict lint.

The recording tools expose the same distinction in the server instructions
and draft review descriptions. The recorder observes UI activity and cannot
infer whether replay is safe. Its `edit_step` tool edits wording and targets.
An author applies repeat protection in the scenario files.

The `clew audit-duplicates` prompt limits edits to equivalent wording.
It flags missing protection and differences in repeat policy for review
while preserving the directives on their original steps.
