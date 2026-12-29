# Turn a request into a plan

A toolbar can [replay a known scenario](README.md#run-it). Chat has an
extra question to answer. Which actions did the person ask for, and which
records should those actions affect?

Take “pull up doc050”. The file picker can open it. “Pull up doc050 then
delete it” includes an unsupported action. This walkthrough checks that
the request stays intact and the picker leaves the selection alone.

Start with `files.py` and the two scenario files from the
[adopter guide](README.md#describe-the-action). Run these examples from
the same directory. They work locally without an AI model.

| Run in order | What to check |
|---|---|
| [`uv run python build_index.py`](#build-the-index) | The saved index matches the library. |
| [`uv run python route.py`](#check-a-known-goal) | One goal selects doc050. |
| [`uv run python chat.py`](#accept-a-request) | A known phrase works, an unknown ID or unsupported action leaves the selection alone. |
| [`uv run python review.py`](#review-and-correct-a-plan) | The user can reject a step and review the replacement before it runs. |

For an existing integration, jump to [wording](#write-alternative-phrases),
[record choices](#let-the-app-choose-a-record), [uncertain requests](#let-the-host-interpret-an-uncertain-request)
or the [host and MCP reference](README.md#host-reference).

## Build the index

Save **`build_index.py`**. Run `uv run python build_index.py` when you
publish a changed scenario library. Ship the index and matching scenarios
together. Your running app can load them once and reuse the planner.

```python build_index.py
"""Build the search index and save it to disk."""

from clew import SearchIndex
from files import library

index = SearchIndex.build(library)
index.save("file-index")
assert not SearchIndex.load("file-index").verify(library)
```

This uses keyword search, which needs no model. The CLI equivalent is
`clew index scenarios --output file-index`.

> ⚠ **Meaning search needs a model file.** It is optional and off by default.
> `clew index --model`, or an `Embedder` passed to `SearchIndex.build`, needs
> the file on every computer that uses the index. Clew does not
> download it for you. See [Run without internet](offline.md).

## Check a known goal

Save **`ranking.yaml`**. Words that occur in every scenario score poorly
in keyword search. With just one scenario we lower the raw keyword threshold
and still require word overlap. Start with the defaults for a larger library.
The beam width keeps up to four competing routes at each point in the request.

```yaml ranking.yaml
min_keyword: 0.01
beam_width: 4
use_meaning: false
```

Save **`route.py`**. An intent is one goal. A route can combine steps from
several workflows. Here we use one goal and check the selected file.

```python route.py
"""Plan a request and run it on the file list."""

from clew import Planner, PlanStatus, PlanTracker, RankingConfig, TrackingConfig
from files import FileList

app = FileList()
planner = Planner.from_paths("scenarios", "file-index", config=RankingConfig.load("ranking.yaml"))
plan = planner.plan(["open file in the file list"], app.observe(), trace=True)
assert plan.path == ["open_file/pick-file"]
tracker = PlanTracker(app, TrackingConfig(ask_threshold=2), library=planner.lib)
state = tracker.start(plan, {"file": "doc050"})
events = tracker.run(state)
assert state.status == PlanStatus.DONE, events
assert app.selected == "doc050"
```

The plan describes the initial route. The tracker stores progress separately.
For a Next button, call `tracker.tick(state)` once per advance. It reads the
live screen and can skip work the user already did. `run` continues until
it finishes or needs help. Present questions to the user and pass the reply
to `tracker.answer`. When a job finishes, tick again to detect the result.

## Accept a request

Save **`chat.py`**. It checks the file against the app's records. If the
request contains a second instruction it can't handle, it leaves the entire
request for the host. Run it after building the index.

```python chat.py
"""Answer chat requests with plans, a slot choice and help."""

from collections.abc import Collection

from clew import (
    Fact,
    GapFillResult,
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    Pin,
    Planner,
    PlanStatus,
    PlanTracker,
    RankingConfig,
)
from clew.session import Session, Turn
from files import FILE_IDS, FileList


def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    """Accept the phrase only for a known file."""
    file = match.values.get("file")
    if match.ref != "open_file/pick-file" or file not in FILE_IDS:
        return None
    return PhraseResolution(bindings=match.values)


class Help:
    """Choose missing files and answer help requests."""

    def choose(self, slot: str, intent: str, state: ObservedState) -> dict[str, str] | None:
        """Pick the last file for the ``file`` slot."""
        if slot == "file" and FILE_IDS:
            return {"file": FILE_IDS[-1]}
        return None

    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        """Show help, and refuse any other gap."""
        if facts or intent != "help":
            return GapFillResult(False, "I can only show help")
        print("Choose a file in the list to open it.")
        return GapFillResult(True)


app = FileList()
config = RankingConfig.load("ranking.yaml")
planner = Planner.from_paths("scenarios", "file-index", config=config, resolve_phrase=resolve)
session = Session(planner, PlanTracker(app, library=planner.lib), Help())


def handle(request: str) -> bool:
    """Handle one chat message and say whether it was handled."""
    plan = planner.plan_request(request, app.observe())
    if plan.cancelled:
        return True
    if plan.handoff is not None and request != "help":
        print(plan.handoff["detail"], plan.handoff["request"])
        return False
    events = session.start_plan(plan)
    assert session.state is not None and session.state.status == PlanStatus.DONE, events
    session.turn(Turn.ABANDON)
    return True


for text, expected in (
    ("Open file doc040", "doc040"),
    ("pull up doc050", "doc050"),
    ("go to file doc040", "doc040"),
    ("open doc050. Actually, never mind.", "doc040"),
    ("help", "doc040"),
):
    assert handle(text)
    assert app.selected == expected

for refusal in (
    "delete doc050",
    "open every file",
    "choose any file except doc040",
    "pull up sh9999",
    "open file doc050 then delete it",
):
    assert not handle(refusal)
    assert app.selected == "doc040"

proposal = session.propose("Pick a file, any file")
assert proposal.unbound == {"file": 0}
assert not proposal.defaults
assert app.selected == "doc040"
session.approve()
assert session.state is not None and session.state.status == PlanStatus.DONE
assert app.selected == "doc050"
```

Try adding `# example: show me <file>` under `# step: pick-file` and test
“show me doc050”. Also test “show me every file”. Reload the planner
after changing comments. Rebuild the search index when you change action
text or tips.

If a request is ambiguous, check the whole message against the live
records or [ask for clarification](#let-the-host-interpret-an-uncertain-request).
Preserve conditions such as “except doc040”. Leave `resolve_phrase` out
for steps without slots.

## Review and correct a plan

A request is not always understood the first time. Instead of running a plan
at once, ask for a proposal, show its steps, and let the user mark the bad
ones. Save **`review.py`**.

```python review.py
"""Propose a plan, revise it and run it after review."""

from collections.abc import Collection, Sequence

from clew import Fact, GapFillResult, Pin, Planner, PlanStatus, PlanTracker, RankingConfig, Step
from clew.session import Session
from files import FileList


class Requests:
    """Split and rank requests without a model."""

    def itemize(self, request: str) -> list[str]:
        """Split the request on "then"."""
        return [part.strip() for part in request.split(" then ")]

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Keep the candidates in the given order."""
        return list(range(len(candidates)))


class Help:
    """Gap filler that prints help."""

    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        """Print what to do and report the gap as filled."""
        print("Choose a file in the list to open it.")
        return GapFillResult(True)


app = FileList()
config = RankingConfig.load("ranking.yaml")
requests = Requests()
planner = Planner.from_paths(
    "scenarios", "file-index", config=config, itemizer=requests, judge=requests,
    ui_surfaces={"file_list": "standalone"},
)
session = Session(planner, PlanTracker(app, library=planner.lib), Help())

# 1. Propose. Nothing runs. `unbound` says which slot is first needed by which step.
proposal = session.propose("open file in the file list", ui_preferences=["standalone"])
assert proposal.plan.path == ["open_file/pick-file"]
assert proposal.plan.steps[0].scores["ui_preference"] == 1.0
assert proposal.unbound == {"file": 0} and app.selected is None

# 2. The user rejects step 1 and explains. The step is banned for this request only.
retry = session.revise([0], "I do not want to pick a row")
assert retry.revision == 1 and retry.plan.path == ["GAP"]

# 3. Values can be typed by the user (or filled in by your AI) at any time.
session.bind([("file", "doc040")])
session.propose("open file in the file list")
session.bind([("file", "doc050")])
events = session.approve()
assert session.state is not None and session.state.status == PlanStatus.DONE, events
assert app.selected == "doc050"

# 4. The user went elsewhere and the selection is gone. Continue at step 1
#    from the screen as it is now. Only what that step needs is repaired.
app.selected = None
session.jump_to(0)
assert app.selected == "doc050"
```

`revise` keeps every step the user did not reject and plans the rest again.
A rejected step is banned only for the intents it served in this request. It
is not remembered for later requests. Several retries add up. Pass the user's
free text as `note`. If your itemizer also has
`itemize_guided(request, previous, feedback)`, it can split the request
differently. If your judge also has `judge_guided(intent, candidates,
feedback)`, it can use the text to break ties. `feedback` is a
`clew.Feedback` with the note and a plain-words description of each rejected
step. Without those methods, the rejected steps are still banned.

`proposal.bindings` holds the slot values. `proposal.defaults` names the ones
that are only example values, so your chat can show a field for the real
value. Type into that field, or let the AI fill it, then call `session.bind`.

Names in the request win over sample values. If the user asks for `doc060`,
Clew won't use a step written for `doc040`, and it fills `<file>` with
`doc060` even if the host passed no value. If the request names two files at once, or the
slot is free text (`text_slots`), the slot stays unbound so your chat can ask.

`revise` also works on running and completed plans. A running plan pauses
during review. Accepted completed steps keep their progress. Reject a completed
step to plan a correction from the current screen. Actions already taken stay
applied. Call `approve` to run the correction. The ban also applies when the
tracker looks for an automatic repair step. `session.discard()` drops the
revision and keeps the original plan's completed or paused status.

## Let the host interpret an uncertain request

If the user asks to open the file with the most recent feedback, first
check which file that is. Opening the first file in the list would change
the screen before the request is understood.

Check the result of `PlanTools.propose_plan` in this order.

1. If `outcome` is `cancelled`, stop. A final “Actually, never mind” leaves
   no steps, no gap and no request for an agent. Quoted words in a
   note remain part of the note.
2. If `plan.matching.handoff` is present, nothing ran. It contains the original
   `request`, a `reason`, a short `detail` and the active `pins`.
   Read the whole message in context, including any corrections near
   the end. Have the host check the app's data or use its AI. Ask the
   person only if there is still a choice they need to make.
3. If the meaning is clear, the host can call `propose_plan` once more
   with equivalent wording. Preserve every condition, ID, owner, quoted
   value and requested action in order. The new proposal goes through
   the same record, requirement and pin checks and can auto-run. Never
   retry by stripping a condition or a pin. A blocked control needs
   the user's intervention.
4. For a covered request, check `events` for `auto_started` before showing a review.
   A partly covered plan can still run. Its `plan.matching.uncovered_intents` and
   `issues` describe only the missing parts. A known step missing a
   value can still use the normal gap filler.

For an uncertain request, read the first entry in `issues` before
offering a replacement. An `unverified_request` keeps the full original
wording for clarification. An `unverified_target` asks the host to
verify a record. When available, `slot` and `value` describe the requested
ID and `parent` gives the relevant selection context. Never assume
that an ID belongs to that parent merely because the two appear together.

For Python callers the same fields are `plan.cancelled` and
`plan.handoff`. Check them before calling `Session.start_plan`.

When a plan has no guided steps, use the issue code to decide how to continue.
For `blocked_by_pin`, the handoff's `pin` identifies the conflicting lock,
`ref` names the step, and `target` identifies the control. Its optional
`source` is the Python class or QML reference from the scenario. The full
`pins` list includes other locks that may be unrelated. Ask the user to do
the action or release the lock. Do not use the source to bypass a pin.
For `unverified_route`, check the current screen before trying another
route. For `no_match`, check which other host tools can handle the request
within the same constraints.

If the host accepts replies during a review, check
`clew.is_withdrawal(message)` before treating a reply as a slot value
or a correction. Call `session.discard()` to close that review.
Use the same check when a running plan is waiting for input. For
example, treat “Cancel” as a withdrawal before accepting it as a name.
`session.classify(message)` returns `Turn.ABANDON` for an explicit stop
before consulting a classifier. Pass that turn to `session.turn` to
clear a running plan and its open question. Passing a cancellation to
`propose_plan` leaves no proposal to approve.

When `plan.coverage` is `none`, `approve_plan` refuses the proposal. [Handle partial coverage](recovery.md#recover-a-partially-covered-plan)
when some of the steps are available.

## Write alternative phrases

For each common action, write a direct command and a couple of everyday
alternatives. Keep the same target, number of items and effect. “Pull up
doc040” means open one file. “Open every file” changes the scope. “Delete
doc040” changes the action. Neither belongs on the open-file step.

Put one `# example:` comment per phrase under the step's `# step:` line
as in the [first lesson](README.md). Use a separate `<file>` word where
the value varies. The spelling of a real ID matters. A phrase needs no
regular expression, extra file or model. A step with no examples continues
to use ordinary ranking. `# example(ko):` marks a [Korean phrase](languages.md).

Clew builds the phrase list once per planner. It also recognizes some
English variations. For example, if you write “play the selected clip”,
“watch the selected clip” and “play the newest clip” for the same step,
it can try “watch the newest clip”. The rest of the phrase must fit.
A question such as “what's the status?” can match a step that only shows
the status. It cannot authorize a change. Use `suggest_phrases(step)` to
review further possibilities. It never saves or enables its suggestions.

Write pairs that differ in just one place. For a single selection step,
try “open the latest version” and “open the latest take”, then “open
the newest version” and “open the newest take”. If you also write “show
the newest version”, Clew can reuse “take” there. Keep the examples
on the same step. “Latest” and “selected” can point to different records.

For a change, include both the operation and its result. For instance,
put “start the task”, “begin work on the task” and “set the task to in
progress” beside a step that requires the selected task and sets its
status to `in_progress`. This gives Clew evidence for “move the task
into work” and “mark the task as started”. A step that sends the task
for review cannot satisfy “set it to in progress”, even if people often
send a task for review just after selecting it. The [four small example
apps](../tests/fixtures/outcomes/README.md) show how to test similar
commands and near misses with pytest, without a model.
Test with an older record selected so you can tell the difference.

## Resolve names and record IDs

For larger apps, check the current parent in `state.selection` and require
one exact record. For instance, the same file code might exist in two
projects. Return `None` for an unknown or ambiguous ID. The planner uses
verified values automatically and ignores example rows for these matches.
If a step selects a record such as “the newest version”, return its real
ID in `PhraseResolution.selections`. For a request like “play the newest
version”, `before` can name the existing selection step to run first.
If an action leaves an enclosing selection intact, list its kind in
`PhraseResolution.preserve_selections`. For example, opening a version can
keep `project` available while resolving the next file in the request.
Clew checks each step's requirements and pins. When the user changes
the selected record before an action, the tracker pauses.

For “select the latest approved version”, the first row of the whole list
may be a draft. When the existing example selects the
latest version using a target such as `version_list/row[latest]`,
Clew can pass the extra word `approved` in `match.qualifier`. Filter the
current file's records first, then find the newest version in that
group. If the group is clear and the row exists, return
`PhraseResolution(qualifier=match.qualifier, selections={"version": row.id})`.
Clew puts that exact ID in the target, expected result and proposal.
Return `None` for an unknown group, multiple possible groups or no row.
If the host does not confirm the extra word, the request stays uncovered.
This works for a single word between the ordering and the record type,
such as “newest signed draft”. It needs no example per group.

For a step that only selects one record, a user can write “open doc0150
then 0130 and 0010”. Clew carries the letters from the last ID across
consecutive numbers of the same width. The host must verify each full ID
in the same context. If `0130` is also a record of its own, or if `doc0130`
doesn't exist, Clew leaves the whole request for clarification. The
user can spell out each ID to remove the ambiguity. This needs no extra
examples in the feature file.

Use `text_slots=("body",)` for a field that may contain several unquoted
words. The host must still check the content and destination. Quotes keep
a phrase such as “wait, then play” together. For read-only steps the
resolver can set `answer` to a field name. Read it from the screen after
the plan finishes and check that the selection still matches the step's
`guard` before reporting it.

Backticks work like quotes around identifiers. For example,
`` open file `doc060` from `ORBIT` `` passes the two IDs to the resolver
without delimiters. In `` open asset `and` `` the word “and” names one
record. A name can contain spaces or punctuation, as in `` `North Gate` ``.
For a single line of code or a comment, use one, two or three matching
backticks at each end. Use a longer delimiter than any backticks inside
the text and keep those inner backticks separate from the delimiters.
Clew keeps the contents as data. The usual slot restrictions still
apply, including the ban on angle brackets, newlines and a lone `*`.

For ordinary words, give the step a phrase like `open asset <asset>` and
check the name against your data in `resolve_phrase`. If classic ranked
search picks a single selection with an action like `open asset "<asset>"`
and result `selected(asset=<asset>)`, it can also recover the name from
the original request. In “open asset please”, the resolver gets `please`.
In “open asset Pine please”, it gets `Pine`. If that argument is unclear
or cannot be verified, the slot stays open for review. A bare “open asset”
can still offer a marked example when you enable example defaults.
Use authored phrases for other word orders and multi-step requests.

If two records share a name, the host resolver can decline the match
with `PhraseResolution(display_choices={"song": ("song-12", "song-27")})`.
Only include verified IDs that this user may see. This returns an
`ambiguous_target` issue with `next` set to `supply_choice` and the
approved `choices`. Ask the user and propose the full request again
with the selected ID. Nothing in the declined route runs. A reviewed
delegated choice can also have this issue, with a step number and no
list of suggestions. Supply the missing parent first if requested.
The agent must never promote a sample or an inferred spelling to a choice.

## Let the app choose a record

“Open file doc040” names a record. “Pick a file, any file” gives the app
permission to choose one. A missing or misspelled ID never gives that
permission. Keep the ordinary `# example: open file <file>` line, the
selection target and the result `Then file "<file>" is selected`. The
[`chat.py` example](#accept-a-request) adds `choose` to the gap filler.

1. Call `Session.propose` to review the plan. `proposal.unbound` shows the
   first step that needs a value, starting at zero. No example row fills
   this choice. The user can supply an ID with `session.bind([("file", "doc050")])`.
   If both the project and file are missing, the user can enter either
   first. Clew waits for both before verifying the file in its project.
2. On approval, or on the first advance in step-by-step mode, the session
   asks `choose(slot, intent, state)` for any remaining choice. It receives
   the selection clause and the current screen, including pins and any
   parent already checked during review. Return a mapping of IDs, including
   a missing parent when needed, or `None` to ask the user. Leave the UI
   untouched. This example takes the last row. Use a rule that makes sense
   for your app.
3. Clew passes the IDs through `resolve_phrase` and checks the whole
   sequence before sending a step to the driver. If the user switches to
   a different record, the next dependent action pauses. An unanswered
   choice needs a real ID before the plan can continue.

A GapFiller with only `fill` can select the record itself. It receives a
requirement such as `selected(file=*)`, the short request and the pins.
Clew checks the observed selection and skips work already done. If
the data is loading, `defer_until` can tell Clew when to retry. If a
project was typed but is still off screen, the session asks for the file
instead of asking `fill` to act in a different project.

This works for one choice at the start of a request. “Open its latest
version” can then use the chosen file when an existing step selects that
version. A request to publish or edit an unspecified record needs more
information. If the choice comes later, [defer the lookup](recovery.md#let-the-host-choose-a-record-during-the-plan).

## Put personal scenarios first

Pass the folder that holds a user's own scenarios as `user_folder`. It may be
missing or empty. If the user has a copy of a shipped step with a different
layout, Clew uses the user's layout. Save **`my_layout.py`** to try it.

```python my_layout.py
"""Override a shipped scenario with the user's own copy."""

import shutil
from pathlib import Path

from clew import USER_PRIORITY, Planner

# The user's copy does the same thing and also opens the notes.
mine = Path("my-scenarios")
shutil.copytree("scenarios", mine, dirs_exist_ok=True)
with (mine / "open_file.layout.yaml").open("a", encoding="utf-8") as layout:
    layout.write("    show: [notes]\n")


def opened(planner: Planner) -> list[str]:
    """List the widgets that the open-file step changes."""
    return [change.widget for change in planner.lib.steps["open_file", "pick-file"].changes]


assert opened(Planner.from_paths("scenarios", user_folder=mine)) == ["notes"]

# You can keep the shipped version of a scenario or of one step.
shipped = {"open_file/pick-file": USER_PRIORITY + 1}
assert opened(Planner.from_paths("scenarios", user_folder=mine, priorities=shipped)) == []
```

Every scenario in `user_folder` has the fixed priority `USER_PRIORITY`, which is
100. Shipped scenarios have 0. `priorities` is an argument of `Planner` and
`Planner.from_paths` that takes whole numbers for shipped scenarios
(`open_file`) or steps (`open_file/pick-file`). It lasts as long as the planner,
and `configure_ranking` keeps it. Clew raises an error if it names one of the
user's scenarios. Set it in your code. If you read it from a file the user can
edit, they can lower your scenarios.

Two steps count as copies when the action, look, targets, requirements and
results are identical. The plan still names the shipped step. A pin on a widget
that the user's layout would change brings back the shipped layout. If the steps
differ, priority decides only a near tie in ranking or a shared example phrase.

## Continue in your app

[Connect the session to MCP](chat.md#connect-mcp), [pause and resume](progress.md#pause-and-resume)
or [save a workflow](storage.md#reopen-a-workflow). Use [scenario tests](testing.md)
to check that a changed route still reaches the right record.
