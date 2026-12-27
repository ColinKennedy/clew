# Optional · Let a request choose the workflow

Start with [the shot list](README.md). Use planning when a person supplies
a goal and you need to choose the steps. If your toolbar already knows which
scenario to run, `replay` is enough.

## Required for search · Build the index

Save **`build_index.py`**. Run `uv run python build_index.py` when you
publish a changed scenario library. Ship the index and matching scenarios
together. Your running app can load them once and reuse the planner.

```python build_index.py
from clew import SearchIndex
from shots import library

index = SearchIndex.build(library)
index.save("shot-index")
assert not SearchIndex.load("shot-index").verify(library)
```

This uses keyword search, which needs no model. The CLI equivalent is
`clew index scenarios --output shot-index`.

> ⚠ **Meaning search needs a model file.** It is optional and off by default.
> `clew index --model`, or an `Embedder` passed to `SearchIndex.build`, needs
> the file on every computer that uses the index. ClewKit does not
> download it for you. See [Run without internet](offline.md). Older versions
> added a model by default. See
> [how to get that back](offline.md#upgrading--clew-index-no-longer-adds-a-model).

## Optional · Run a route from known intents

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
several workflows. Here we use one goal and check the selected shot.

```python route.py
from clew import Planner, PlanStatus, PlanTracker, RankingConfig, TrackingConfig
from shots import ShotList

app = ShotList()
planner = Planner.from_paths("scenarios", "shot-index", config=RankingConfig.load("ranking.yaml"))
plan = planner.plan(["open shot in the shot list"], app.observe(), trace=True)
assert plan.path == ["open_shot/pick-shot"]
tracker = PlanTracker(app, TrackingConfig(ask_threshold=2), library=planner.lib)
state = tracker.start(plan, {"shot": "sh0050"})
events = tracker.run(state)
assert state.status == PlanStatus.DONE, events
assert app.selected == "sh0050"
```

The plan describes the initial route. The tracker stores progress separately.
For a Next button, call `tracker.tick(state)` once per advance. It reads the
live screen and can skip work the user already did. `run` continues until
it finishes or needs help. Present questions to the user and pass the reply
to `tracker.answer`. When a job finishes, tick again to detect the result.

## Write alternative phrases

For each common action, write a direct command and a couple of everyday
alternatives. Keep the same target, number of items and effect. “Pull up
sh0040” means open one shot. “Open every shot” changes the scope. “Delete
sh0040” changes the action. Neither belongs on the open-shot step.

Put one `# example:` comment per phrase under the step's `# step:` line
as in the [first lesson](README.md). Use a separate `<shot>` word where
the value varies. The spelling of a real ID matters. A phrase needs no
regular expression, extra file or model. A step with no examples continues
to use ordinary ranking. `# example(ko):` marks a [Korean phrase](languages.md).

In the [first study](design/fast-path-plan.md#which-words-helped), one
example per action covered 17 of 75 supported requests. Several covered 37.
Adding descriptions of the intended results brought that to 42. These
figures describe the prototype. The [production replay](design/production-phrases.md)
checks the full sequence on real screens. Test your phrases against your own requests,
including a few that must leave the screen alone.

ClewKit builds the phrase list once per planner. It also recognizes some
English variations. For example, if you write “play the selected clip”,
“watch the selected clip” and “play the newest clip” for the same step,
it can try “watch the newest clip”. The rest of the phrase must fit.
A question such as “what's the status?” can match a step that only shows
the status. It cannot authorize a change. Use `suggest_phrases(step)` to
review further possibilities. It never saves or enables its suggestions.

Write pairs that differ in just one place. For a single selection step,
try “open the latest version” and “open the latest take”, then “open
the newest version” and “open the newest take”. If you also write “show
the newest version”, ClewKit can reuse “take” there. Keep the examples
on the same step. “Latest” and “selected” can point to different records.

For a change, include both the operation and its result. For instance,
put “start the task”, “begin work on the task” and “set the task to in
progress” beside a step that requires the selected task and sets its
status to `in_progress`. This gives ClewKit evidence for “move the task
into work” and “mark the task as started”. A step that sends the task
for review cannot satisfy “set it to in progress”, even if people often
send a task for review just after selecting it. The [four small example
apps](../tests/fixtures/outcomes/README.md) show how to test similar
commands and near misses with pytest, without a model.
Test with an older record selected so you can tell the difference.

## Optional · Put the user's scenarios first

Pass the folder that holds a user's own scenarios as `user_folder`. It may be
missing or empty. If the user has a copy of a shipped step with a different
layout, ClewKit uses the user's layout. Save **`my_layout.py`** to try it.

```python my_layout.py
import shutil
from pathlib import Path

from clew import USER_PRIORITY, Planner

# The user's copy does the same thing and also opens the notes.
mine = Path("my-scenarios")
shutil.copytree("scenarios", mine, dirs_exist_ok=True)
with (mine / "open_shot.layout.yaml").open("a", encoding="utf-8") as layout:
    layout.write("    show: [notes]\n")


def opened(planner: Planner) -> list[str]:
    return [change.widget for change in planner.lib.steps["open_shot", "pick-shot"].changes]


assert opened(Planner.from_paths("scenarios", user_folder=mine)) == ["notes"]

# You can keep the shipped version of a scenario or of one step.
shipped = {"open_shot/pick-shot": USER_PRIORITY + 1}
assert opened(Planner.from_paths("scenarios", user_folder=mine, priorities=shipped)) == []
```

Every scenario in `user_folder` has the fixed priority `USER_PRIORITY`, which is
100. Shipped scenarios have 0. `priorities` is an argument of `Planner` and
`Planner.from_paths` that takes whole numbers for shipped scenarios
(`open_shot`) or steps (`open_shot/pick-shot`). It lasts as long as the planner,
and `configure_ranking` keeps it. ClewKit raises an error if it names one of the
user's scenarios. Set it in your code. If you read it from a file the user can
edit, they can lower your scenarios.

Two steps count as copies when the action, look, targets, requirements and
results are identical. The plan still names the shipped step. A pin on a widget
that the user's layout would change brings back the shipped layout. If the steps
differ, priority decides only a near tie in ranking or a shared example phrase.
The [design note](design/personal-scenarios-and-step-layouts.md) has the measurements.

## Optional · Accept free text and handle uncovered requests

Save **`chat.py`**. It checks the shot against the app's records. If the
request contains a second instruction it can't handle, it leaves the entire
request for the host. Run it after building the index.

```python chat.py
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
from shots import SHOT_IDS, ShotList


def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    shot = match.values.get("shot")
    if match.ref != "open_shot/pick-shot" or shot not in SHOT_IDS:
        return None
    return PhraseResolution(bindings=match.values)


class Help:
    def choose(self, slot: str, intent: str, state: ObservedState) -> dict[str, str] | None:
        if slot == "shot" and SHOT_IDS:
            return {"shot": SHOT_IDS[-1]}
        return None

    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        if facts or intent != "help":
            return GapFillResult(False, "I can only show help")
        print("Choose a shot in the list to open it.")
        return GapFillResult(True)


app = ShotList()
config = RankingConfig.load("ranking.yaml")
planner = Planner.from_paths("scenarios", "shot-index", config=config, resolve_phrase=resolve)
session = Session(planner, PlanTracker(app, library=planner.lib), Help())


def handle(request: str) -> bool:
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
    ("Open shot sh0040", "sh0040"),
    ("pull up sh0050", "sh0050"),
    ("go to shot sh0040", "sh0040"),
    ("open sh0050. Actually, never mind.", "sh0040"),
    ("help", "sh0040"),
):
    assert handle(text)
    assert app.selected == expected

for refusal in (
    "delete sh0050",
    "open every shot",
    "choose any shot except sh0040",
    "pull up sh9999",
    "open shot sh0050 then delete it",
):
    assert not handle(refusal)
    assert app.selected == "sh0040"

proposal = session.propose("Pick a shot, any shot")
assert proposal.unbound == {"shot": 0}
assert not proposal.defaults
assert app.selected == "sh0040"
session.approve()
assert session.state is not None and session.state.status == PlanStatus.DONE
assert app.selected == "sh0050"
```

Try adding `# example: show me <shot>` under `# step: pick-shot` and test
“show me sh0050”. Also test “show me every shot”. Reload the planner
after changing comments. Rebuild the search index when you change action
text or tips.

`plan_request` checks the entire request before calling your optional
itemizer. A planner with examples can do this without AI. If the screen
supports only part of a request, two actions still tie or a lookup
fails, classic matching returns one gap with the original words.
This keeps a splitter from losing a condition or changing the target.
Your host can check the request against live data or use its AI to
[interpret the missing part](#let-the-host-interpret-an-uncertain-request).
Ask a question if the meaning is still unclear. In a mixed library an
unrelated request can still reach the itemizer for steps without examples.
The example above handles “help” and choosing a shot. Leave `resolve_phrase`
out for simple steps with no slots.

For larger apps, check the current parent in `state.selection` and require
one exact record. For instance, the same shot code might exist in two
projects. Return `None` for an unknown or ambiguous ID. The planner uses
verified values automatically and ignores example rows for these matches.
If a step selects a record such as “the newest version”, return its real
ID in `PhraseResolution.selections`. For a request like “play the newest
version”, `before` can name the existing selection step to run first.
If an action leaves an enclosing selection intact, list its kind in
`PhraseResolution.preserve_selections`. For example, opening a version can
keep `project` available while resolving the next shot in the request.
ClewKit checks each step's requirements and pins. When the user changes
the selected record before an action, the tracker pauses.

For “select the latest anim version”, the first row of the whole list
may be a compositing version. When the existing example selects the
latest version using a target such as `version_list/row[latest]`,
ClewKit can pass the extra word `anim` in `match.qualifier`. Filter the
current shot's records first, then find the newest version in that
group. If the group is clear and the row exists, return
`PhraseResolution(qualifier=match.qualifier, selections={"version": row.id})`.
ClewKit puts that exact ID in the target, expected result and proposal.
Return `None` for an unknown group, multiple possible groups or no row.
If the host does not confirm the extra word, the request stays uncovered.
This works for a single word between the ordering and the record type,
such as “newest signed draft”. It needs no example per group.

For a step that only selects one record, a user can write “open sh0150
then 0130 and 0010”. ClewKit carries the letters from the last ID across
consecutive numbers of the same width. The host must verify each full ID
in the same context. If `0130` is also a record of its own, or if `sh0130`
doesn't exist, ClewKit leaves the whole request for clarification. The
user can spell out each ID to remove the ambiguity. This needs no extra
examples in the feature file.

Use `text_slots=("body",)` for a field that may contain several unquoted
words. The host must still check the content and destination. Quotes keep
a phrase such as “wait, then play” together. For read-only steps the
resolver can set `answer` to a field name. Read it from the screen after
the plan finishes and check that the selection still matches the step's
`guard` before reporting it.

Backticks work like quotes around identifiers. For example,
`` open shot `sh0060` from `ORBIT` `` passes the two IDs to the resolver
without delimiters. In `` open asset `and` `` the word “and” names one
record. A name can contain spaces or punctuation, as in `` `North Gate` ``.
For a single line of code or a comment, use one, two or three matching
backticks at each end. Use a longer delimiter than any backticks inside
the text and keep those inner backticks separate from the delimiters.
ClewKit keeps the contents as data. The usual slot restrictions still
apply, including the ban on angle brackets, newlines and a lone `*`.

Keep the same session while the user works. If they change screens, simply
advance. Fresh observation and repair do not depend on classifying chat
messages. Hosts that also want explicit pause and resume can route an unrelated message
through `session.turn(Turn.DETOUR, message)` and a return through
`session.turn(Turn.RESUME)`. A chat classifier can return `Turn.REVISE`
for a correction to the same task, including after a detour. Route it to
`revise_plan` with the correction and any rejected step numbers. If the
host interprets the correction, pass the full ordered `revised_intents`,
including unchanged intents. The user can review the revision before
approving it. For an unresolved gap, pass a text reply to
`session.supply_gap_input` or call `session.recheck_gap()` after a form
changes the app.

## Let the app choose a record

“Open shot sh0040” names a record. “Pick a shot, any shot” gives the app
permission to choose one. A missing or misspelled ID never gives that
permission. Keep the ordinary `# example: open shot <shot>` line, the
selection target and the result `Then shot "<shot>" is selected`. The
example above adds one optional method to the existing GapFiller.

1. Call `Session.propose` to review the plan. `proposal.unbound` shows the
   first step that needs a value, starting at zero. No example row fills
   this choice. The user can supply an ID with `session.bind({"shot": "sh0050"})`.
   If both the project and shot are missing, the user can enter either
   first. ClewKit waits for both before verifying the shot in its project.
2. On approval, or on the first advance in step-by-step mode, the session
   asks `choose(slot, intent, state)` for any remaining choice. It receives
   the selection clause and the current screen, including pins and any
   parent already checked during review. Return a mapping of IDs, including
   a missing parent when needed, or `None` to ask the user. Leave the UI
   untouched. This example takes the last row. Use a rule that makes sense
   for your app.
3. ClewKit passes the IDs through `resolve_phrase` and checks the whole
   sequence before sending a step to the driver. If the user switches to
   a different record, the next dependent action pauses. An unanswered
   choice needs a real ID before the plan can continue.

A GapFiller with only `fill` can select the record itself. It receives a
requirement such as `selected(shot=*)`, the short request and the pins.
ClewKit checks the observed selection and skips work already done. If
the data is loading, `defer_until` can tell ClewKit when to retry. If a
project was typed but is still off screen, the session asks for the shot
instead of asking `fill` to act in a different project.

This works for one choice at the start of a request. “Open its latest
version” can then use the chosen shot when an existing step selects that
version. A request to publish or edit an unspecified record needs more
information. See the [measured examples and limits](design/delegated-requests.md).

## Optional · Let the user review a plan, reject steps and try again

A request is not always understood the first time. Instead of running a plan
at once, ask for a proposal, show its steps, and let the user mark the bad
ones. Save **`review.py`**.

```python review.py
from collections.abc import Collection, Sequence

from clew import Fact, GapFillResult, Pin, Planner, PlanStatus, PlanTracker, RankingConfig, Step
from clew.session import Session
from shots import ShotList


class Requests:
    def itemize(self, request: str) -> list[str]:
        return [part.strip() for part in request.split(" then ")]

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        return list(range(len(candidates)))


class Help:
    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        print("Choose a shot in the list to open it.")
        return GapFillResult(True)


app = ShotList()
config = RankingConfig.load("ranking.yaml")
requests = Requests()
planner = Planner.from_paths(
    "scenarios", "shot-index", config=config, itemizer=requests, judge=requests,
    ui_surfaces={"shot_list": "standalone"},
)
session = Session(planner, PlanTracker(app, library=planner.lib), Help())

# 1. Propose. Nothing runs. `unbound` says which slot is first needed by which step.
proposal = session.propose("open shot in the shot list", ui_preferences=["standalone"])
assert proposal.plan.path == ["open_shot/pick-shot"]
assert proposal.plan.steps[0].scores["ui_preference"] == 1.0
assert proposal.unbound == {"shot": 0} and app.selected is None

# 2. The user rejects step 1 and explains. The step is banned for this request only.
retry = session.revise([0], "I do not want to pick a row")
assert retry.revision == 1 and retry.plan.path == ["GAP"]

# 3. Values can be typed by the user (or filled in by your AI) at any time.
session.bind({"shot": "sh0040"})
session.propose("open shot in the shot list")
session.bind({"shot": "sh0050"})
events = session.approve()
assert session.state is not None and session.state.status == PlanStatus.DONE, events
assert app.selected == "sh0050"

# 4. A detour: the user went elsewhere and the selection is gone. Continue at step 1
#    from the screen as it is now. Only what that step needs is repaired.
app.selected = None
session.jump_to(0)
assert app.selected == "sh0050"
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

Names in the request win over sample values. If the user asks for `sh0060`,
ClewKit won't use a step written for `sh0040`, and it fills `<shot>` with
`sh0060` even if the host passed no value. If the request names two shots at once, or the
slot is free text (`text_slots`), the slot stays unbound so your chat can ask.

For ordinary words, give the step a phrase like `open asset <asset>` and
check the name against your data in `resolve_phrase`. If classic ranked
search picks a single selection with an action like `open asset "<asset>"`
and result `selected(asset=<asset>)`, it can also recover the name from
the original request. In “open asset please”, the resolver gets `please`.
In “open asset Pine please”, it gets `Pine`. If that argument is unclear
or cannot be verified, the slot stays open for review. A bare “open asset”
can still offer a marked example when you enable example defaults.
Use authored phrases for other word orders and multi-step requests.

`revise` also works on running and completed plans. A running plan pauses
during review. Accepted completed steps keep their progress. Reject a completed
step to plan a correction from the current screen. Actions already taken stay
applied. Call `approve` to run the correction. The ban also applies when the
tracker looks for an automatic repair step. `session.discard()` drops the
revision and keeps the original plan's completed or paused status.

### Let the host interpret an uncertain request

Try the original words locally first. “Please open channel C8 and mute
it” can run directly. “Mute C7 or C8, whichever is feeding back” needs
information the mixer example cannot verify. Selecting C7 first would
already change the screen.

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

If two records share a name, the host resolver can decline the match
with `PhraseResolution(display_choices={"song": ("song-12", "song-27")})`.
Only include verified IDs that this user may see. This returns an
`ambiguous_target` issue with `next` set to `supply_choice` and the
approved `choices`. Ask the user and propose the full request again
with the selected ID. Nothing in the declined route runs. A reviewed
delegated choice can also have this issue, with a step number and no
list of suggestions. Supply the missing parent first if requested.
The agent must never promote a sample or an inferred spelling to a choice.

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

An entirely uncovered proposal has `plan.coverage` set to `none` and cannot be
approved through `approve_plan`. See the
[conversation tests](design/conversational-handoff.md) for examples.

Plan steps with `needs_host_help: true` are gaps. The host chooses how to
handle them, such as using app logic, asking the user, or using an AI model.

**Detours are expected.** `jump_to(index)` (0-based) continues at any step
from whatever the screen shows now, even after the user left the plan for
several turns. It skips earlier pending steps, re-observes the app, and fixes
only what that step needs, by a curated step, your gap filler or a question.
It never asks the user to return to an earlier screen.

For a user-led walkthrough, pass `PlanTracker(driver, library=library, stepwise=True)`
to `Session`. Approval makes the first step current. Call `session.advance()` once per
user request. It checks the actual screen, handles at most one step and returns.
An inserted repair can become the next step. Refresh the card after every call, even
when approval returns no events. The default tracker still runs until blocked or done.

To reserve a step for the person, add `perform: user` alongside its `action` target
in the layout sidecar. Include a `When` and a result the host can observe. In a stepwise
session the driver never performs that action. The user does it, then requests a check.
The tracker holds the step until the observed facts satisfy the result. A jump cannot
skip a pending personal action. Automated scenario replay can still exercise the driver.

A host can use **Revisit** to restore a completed step's view without running it. The
host keeps these snapshots in memory. Changing the view preserves edits, jobs and plan
progress. See [the walkthrough design](design/interactive-plan-walkthrough.md).

## Using planning from an AI system

The AI system uses MCP alone. It discovers the available tools, calls them
and reads the results. The Python examples on this page are for the host or
planning service. The AI needs no Python setup, chat card or direct session
access. The planning tools are
`propose_plan`, `revise_plan`, `set_slots`, `approve_plan`, `advance_plan`, `continue_at_step`,
`plan_status` and `show_plan` (reads the current plan, changes nothing).
Step numbers start at 1.

In a stepwise session, check `current_step` and `requires_user_input` in the result.
Wait for a user request before calling `advance_plan`. Use `show_plan` to refresh
progress without advancing.

### Choose a planning response version

Hosts select the response format when constructing `PlanTools`.
`PlanTools(session)` uses version 2 by default. Hosts that still read
flat fields can select `PlanTools(session, response_version=1)` for the
lifetime of that tools instance. The only accepted values are
the integers `1` and `2`. Pass that same instance to `register_planning`
or `build_server` to use the format over MCP. No client call changes
this setting.

For hosts upgrading from version 1, read `plan.status` instead of `status`,
look for `auto_started` in `events`, and check `outcome` for cancellation,
denial or rejection. Use `show_plan` wherever the host needs the step list.

Version 2 returns the same five fields for proposals, revisions,
approvals, execution, answers, navigation, denials and plan reads.

| Field | How to use it |
|---|---|
| `outcome` | Interpret this call only. A read returns `read`. A command can return `applied`, `unchanged`, `rejected`, `cancelled`, `denied`, `discarded` or `failed`. |
| `plan` | Read the phase, status, revision, coverage and open question. `plan_status` gives a progress summary. `show_plan` includes all steps and bindings. A normal response with no addressed plan has null here. |
| `issues` | Act on each `code`, `next` and `guidance`. Look in `details` for evidence such as the blocked target, step number and missing facts. |
| `events` | Inspect effects from this call, including automatic start. Reads return an empty array. |
| `result` | Read returned values such as `denied_plan`, `reapproved_plan` or the restored view number. Otherwise this is an empty object. |

For example, withdrawing a request returns
`{"outcome":"cancelled","plan":null,"issues":[],"events":[],"result":{}}`.
Stop processing that request. A later `show_plan` or `plan_status`
reports `read`. Both reads include current issues. An applied revision can
still leave `partial_coverage`. A rejected revision keeps the previous
numbering. Check `plan.coverage` for `full`, `partial` or `none` and
use the current issues for remaining work.

The card accepts the full version 2 response. For a custom UI, use
`plan.inputs` for unresolved slots, `plan.matching` for review and
handoff information, and `plan.views` for navigation capabilities.
Use the displayed `plan.question.id` as the `question_id` argument to
`answer_plan`. Check `plan.question.yes_effect` before asking. A failed
write may have taken effect. Use `recheck_plan` before another dispatch.

Python tool refusals still raise exceptions. Inspect `response` on
`ToolFailure` or `PlanningBusy`. The built-in server preserves MCP
error status and supplies the response as JSON error text. A null plan
on the error channel means no reliable snapshot was returned. Keep
the last good snapshot. A third-party MCP server controls how it reports
its own argument validation errors.

Configuration tools, layout preference utilities, recording tools and
the Python event callback retain their own return types.

### Check progress or receive updates

Use `plan_status` when a chatbot needs to know whether to wait, ask a
question or report completion. In version 2 the reply includes
`plan.step_count`, the one-based `plan.current_step` and that step in
`plan.step`. The latter two are null when no step is active. Issues and
the full question, including the ID needed for a repeat decision, remain
available. If no plan exists, `plan` is null.

Use `show_plan` to refresh a plan card, inspect bindings, or review all
steps after a change. Keep a progress summary separate from the card's
full plan. A summary cannot tell you which other steps were skipped.

A Python host can pass `on_status=queue.put` to `PlanTools(session)`
with a thread-safe queue. This optional callback lasts for that version 2
tools instance. Read `plan_status()` once for the initial state. A planning
command through the same instance, including over MCP, or a call to
`tools.external_update()` sends one status reply if the progress summary
or issues changed. Reads never trigger the callback. A command that
runs several steps sends the final progress once.

When a job or the user's work changes, update the driver's observation and call
`tools.external_update()` for the affected plan. The host owns the job
subscription and forwards relevant updates to the chatbot. ClewKit starts
no polling loop and sends no unsolicited MCP messages. Changes made
directly on `Session` bypass the callback. Use `plan_status()` to catch
up after a missed update.

The callback runs on the calling thread while the session is locked.
Queue the reply and return promptly. A callback can read the plan but
cannot advance it. A callback failure logs a warning and leaves the
command result intact. Use the command reply for its outcome and events.
The existing `register_planning(..., on_change=...)` callback is separate.

### Subscribe to plan changes over MCP

Both `register_planning(server, tools)` and `build_server(authoring, plan=tools)`
publish two read-only JSON resources with version 2. Authoring-only servers
and version 1 tools omit them. Each URI refers to the registered session.
Only share a planning server with clients allowed to read that session.

| Resource URI | Same response as | When to use it |
|---|---|---|
| `clew://plan/status` | `plan_status` | Follow progress, questions and issues. |
| `clew://plan/current` | `show_plan` | Refresh the entire plan card, including bindings and view settings. |

1. Check that the client and transport support MCP `subscriptions/listen`
   (2026-07-28) and that the server advertises `resources.subscribe`.
   Otherwise, keep using `plan_status` and `show_plan`.
2. Include one or both URIs in `notifications.resourceSubscriptions`.
   In the Python SDK use `client.listen(resource_subscriptions=[uri])`.
   After acknowledgment, read the resource once for its initial value.
3. On `notifications/resources/updated`, read the named URI again with
   `resources/read`. Multiple changes may share one notification. The
   host decides when to involve the chatbot. Reading never advances a step.
4. Close the listen stream to unsubscribe. After reconnecting, subscribe
   and read again. The server does not replay missed updates.

For example, when a review finishes the host calls `tools.external_update()`.
If ClewKit offers to resume, a status subscriber receives a notification for
`clew://plan/status` and reads the open question. No job ID or question text
travels in the notification itself. A view preference change can update
`clew://plan/current` without disturbing the status subscriber.

### Encouraging the AI to plan

An AI often skips a tool when nothing says when to use it. Call
`clew.plan_tools.planning_guide(planner)` and add the returned text to your
agent's prompt. It tells the AI to try `propose_plan` first and lists the tasks
your scenarios cover, with example requests. Build it again when scenarios change. It lists up
to 40 scenarios. `clew.mcp_server.build_server` includes the text in its server
instructions when given `plan`. With `register_planning`, add it yourself.

**Planning cannot call itself.** While the session waits for a plugin or driver
(a gap filler, itemizer, judge, classifier and so on), another call to
the same session is refused. Otherwise the AI doing that work would wait
for the plan while the plan waited for the AI. The caller sees a tool error
asking it to finish with its other tools. An unrelated call from another thread
waits up to a second for its turn first. Direct Python calls raise
`clew.handoff.PlanningBusy`. Tell your gap-filling AI not to plan, so it doesn't
waste a call finding out.

### Responding to waits and rejected tool calls

A pending result appears in the plan's `issues` with code `waiting`,
the observed facts still needed in `waiting_for` and a one-based step
number when known. Wait for the existing work. A detour may leave the
plan paused while those facts are outstanding. Once they arrive, respect
any offer to resume. When a target is known, `target` identifies the
widget and includes its authored source and element when available.

For a protected manual action or one producing a generated ID, use the
`attempt_id` on the waiting issue to associate the user's action with
its result. Call `recheck_plan` when the host has evidence. This checks
the result without clicking the button. With no generated ID, the tracker
can also accept all declared results becoming true if at least one was
missing when the wait began. A result already present at the start of
the wait cannot prove a new submission. For generated IDs, provide a
[verified receipt](#verify-a-previous-result).

A failed call leaves the plan unchanged when the session is busy or an
argument is rejected before execution. In Python, inspect `issues` on
`PlanningBusy` or `ToolFailure`. For example, a request to continue at
step 8 of a four-step plan gives `invalid_input` with `argument` set to
`step`, `received` set to 8 and `allowed_range` set to `[1, 4]`. Read
the latest plan before choosing a valid step. Step numbers must be
integers. A `planning_busy` issue names the current `operation`. Finish
that operation before issuing another planning call.

These errors belong to the failed call. They never become pending issues
on the plan. The server from `build_server` keeps the MCP error status
and carries the `issues` array in a JSON object in the error text.
If you register the tools on another server, its SDK controls argument
validation before dispatch and may prefix handler errors with tool names.
Keep a fallback for errors without structured details.

### Continuing and restoring a view

Use `advance_plan()` to take the next step from the user's current screen.
Use `continue_at_step(step=4)` to change where execution continues. Both
work without saved views. Going backwards with `continue_at_step(step=3)`
can run step 3 again, so avoid it when the user only wants to see the old view.

**Saved views are opt-in.** With no provider, the server omits
`restore_plan_view` and `plan.views.saved_views` is empty. To revisit
a view, check the tool list and the numbers in `plan.views.saved_views`.
Call `restore_plan_view(step=3)` only on an explicit request. Use 0 for
the starting view when listed. The response includes `result.restored` and the plan
with its progress unchanged. A pin or a deleted selection can prevent
restoration. Tell the user why and leave the plan in place.

### Returning to a configured render

Suppose steps 1 and 2 select sh0030 and v004. Step 3 configures a render,
step 4 submits it and step 5 opens another shot. For "show me how I
configured that render", call `restore_plan_view(step=3)` if 3 is saved.
The host saves the selection, editable preset and frame range, dock
positions and which panels are expanded or collapsed. It keeps the
submitted job and its current status outside the saved view. A job that
finished during the detour stays finished. The plan still shows step 5
as completed. Restoring again has the same effect.

If the user explicitly asks to run step 4 again, `continue_at_step`
uses the normal repeat checks. Restoring the screen grants no permission
to submit another job. Hosts validate live pins and saved record IDs
before changing the screen. If the old configuration cannot be restored
safely, report the problem and keep the current view.

### Optional host setup for saved views

Supply a `clew.plugins.ViewProvider` when creating the live session.
An object with the three methods below works without inheritance.
Keep the snapshot contents in the application. Return a unique handle
for each capture. Check current pins and selection validity on the UI
thread before applying a view. Raise `ValueError` with a user-safe reason
to refuse a restore. Leave data, jobs and the current pins intact.

Save **`views.py`** alongside the earlier examples. Run it after
`build_index.py`. This example reuses the planner from `review.py` and
creates a new shot list. It exercises the handlers behind MCP locally
so the example also works without the optional MCP package.

```python views.py
from uuid import uuid4

from clew import PlanTools, PlanTracker
from clew.session import Session
from review import Help, planner
from shots import ShotList


class ShotViews:
    def __init__(self, app: ShotList) -> None:
        self.app = app
        self.saved: dict[str, str | None] = {}

    def capture_view(self) -> str:
        handle = uuid4().hex
        self.saved[handle] = self.app.selected
        return handle

    def restore_view(self, handle: str) -> None:
        if self.app.pins:
            raise ValueError("The shot list is pinned.")
        if handle not in self.saved:
            raise ValueError("This view has expired.")
        self.app.selected = self.saved[handle]

    def release_view(self, handle: str) -> None:
        self.saved.pop(handle, None)


app = ShotList()
tracker = PlanTracker(app, library=planner.lib, stepwise=True)
session = Session(planner, tracker, Help(), views=ShotViews(app))
updates: list[dict[str, object]] = []
tools = PlanTools(session, on_status=updates.append)
tools.configure_auto_run(0)
tools.propose_plan("open shot in the shot list", {"shot": "sh0040"})
tools.approve_plan()
tools.advance_plan()
assert updates[-1] == tools.plan_status()
snapshot = tools.show_plan()["plan"]
assert isinstance(snapshot, dict)
assert snapshot["views"]["saved_views"] == [0, 1]
app.selected = "sh0050"
before = tools.plan_status()
tools.restore_plan_view(1)
assert app.selected == "sh0040" and tools.plan_status() == before
tools.restore_plan_view(0)
assert app.selected is None
session.views.clear()
```

Capture happens when execution starts and when steps complete, even
if no plan card is open. A jump can skip steps that have no view to save.
ClewKit releases obsolete handles when a plan is replaced or abandoned.
In Python, `session.views` has `saved` and `restore(number)` for these views,
and `show(number)`, `previewed` and `restore_preview(number)` for step previews.
At shutdown call `session.views.clear()`. A snapshot failure leaves
adaptive execution available. See the [design](design/plan-view-restore.md)
for the lifecycle and the reasons behind these choices.

**Server setup for integrators.** Register the live session with
`clew.mcp_server.register_planning(server, PlanTools(session))` or pass
`plan=` to `build_server`. The standalone `python -m clew.mcp_server` command
serves authoring tools only.
Connecting an MCP client alone gives the server no access to the host's UI.

### Let the user prefer a layout

A user can open, close or move panels while a plan runs and keep that layout for
later runs. Pass `layouts=` to `Session` to say where to store it. Save
**`prefer_layout.py`** to try it with a small workspace. Run it after
`build_index.py`.

```python prefer_layout.py
from dataclasses import replace

from clew import ObservedState, PlanTools, PlanTracker, Step, WidgetChangeKind
from clew.session import Session
from clew.step_layouts import StepLayoutFile
from review import Help, planner
from shots import ShotList


class Workspace(ShotList):
    """The shot list and a notes panel."""

    def __init__(self) -> None:
        super().__init__()
        self.panels = {"shot_list"}

    def execute(self, step: Step) -> None:
        for change in step.changes:
            if change.kind is WidgetChangeKind.SHOW:
                self.panels.add(change.widget)
        super().execute(replace(step, changes=()))

    def observe(self) -> ObservedState:
        return replace(super().observe(), visible=frozenset(self.panels))


def open_shot() -> tuple[Workspace, PlanTools]:
    app = Workspace()
    tracker = PlanTracker(app, library=planner.lib, stepwise=True)
    session = Session(planner, tracker, Help(), layouts=StepLayoutFile("my-layouts"))
    tools = PlanTools(session)
    tools.configure_auto_run(0)
    tools.propose_plan("open shot in the shot list", {"shot": "sh0040"})
    tools.approve_plan()
    tools.advance_plan()
    return app, tools


app, tools = open_shot()
app.panels.add("notes")  # The user opens the notes.
print(tools.review_layout()["changes"])
tools.prefer_layout()

app, tools = open_shot()
assert "notes" in app.panels
tools.use_original_layout(1)
```

The review names the step where each change starts. That is the step during which
the panel appeared, so a user can decide to keep it several steps later. The
change then holds until a later step changes the same panel, needs it open, or
needs its space. A plan without the starting step does not use it.

`StepLayoutFile` writes `step-layouts.yaml` in the folder you give it. Use the
folder you pass as `user_folder`. It stores which panels to show, hide, collapse
or expand and an optional `next_to`. Scenario files stay as they are, and search
and planning give the same results. For other storage, supply an object with
`load()` and `save(layouts)`.

To save positions, report the panels the user moved by hand in
`ObservedState.placed`, each with one panel beside it. Without that, only
visibility is saved.

Pins and panels the user changed during the current run come before a saved
layout. A pin itself is never saved. If you change a step's targets or layout in an
update, ClewKit uses your new version and `show_plan` marks the step with
`layout_outdated`. A step you raise above `USER_PRIORITY` with
[`priorities`](#optional--put-the-users-scenarios-first) keeps its shipped layout.

With `layouts=`, the MCP server also offers these tools:

| Tool | Arguments | What it does |
|---|---|---|
| `review_layout` | None | Lists the user's changes and the step where each one starts. Saves nothing. |
| `prefer_layout` | `changes`: a list of `{"widget": "notes", "step": 3}`. `step` is optional. Omit `changes` to save everything reviewed, or pass `[]` to close the review. | Saves the changes for every later run, until they are removed. |
| `use_original_layout` | `step`: a step number | Removes the saved changes that cover the step. The screen stays as it is. |

A review closes when the plan moves to another step. Call `prefer_layout` and
`use_original_layout` only when the user asks. In `show_plan`, `preferred_panels`
lists the saved panels for each step.

### Configure step navigation over MCP

Call `configure_navigation` with `{"previous_step_action": "view"}` to change
the plan card's Previous button for the current session. `show_plan` returns
the active value when there is a proposal or plan. The setting applies to the
current card and future plans in the same session until it changes or the
session ends.

| `previous_step_action` | What Previous does |
|---|---|
| `restore` (default) | Restore the earlier step's saved completed view. If unavailable, use its first preview, then an adaptive view. |
| `view` | Adapt the earlier step to the current screen. If the host has no preview callback, use a saved view when available. |

Previous can still retry a skipped step. Next uses the adaptive view when
revisiting steps and runs pending steps in order when following the plan.
Viewing or restoring a step preserves the plan's execution progress.

### Auto-run short plans over MCP

`propose_plan` automatically starts fully curated plans matched by a strong
scenario phrase when their step count is at or below the configured limit.
Approximate, ranked fallback and partially uncovered plans remain proposals.
The running plan stops at required user actions, unresolved values,
confirmations and other tracker blockers. Scenario example values are
treated as missing during auto-run.

Use `configure_auto_run` with `auto_run_max_steps` to set the inclusive limit
for subsequent proposals in the current planning session. It accepts
non-negative integers. The default is `1` and `0` requires review for every
plan. The setting lasts until changed or the planning session ends.

Look for an `auto_started` event in the `events` from `propose_plan`. If present,
use `plan.status`, `events` and `plan.question` to report the result or request
input. The plan remains inspectable and revisable. Otherwise, use the
proposal's review flow. Python hosts that need a draft can call
`Session.propose` directly.

### Run through on approval

Use `configure_run_on_approve` with the boolean `run_on_approve` to set
whether approval runs through the plan until completion or the first blocker.
The default is `false`, which keeps the host's normal approval behavior.
The setting applies to subsequent approvals in this planning session until
changed or the session ends. It has no step-count limit.

Pass `run_through` to `approve_plan` to override that setting for one
approval. `true` runs through, `false` uses normal approval behavior,
and omitting the argument uses the session default. Run-through stops for
required personal actions, missing values, confirmations and other blockers.

### Deny and re-approve a plan

Call `deny_plan` to stop the current approved plan and keep its applied UI
actions. The response contains `result.denied_plan`. Use `reapprove_plan` with
that positive integer only when the user explicitly re-approves the plan.
It restores saved progress and removes the ID from the denied list. A
stepwise host waits for the next action. Views are captured again from
the current workspace.

The optional `denied_plan` argument to `revise_plan` accepts the same
positive integer and applies only to that call. It creates a fresh
proposal without changing the denied plan or carrying its progress.
When omitted, revision targets the current proposal or approved plan.
If neither exists, it uses the most recently denied plan as a starting
point for a fresh proposal. Denied IDs are available for the planning
session and are cleared when the host clears the conversation.

### Choose matching over MCP

Use `configure_matching` with `{"default_matching":"batched"}` to change future
proposals and revisions in this session. Other sessions keep their own settings.
Changing the default leaves the current proposal and any running plan intact.
The setting lasts until you change it or the session ends.

| Value | How ClewKit handles a request |
|---|---|
| `classic` | The default. Check the full phrase and its declared result locally. An optional Itemizer can split unrelated requests and a Judge can break ties in ranked search. |
| `batched` | Keep confident phrase matches local. Split other requests locally and send all uncertain matches in one call to the batch judge. |
| `ai` | Also ask the batch judge to check confident matches, even if there is only one candidate. |

For “Please use AI for this. Open any shot and get its latest version,” the
host can call `propose_plan` with
`{"request":"Open any shot and get its latest version","matching":"ai"}`.
The next call uses the session default again. To retry an uncovered
one-step request with AI, call `revise_plan` with
`{"rejected_steps":[1],"matching":"ai"}`.
Use `"matching":"classic"` to select the default algorithm for one call.
Omit `matching` to use the session default. Only set a persistent preference
when the user requests it.

Both new modes use at most one AI request **for matching**. There is no
separate AI split, retry, or second round of tie-breaking. The host can still
resolve a missing record or fill a gap later. ClewKit can stop before asking
the judge when a requested record is invalid, no candidate exists, or a pin
blocks a known step. The proposal reports the effective `matching` mode and
whether `batch_called` is true.

The local splitter keeps quoted text together. It handles up to six parts
and requests of up to 1,024 characters. If it cannot handle the entire
request, it leaves it uncovered. A UI preference can choose between matching
examples on different surfaces. It cannot bypass the host's record checks.

For unfamiliar wording, ClewKit compares short groups of letters against the
existing examples and offers similar phrases to the judge. It skips a guess
that would simply add or drop words such as a condition. A similar phrase
can describe a different action. When `plan.matching.requires_review` is true, show the
suggested steps to the user and wait for approval before calling `approve_plan`.
In Python, `Session.start_plan` leaves such a plan in
`session.proposal` without running it. Call `Session.approve()` after review.
The host still checks record IDs and ownership. The judge cannot invent IDs,
edit note text or select a step outside the supplied choices.

**Host setup.** Pass a `BatchJudge` as `batch_judge=` to `Planner`
or `Planner.from_paths`. If your existing `judge` also implements `judge_batch`, ClewKit uses it automatically.
`clew.local_llm.LocalLLM` supports both jobs. A host that supplies only a
classic Judge gets a clear error when it requests either new mode.
Setting `max_judge_calls` or the judge weight to zero disables judging.

The plugin receives one `clew.JudgeBatch` with the full request, questions
and any revision feedback. With `batched`, a request can include three
actions yet need a decision on only the second. The answer array then has
one entry. With `ai`, all three choices go in the same batch. Each question
holds the intent and the candidate sequences of steps in order.
The optional `phrases` tuple gives the
particular wording for each run. `batch.prompt()` provides a ready-to-send
prompt. Return one zero-based index per question in order, for example
`[1, 0, 0]` for three questions. `-1` means none of the choices fit.
One rejection, malformed answer or failed call blocks the whole proposal.
A failed revision leaves the previous plan available for correction.

Python hosts can set `Session(..., default_matching="batched")`, call
`session.configure_matching("classic")`, or override `matching` on
`propose` and `revise`. The corresponding planner methods accept
the same override when used without a session.

### Configure ranking over MCP

Before proposing a plan, call `configure_ranking` on the planning server
with the full list of desired categories and any relative weight overrides.
For example, `{"categories":["keyword","meaning","ui","followed","selection_continuity"],"weights":{"selection_continuity":0.1}}`
adds one experimental signal to the defaults. The [category guide](evaluation.md#choose-ranking-categories)
describes the scores. To replace the ordinary UI score, try
`{"categories":["keyword","meaning","ui_disruption","followed"],"ui_costs":{"hide":3,"expand":0.5}}`.

The response lists the selected categories, resolved weights, any unavailable
meaning signal and any enabled operation costs. Omitted weights keep their
current values. The change affects this session until reconfigured or the
host replaces the planner. It does not write a config file. The host keeps
control of its plugins and thresholds.

Empty lists, duplicate or unknown names, weights for unselected categories,
invalid numbers and selections without a usable positive weight fail before
the planner changes. Pending proposals and running or paused plans keep
their settings. Call the tool while idle. Hosts can also call
`PlanTools.configure_ranking` directly.

### Prefer a UI route

Pass `ui_surfaces` to `Planner` or `Planner.from_paths`. Map the widget IDs
already used in your layouts to the surface names you expose to your agent.
For example, derive `{"chat": "chat", "shot_list": "standalone"}` from your
app's widget registry. Both `chat` and `chat/input` use the widget ID
`chat`. You can reuse the same scenario files and bundled search index.

Advertise your supported surface names in your agent's instructions. For
“chat first, standalone panels if needed,” call `propose_plan` with
`{"request": "Inspect shot sh0040", "ui_preferences": ["chat", "standalone"]}`.
The first name is the strongest preference. The agent needs your surface
names and can leave widget resolution to the app.

A non-empty list adds the `ui_preference` ranking category for this request.
It uses ranked search even when an authored phrase matches the request, so
other relevant routes can compete.
Adjust its relative weight in the host's ranking config or through MCP.
For example, call `configure_ranking` while idle with
`{"categories": ["keyword", "meaning", "ui", "followed"], "weights": {"ui_preference": 0.5}}`.
The list activates the category and the weight determines its influence.
Set the weight to zero to remove its influence.

ClewKit uses the `action` and `explanation` targets to favor matching surfaces when
shortlisting relevant candidates and when scoring the proposed route.
Unlisted or unmapped surfaces earn zero in this category. Search relevance
thresholds and pin checks still apply. This is a soft preference, so a
proposal can include steps on other surfaces.

To switch to the panels, call `revise_plan` with
`{"rejected_steps": [], "ui_preferences": ["standalone"]}`. ClewKit scores
unfinished work again from the current UI and carries forward completed work
and explicit rejections. Omit the list to keep the current preference or
send `[]` to clear it. A new proposal gets its own list. The proposal returns
`ui_preferences` so the host can use it when deciding where to render any
generated UI. See the [design notes](design/ui-preferences.md) for scoring.

### Revising a proposal over MCP

Send the user's correction in the same `revise_plan` call as the rejected step numbers,
for example `{"rejected_steps": [3, 4], "note": "Show this shot's tasks instead of its versions"}`.
Check `outcome` and read the `guidance` in any remaining `issues`.

- With `outcome` set to `rejected`, the existing plan is still current. The host can ask a
  follow-up or submit the same rejected step numbers and note with `revised_intents`,
  the full ordered list of intents including the accepted ones.
- With `outcome` set to `applied`, the proposal contains the parts ClewKit could plan and
  lists the remaining work in `plan.matching.uncovered_intents`. The host can handle those parts or
  ask for clarification and revise the new proposal.

An unresolved correction adds a `step_rejected` issue to the reply, `show_plan`
and `plan_status`. A failed revision keeps `details.rejected_steps` in the current
numbering and prevents approval of that proposal until corrected. After a
successful revision, read the new
steps before revising again. The covered work remains available for approval.

A `cancelled` outcome ends that request without delegating any work. A
`denied` outcome identifies a stopped plan by `result.denied_plan`. Resume it
only after explicit approval with `reapprove_plan` and that ID. Reapproval
consumes the ID, so a late retry cannot repeat the action.

When you revise a proposal with no covered steps, write each named selection as its own
intent. The same handling applies when you reject an uncovered intent in a mixed proposal
and keep the current UI preferences. If a selection matches an authored phrase, its value
carries forward until another intent selects a different value for that slot.

## Let the host choose a record during the plan

For requests such as “pick any shot and open its latest version,” author an
example phrase for the delegated choice. A phrase resolver can return a
`PhraseResolution` with known `bindings`, curated prerequisite steps in
`before`, and `deferred_slots=frozenset({"shot"})`. Use `<shot>` in every step that
refers to that record, including the facts and control addresses. Mark a slot
as deferred only when the user has delegated the choice.

- If the host already knows the value, it can supply `bindings` to
  `Session.propose` or the MCP `propose_plan` tool. Example rows do not supply
  deferred values.
- Otherwise implement `resolve_slots(request)` on the session's GapFiller.
  ClewKit calls it when the plan reaches a step that needs the value, after
  checking the step's known prerequisites. The request includes the names,
  existing bindings, current step, original intent and fresh observed state
  with pins. Query the host data and return a `SlotFillResult` with validated
  values. Leave UI actions to the curated steps.
- If the data is still unavailable, return concrete `defer_until` facts,
  such as a particular list finishing loading. ClewKit retries the lookup when
  those facts are observed. The host can drive this with `Session.advance`
  or MCP `advance_plan`. If the lookup cannot produce a value, supply one
  with `Session.bind` and `Session.recheck_gap`, or MCP `set_slots`.

The API exposes the pending choice through `proposal.plan.deferred_slots`.
MCP exposes unresolved delegated slots as `deferred_slots`, and `unbound`
shows the first step that needs each value. Once resolved, the plan keeps
the same value across downstream steps, waits, detours and jumps. The
tracker verifies the concrete step's results against the observed UI.

## Bind records that will be created during the plan

An angle-bracket slot such as `<asset>` or `<version>` can refer to an existing
record or to one that a step will create. Use a stable host reference in the
scenario's targets and facts. For an existing record, the phrase resolver can
check the reference against live data. For a new asset, the reference can come
from the requested name. For
“create a new version,” the host can bind the known parent and allocate a
request-scoped reference for the future version. Allocating that reference
requires no row or path for the version.

Carry the same reference through the creation result and the downstream
requirements and targets. When the create action succeeds, the host
associates the reference with the actual ID assigned by storage. The
driver's observation should report the reference only after the record
exists and should verify the parent for a version. Downstream actions
resolve the same reference to the ID even if another version appears while
the plan is paused. This pattern uses host-side ID resolution through
`PhraseResolver` and the driver.

### Follow work done outside the plan

After an ordinary user action changes the app's selections, facts or panels,
call `PlanTools.external_update()` or `Session.external_update()`. Queue the
call until the driver has returned and the changes are visible to
`observe()`. Refresh the card from `show_plan()` when events arrive.
Reading plan status alone leaves progress unchanged.

For example, a user can open notes before selecting a shot. The notes step
shows `verified` while the shot step remains current. Selecting the shot can
then finish the plan. Each newly verified step emits a `skipped` event
because ClewKit has no action to execute. Repeated notifications are harmless.

The same observation must satisfy the step's selection guards, requirements
and all declared results. Include record IDs in facts so a save on another
shot cannot count. A step with only layout changes needs every change to
hold. Personal actions need explicit results. A later result alone never
proves an earlier action. Verified steps retain their progress if the user
changes screens. Execution still checks the requirements of remaining steps.

Review, detours and open questions suspend this check. Independent steps can
finish during a native wait. A result observed before the wait begins can
complete that step. Once the wait starts, its resume behavior below applies.

If a step must follow another, declare the earlier result as a requirement.
For example, collecting a job's output requires the submission for that job.
While the submission is unverified, seeing an old output cannot complete the
collection step. Independent steps remain eligible.

Non-repeatable actions, steps with generated outputs and recorded attempts
keep their existing receipt and repeat checks. A matching screen alone
cannot complete these steps through a passive update.

After reconnecting, pass a fresh `ObservedState` to `Session.reconcile`.
It saves changed progress without dispatching work. Duplicate observations
leave the stored version unchanged. With MCP, subscribe to
`clew://plan/current` to see later steps complete when the compact
`clew://plan/status` still points to the same step.

### Author a step that waits for external results

Give the wait its own step anchor and describe the observable facts with
`Then` and `And` lines. Set `perform: wait` on that anchor's layout YAML
entry. For example, a modeling workflow can use a result that says the
current edit has a published model version. Define that phrase in the host
vocabulary and report the fact only when the driver observes the version.

A wait entry contains only observable results. Once all its facts are true,
ClewKit can offer to resume. Jumping to a later step skips the wait entry.
Keep any required facts on the later step so the ordinary gap handling can
recover them or ask the host for help.

The [external-save reference host](../examples/external_save/README.md) shows
polling, SSE, and a Refresh button. Hosts with several plans on one UI can use
[`ExternalWaits`](design/external-wait-routing.md) to show readiness for each
plan and continue only the focused plan. Automatic continuation is opt-in.

Use `configure_auto_continue` with the boolean `auto_continue_after_wait`
to set the session's preference. `false` (the default) offers to resume after
the host observes an external result. `true` automatically accepts that offer
for the approved waiting plan. A detoured plan still asks before resuming.
The setting applies to current and future plans until changed or the session
ends. The plan card shows the same setting as a checkbox.

### Defer a gap until its data exists

A gap filler may need a record that a later step is going to create. Return
`GapFillResult(ok=False, defer_until=frozenset({Fact.of("exists", ref=version_ref)}))`
to say when the filler can retry. The fact must use concrete values from
the plan, such as the bound host reference for the future version. The
driver should report the exact fact once it can observe the record.

ClewKit records the deferral and emits `gap_deferred`. It can bring forward
pending guided steps whose declared results supply those facts or their
prerequisites. The original step numbers stay the same. A producer runs
only when its own requirements are met, and normal pin and layout checks
apply. When no producer is ready, the plan waits. If the record arrives
from outside the plan, call `Session.advance()` when the host observes the
change. After a detour, resume the plan to recheck from the current view.

Once the readiness facts are observed, the session retries the gap filler
with current pins and verifies the gap's requested facts against fresh
observations. Dependent steps can proceed once their requirements are
observed. The same flow applies to a planned prerequisite gap and to a gap
found during execution. A [SQLite regression](../tests/test_runtime_data.py)
exercises this with a filler that indexes a version after SQLite allocates
its row ID.

### Regression measurements

The [runtime data tests](../tests/test_runtime_data.py) load three
[authored scenarios](../tests/fixtures/runtime_data), propose plans from
requests and run the plans through a driver backed by in-memory SQLite.
Each case runs with two sets of request values outside the Examples tables.

| Case | Runs | Exact guided routes | Completed | Wrong results blocked |
|---|---:|---:|---:|---:|
| Inspect and approve an existing asset | 2 | 2 | 2 | 0 |
| Create and approve an asset with no initial row | 2 | 2 | 2 | 0 |
| Create and approve a version of an existing asset | 2 | 2 | 2 | 0 |
| Resume approval after a detour adds a newer version | 2 | 2 | 2 | 0 |
| Create the wrong version and stop before approval | 2 | 2 | 0 | 2 |

The eight completed runs each verified that both actions used the same
database ID. In both wrong-result runs, an already-approved older version
existed under the correct parent. The tracker still stopped before the
approval step.

Run `uv run pytest tests/test_runtime_data.py --junitxml=runtime-data.xml -o junit_family=xunit1`
to export the per-case counts for guided steps, database actions, completed
plans and blocked wrong results. These counts measure the authored phrase
route and host integration with SQLite.

## Recover an action without repeating it

Read `issues` on a proposal, a running tool result, `plan_status` or
`show_plan`. Branch on `code` and `next`, use `guidance` for the
explanation and inspect `details` for `step`, `ref` and `target` evidence. Step numbers start at one. Targets include
the widget, element and authored Python or QML source when known.
These references locate controls. They do not grant permission to act.

| Code | Host response |
|---|---|
| `observation_failed` | Reconnect and read the screen. No action was dispatched on this attempt. |
| `outcome_unknown` | Execution or the subsequent observation failed. Check for a result before trying again. |
| `result_unverified` | The driver returned but required facts or generated outputs are missing. Inspect the indicated result. |
| `repeat_confirmation_required` | Display the prior action and request a decision before repeating it. |

Call `recheck_plan` for a read-only check. If the issue clears, use the
updated progress. For `confirm_retry` or `confirm_repeat` questions,
send the user's decision with the current `question_id` in `answer_plan`.
A negative response pauses. A positive response authorizes at most one
dispatch after fresh checks. Refresh after a stale answer. Never turn a
blocked retry into an instruction for another tool to perform the write.
Ordinary questions still accept just `yes`.

For `confirm_repeat`, use `plan.question.confirm_tip` as the confirmation
button tooltip and accessible description (`confirm_tip` in version 1).
If absent or null, explain that the step can run once more. For `confirm_retry`,
warn that the previous attempt may already have succeeded.

### Verify a previous result

A driver can implement `clew.ResultProvider` alongside `Driver`. Record
`step.attempt_id` with the actual operation when executing the step.
Implement `lookup_result(attempt_id, step, bindings)` as a read-only
lookup. It runs immediately after execution and when rechecking a prior
attempt. Return `None` if there is no unique verified match, if access
changed, or if you cannot verify every effective input, including app
defaults. Only use a manual action or gap filler result if the host
can associate it with that exact operation.

Return `clew.StepReceipt(attempt_id, inputs, facts, outputs)` for a
verified match. Include the actual bound inputs, a frozenset of resulting
facts and the generated slot values. For example, when a definition
produces the slot `<ticket>`, the outputs might be `{"ticket": "4821"}`
and the corresponding fact `Fact.of("created", job="4821")`.
ClewKit checks the attempt ID, bindings, facts and output names before
binding the ID for later steps. It never extracts IDs from free text.
Keep the provider available for generated IDs. Without it a protected
action can still use confirmation, but an unverified output blocks
progress. No YAML reuse fields are needed. See the
[authoring guide](getting_started.md#ask-before-repeating-an-action).

## Recover a partially covered plan

Keep the ordered `uncovered_intents` on the proposal and on running status
reads. Each `partial_coverage` issue identifies the one-based intent and
the step that needs host help. Two identical requests can occupy different
positions. Do not repeat the guided prefix. After a gap is resolved or
explicitly skipped, refresh the list before doing more work.

When a gap is active, use its more specific issue. A `missing_requirement`
lists the slots or facts to supply. A `gap_unverified` means success could
not be established. Check `plan.question.yes_effect` before calling `answer_plan`.
`skip_if_still_unverified` can skip unfinished work, while `recheck_only`
requires the actual choice or user action. A pin question asks for a
fresh check and does not grant permission to remove the lock.

## Reopen a workflow

Use the planner and sample driver above to save a proposal. This example
creates two independent Python books with the same owner, chat and database
file. The second worker can show the first worker's plan without rerunning
the planner. The example also copies the plan to a [forked chat](#fork-a-chat-and-its-plans).
Use a persistent location in production. The temporary folder
only exists for the duration of this example.

```python reopen.py
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from clew import PlanTools, PlanTracker
from clew.persistence import Conversation, SQLitePlanStore
from clew.session import Session
from clew.workflows import PlanBook, SessionHooks
from review import Help, planner
from shots import ShotList


def worker(store: SQLitePlanStore, chat_id: str) -> PlanBook:
    chat = Conversation("artist", chat_id)

    def open_workflow(slot: str) -> PlanTools:
        tracker = PlanTracker(ShotList(), library=planner.lib, stepwise=True)
        session = Session(
            planner, tracker, Help(), store=store, conversation=replace(chat, slot=slot)
        )
        tools = PlanTools(session)
        if session.state is None and session.proposal is None:
            tools.configure_auto_run(0)
        return tools

    return PlanBook(open_workflow, store=store, conversation=chat)


with TemporaryDirectory() as folder:
    database = Path(folder) / "review.sqlite"
    first = worker(SQLitePlanStore(database), "daily-review")
    plan = first.propose("open shot in the shot list")["plan"]
    assert isinstance(plan, dict)
    shared = SQLitePlanStore(database)
    second = worker(shared, "daily-review")
    assert second.summaries()[0]["id"] == plan["id"]
    assert second.open(plan["id"]).show_plan()["plan"] == plan

    # Save the plan at a message the user can branch from.
    source_id = plan["id"]
    second.link(source_id, "message-5")

    # The chat service has created a child session with its own ID.
    child = worker(shared, "alternate-review")
    checkpoints = {source_id: "message-5"}
    copied = second.fork(
        "fork-42", tuple(checkpoints), destination=child, messages=checkpoints
    )
    child_id = copied[source_id]
    assert child_id != source_id
    assert child.summaries()[0]["id"] == child_id
    assert second.summaries()[0]["id"] == source_id
    assert second.fork(
        "fork-42", tuple(checkpoints), destination=child, messages=checkpoints
    ) == copied

    # A second fork, this time through the host's shared session handler.
    books = {"daily-review": second, "lighting": worker(shared, "lighting")}
    cards: dict[str, dict[str, str]] = {}

    def references(parent: str, branch: str) -> list[tuple[str, str]]:
        if (parent, branch) != ("daily-review", "lighting"):
            raise PermissionError("Unknown fork")
        return [(source_id, "message-6")]

    hooks = SessionHooks(
        books.__getitem__, references, lambda chat, ids: cards.update({chat: dict(ids)})
    )
    hooks.on_message("daily-review", "message-6", [source_id])
    hooks.on_fork("daily-review", "lighting")
    visible = [cards["lighting"][source_id]]
    assert hooks.on_resume("lighting", visible)[0]["id"] == visible[0]
```

For MCP, call `register_book(server, book)` from `clew.mcp_server` on a
server scoped by the host to the authenticated conversation. A Python
client and an MCP client can open the same workflow. The host can supply
`authorize` to PlanBook to recheck access on each book operation. Revoke
old sessions when the account changes. Keep credentials in the host.

| MCP operation | Inputs and lifetime |
|---|---|
| `create_plan` | Supply a request and optionally a unique operation ID. Retry with the same ID after a lost reply. |
| `list_plans` | Set offset (default 0), limit (1–100, default 25) and optional visible plan IDs as slots for this read. |
| `plan_command` | Send plan ID, revision, planning tool name as action and optional arguments. Supply the card's state version to guard a decision and reuse an operation ID only for retries of the same action. |
| `plan_history` | Choose revisions, steps, details, events or attempts. Supply a history position (default 0) for steps and details. Offset and limit apply to this page. |
| `link_plan` | Retain a saved plan at a host message ID. Repeating the ID recovers that reference. |
| [`complete_session_fork`](#finish-a-chat-fork-over-mcp) | Optional. Supply the existing child ID to finish a host-confirmed branch. |
| `fork_plans` | Supply plan IDs and a unique operation ID. The optional messages map chooses a retained message per plan. Omit it for current versions. This tool forks within the current chat only. |
| `clew://plans/versions` | Read the current change tokens. Subscribe for this connection and read again after reconnecting. |

A client without subscriptions can call `list_plans` to refresh visible
cards. Host-only view data stays outside these responses. See the
[storage guide](design/durable-conversations.md) for recovery and maintenance.

## Fork a chat and its plans

**When a user forks a chat, the host must also fork the ClewKit plans
the new chat can continue.** Copying messages alone leaves their cards
pointing at the original plans. An approval could advance the original
chat, or the new chat could fail to find the plan. Reopening the same
chat after sign-in uses its existing IDs and needs no fork.

Wire this into one shared session handler so every entry point, including
keyboard shortcuts and agent requests, follows the same steps.

1. At each branchable message, save the relevant plan checkpoints with
   `book.link(plan_id, message_id)` or MCP `link_plan`. Keep the mapping with
   the chat history. A plan can appear in many messages.
2. When the chat service creates a branch, retain the source and child chat
   IDs, the fork point and a unique operation ID. Select each plan in the
   copied history once. For an earlier fork, use the last linked message
   for each plan at or before the boundary. Exclude later plans. If a
   checkpoint is missing, explain that the plan cannot be restored there.
   Substituting today's state could show an approval that happened later.
3. For a nonempty selection, call `source.fork(..., destination=child)`
   as in [reopen.py](#reopen-a-workflow). Both books need the same owner
   and the same fork-capable store instance. Supply one `messages` entry
   per plan for a historical fork. Omit it to copy the current states.
   MCP `fork_plans` always targets its own chat. An MCP host creating a
   separate chat needs a server-side handler that can access both books.
4. Use the returned old-to-new plan IDs to rewrite the child cards.
   Load each copied card before enabling actions so it uses the new
   question IDs. The parent keeps its own IDs and progress. A copied
   submission retains its receipt. Forking never runs a step.

SQLite publishes the selected plans together. The chat service saves its
own data separately. If copying plans or saving the new links fails,
keep the child cards inactive and offer a retry. Reuse the child chat,
operation ID, selection and checkpoints. Retrying the ClewKit call after
a lost reply recovers the same IDs. Creating another chat would produce
another branch.

### Connecting a session provider

For a client that supports [ACP session forks](https://agentclientprotocol.com/rfds/session-fork),
handle the successful `session/fork` response where the client knows the
source session and receives the child ID. Map the requested cursor to the
host's message boundary. If the agent chose the boundary, check the copied
history before selecting checkpoints. An ACP cursor and a ClewKit message
ID belong to different systems.

ClewKit does not receive an automatic fork notification over MCP. If
the host can also fork outside the ACP client, route its session events
through the same handler. For example, [Pi extensions](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md#session_before_fork)
can capture the source at `session_before_fork` and finish on
`session_start` with reason `fork`. Persist the pending fork across the
extension reload. Copy plans only after the host confirms the fork.

## Register host session hooks

Use `clew.workflows.SessionHooks` for every chat entry point that can
create a branch. Register the callbacks once in your host. In the
[SQLite example](#reopen-a-workflow), `resolve` opens an authorized book for
the requested chat. `references` verifies the source and child relationship
and yields the **source** plan and message IDs in the order they appeared
in the copied transcript. Keep this original list for retries. `publish`
stores the mapped IDs on the child cards. In production, commit that
update and the child's ready status together.

| Event | Call | Effect |
|---|---|---|
| A message becomes branchable | `hooks.on_message(chat, message, changed_plan_ids)` | Retains one checkpoint per distinct plan. Retry the same message if a write fails. |
| A chat appears or reconnects | `hooks.on_resume(chat, visible_plan_ids)` | Reads up to 100 distinct card summaries. An empty list reads no plans. |
| The chat provider confirms a fork | `hooks.on_fork(source, child)` | Copies the last included checkpoint for each plan, publishes the ID mapping and returns it. |

The source and child chat IDs identify one fork. If publication fails,
call `on_fork` again with those IDs. A fresh worker can recover the same
copies. The host callbacks must be safe to retry. Reject unrelated chats
in `references`, even for the same owner. Return an empty iterable only
when the copied history really contains no plans.

## Host integration checklist

Choose integrations according to the features the app offers. The core
planner works locally with no storage, protocol adapter or model.

| Feature | What the host supplies | If omitted |
|---|---|---|
| Sessions across logins | A durable store, stable owner and chat keys, and an access check on each book | A live session ends with its worker |
| Multiple chats and forks | Message references and session hooks on every fork path | Copied cards cannot safely control independent plans |
| Multiple devices | Shared storage, version subscriptions or polling, and stale-write checks | Reopen or refresh to see other workers' changes |
| Restore widgets | View capture and restore plus a compatible `host_state` adapter for restart | Plan progress can return without the previous screen |
| Repeat protection | Author `repeatable: false` for consequential actions and report attempt receipts | Ordinary steps are repeatable |
| Async work | Forward results or reconcile with the service after reconnecting | A saved wait remains pending until the host reports its outcome |
| Deletion and retention | Provider-specific policy for stored plans, references and backups | Removing a chat from a list leaves separately stored plans intact |
| Remote models and traces | Optional model plugins and an exporter configured by the host | No remote model or trace exporter is required |

[ACP session history](https://agentclientprotocol.com/protocol/v2/session-setup)
can restore chat messages. Replaying text must never invoke a previous
action. [MCP Apps view state](https://apps.extensions.modelcontextprotocol.io/api/interfaces/app.McpUiSetViewStateRequest.html)
can remember a presentation choice such as an expanded card when the
host supports it. Read approvals and progress from the plan store.
An external [MCP Task](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks)
can expire. Save its ID with the host's receipt and verify the outcome
before resuming. An expired handle alone cannot justify another submission.

## Connect an ACP client

Register the [session hooks](#register-host-session-hooks) at the point
where your app wires its Agent Client Protocol (ACP) commands. Check the
agent's advertised capabilities before offering a fork or resume command.
Pass the bound Python methods to `clew.acp.wrap_fork` and
`clew.acp.wrap_resume` once. Use the returned callables for every entry
point. ClewKit leaves the original client untouched and requires no ACP
dependency of its own.

The example uses a small stand-in for the client's two async methods.
In the host, pass `client.fork_session` and either `client.load_session`
or `client.resume_session`. Supply the session ID first or by
`session_id=`. The wrappers forward all options and return the original
response. The fork response must have a `session_id` attribute.

```python acp_chat.py
import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never

from clew.acp import wrap_fork, wrap_resume
from clew.persistence import Conversation, SQLitePlanStore
from clew.workflows import PlanBook, SessionHooks


@dataclass
class Reply:
    session_id: str


async def fork_session(session_id: str, cwd: str) -> Reply:
    assert session_id == "parent"
    return Reply("child")


async def resume_session(session_id: str, cwd: str) -> None:
    assert session_id == "child"


def display(chat: str, cards: list[dict[str, object]]) -> None:
    assert chat == "child" and cards == []


async def run(store: SQLitePlanStore) -> None:
    # This chat has no plan cards. Reopening it never creates a workflow.
    def unused(slot: str) -> Never:
        raise AssertionError(slot)

    def book(chat: str) -> PlanBook:
        return PlanBook(unused, store=store, conversation=Conversation("artist", chat))

    def references(parent: str, child: str) -> list[tuple[str, str]]:
        if (parent, child) != ("parent", "child"):
            raise PermissionError("Unknown branch")
        return []

    published: dict[str, dict[str, str]] = {}
    hooks = SessionHooks(
        book, references, lambda child, ids: published.update({child: dict(ids)})
    )
    fork = wrap_fork(fork_session, hooks)
    resume = wrap_resume(resume_session, hooks, lambda chat: [], display)
    result = await fork("parent", cwd="/studio")
    assert result.session_id in published
    await resume(result.session_id, cwd="/studio")


with TemporaryDirectory() as folder:
    asyncio.run(run(SQLitePlanStore(Path(folder) / "chat.db")))
```

Storage, reference selection and publication run in a worker thread.
Supply thread-safe callbacks. The visible-ID and display callbacks run
on the caller's event loop after the provider returns. If replay finishes
later, refresh again with `on_resume` when the transcript is ready.

A rejected or cancelled provider call leaves the plans alone. If the
provider returns a child and linking fails, catch `clew.acp.ForkPending`.
Keep its `source` and `child` IDs with the pending branch and retry
`hooks.on_fork(error.source, error.child)` on a worker. Sending another
ACP fork request could create a second chat. If the connection drops
before a reply arrives, reconcile the provider's history first.

These wrappers observe only calls made through them. Session switches,
provider-native commands and deletions outside this path still need host
events. See [the ACP fork specification](https://agentclientprotocol.com/rfds/session-fork)
for capability negotiation and cursor semantics.

## Finish a chat fork over MCP

By default, `register_book(server, book)` exposes only same-chat branching
through `fork_plans`. To let a trusted client finish a separate chat fork,
call `register_book(server, book, session_hooks=hooks)` with the
[host's SessionHooks](#register-host-session-hooks). The setting accepts
a `SessionHooks` instance or `None` (the default) and applies for that
server registration. Register once per authenticated source conversation.
An MCP connection alone carries no notification that a chat was copied.

After the chat provider confirms a child, call `complete_session_fork`
with its required nonempty string `child_session_id`. The host must
verify that the current user may access both chats and that the child
actually came from this source. The server takes the source from the
registered book. The host supplies the retained message references.
The caller cannot choose another owner or override the copied history.

| Request or reply | Example |
|---|---|
| Tool arguments | `{"child_session_id":"lighting"}` |
| Success | `{"outcome":"applied","plan":null,"events":[],"result":{"plans":{"old-id":"new-id"}},"issues":[]}` |
| Missing access or checkpoint | `{"outcome":"rejected","plan":null,"events":[],"result":{},"issues":[{"code":"fork_unavailable","details":{},"next":"ask_user","guidance":"Check chat access, parentage and retained message checkpoints."}]}` |
| Publication failed | `{"outcome":"rejected","plan":null,"events":[],"result":{},"issues":[{"code":"fork_pending","details":{},"next":"retry","guidance":"Keep child cards inactive. Retry linking the same child chat."}]}` |

After success, reconnect to the child's server and read its visible cards
with `list_plans`. After a failed write or lost reply, keep controls
inactive and repeat the call with the same child ID. This operation
never creates a chat or runs a step. Use one integration path per fork.
A host already using `wrap_fork` does not need the extra MCP call.
