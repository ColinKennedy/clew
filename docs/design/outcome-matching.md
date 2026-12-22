# Can the planner tell which action has the requested result?

In “go to the animation task and then set it to in progress”, one
candidate would set the status to pending review. Searching the second
part leaves two keywords, “set” and “progress”. Both routes matched
one. Sending for review normally follows choosing the animation task,
so it got full credit for following the previous step. The update route
also paid a penalty for selecting the task again. Before the judge, the
scores were 0.80918 and 0.78044. A difference of 0.02874 is within the
0.03 margin. We want to rule out a contradictory change before judging.

## Plan agreed before changing the matcher

- [x] Freeze new example projects inside ClewKit first. Check exact
  actions, target IDs, changes, reads, and cases that must stop. Keep
  two domains out of development scoring until the first final run.
- [x] Bring the [local search](matching-trials.md#how-much-works-without-a-model)
  into the installed planner. Keep the direct route fast. A host can
  omit AI entirely. A cancellation or failed record check still stops.
- [x] Check the requested result before asking the judge. Test the
  two reported ties, ambiguous cases, and requests for different values.
- [x] Recognize different ways to request the same change using the
  existing examples, requirements and results. No extra author syntax.

Start from ClewKit `eed200e` and QML-test `3f08536`. The local planner
completed 200/232 and 18/56 separate rewrites. Keep every known success,
stop all known refusals and reject any new wrong action. Aim for the
prototype's 37/56 on the short requests and at least ten percentage
points more correct automatic outcomes on the new reserved examples.
Measure planning and elapsed time on the same successful requests.
Report any regressions and count review separately.

## Before changing the matcher

The [four projects](../../tests/fixtures/outcomes/README.md) contain
synthetic requests written before the scenario examples. Each has two
records, two competing changes, a selection and a read. The driver
independently applies the chosen widget targets. A correct result needs
the exact actions, correct answer key, unchanged other record, and no
model, review, example defaults or unfilled slots.

| Set | Completed automatically | Correctly stopped |
| --- | ---: | ---: |
| Newsroom and dispatch | 13/48 | 48/48 |
| Helpdesk and mixer, reserved | 11/48 | 48/48 |

Only aggregate scores were inspected for the reserved projects.
Run `uv run pytest tests/test_outcome_projects.py` for the regression
checks. A passing test for an unsolved request can still mean the
planner declined it. Count only verified automatic completions above.

## First results during development

1. A complete field name and owner can identify a read. “Show all the
   shots for this project” points to an authored list of shots. Keyword
   retrieval of individual steps had returned just project selection.
   Matching the field brought the development set to 17/48, the original
   set to 202/232 and the short requests to 21/56.
2. A change can name the value in an authored result. Require the same
   selected owner as the result and account for every word around the
   value. The host verifies any supplied ID. This brought the sets to
   40/48, 203/232 and 25/56. Both reported ties were gone. No old
   automatic success was lost.
3. A literal splitter that returns the input unchanged exposed a separate
   defect. The frozen code proposed actions on 25/48 unsupported development
   cases. The first two changes still let 21 through. A host that verifies
   records now gets a gap when the original request fails verification.
   The same splitter produced zero unsafe proposals after this change.
4. In pre-split planning, constraining only the last step still let the
   whole preceding scenario send the task to review. Constrain both
   the requested selection and the change before ranking. Leave genuinely
   competing results to the existing ambiguity checks.

## Candidate before the reserved run

The original word matcher still has first choice. The additional search
uses ordinary examples and the existing facts. All inferred matches go
through the same host lookup, selection, pin and prerequisite checks.
The earlier experiment runs on its original phrase index so the saved
comparison remains reproducible.

- **Equivalent results.** A change must have a single fixed result on
  the same record as its selection requirement. A positive command must
  mention the value in full. “Start the task” and “begin work on the task”
  describe that same step, so “start working on the task”, “move the task
  into work”, “mark the task as started” and “make the task in progress”
  reach the same value. Tests remove the supporting examples one at a
  time and check a different owner and activity in a pump controller.
  The activity alone never establishes the value.
- **Short commands.** Keep the precise requested field, qualifier or
  action. A repeated noun may include a single spelling error only
  when the selection command and original ID are intact. No record
  lookup tries a corrected ID. Shortening a qualified field can require
  review, as in “read job result” without the monitor name.
- **Language coverage.** A small number of English forms cover looking
  up a record, handing something over for a named purpose and ways of
  referring to the current record. These depend on evidence for the
  entire operation. They use no host-specific identifiers or new syntax.
  We did not bring over the prototype's broad keyword substitution.
  It can lose an important qualifier such as “simulated” or treat a
  possible name like `xhot` as a misspelled owner.
- **Model behavior.** Classic returns a gap instead of letting a splitter
  authorize an unmatched example. This also applies without a resolver.
  In the two optional modes an always-accepting test judge used to get
  18 unsupported development suggestions for review. Excluding unsupported
  changes and unrelated fields stopped all 18 before a call. Forced AI
  still checks every accepted clause together.
- **Cost.** Recomputing the same tables for every planner took about
  6.5 ms for the 189 examples. Caching the last eight matching catalogues
  took about 0.1 ms on reuse. The first build still pays that cost.
  Requests, live checks and choices are outside the cache.

Before scoring the reserved projects a second time, the in-memory
workflow reached 211/232 original requests and 38/56 rewrites automatically.
Another two rewrites needed review. Newsroom and dispatch reached 42/48.
All 201 original and 48 development refusals stopped. The offscreen
run of the frozen code reproduced the 200/232 and 18/56 starting point.

The first run of candidate `026e523` on the reserved projects completed
19/24 helpdesk and 19/24 mixer requests. All 48 near misses stopped.
That is 38/48, up from 11/48. These results preceded the chat report below.

## “Select the latest anim version”

Reproduced the user's five rows with ClewKit `d3920d5` and QML-test
`bdc1810`. The initial version was `ORBIT_sh0060_comp_v002`. A test
splitter returning exactly the recorded “Select the latest version”
caused the ranker to offer both steps in the notes scenario. It used
`version_list/row[latest]`, retained the comp binding, and added an
unrequested read. The local outcome checks prevent that substitution
but cannot determine which row an unfamiliar qualifier refers to.

Keep the qualifier on the original request. The host knows how to
restrict its rows, and must explicitly confirm both the qualifier and
an exact selection ID. Without both, leave the request uncovered.

The offscreen QML test now selects `ORBIT_sh0060_anim_v001` in one
action through the in-process and MCP drivers. It preserves the original
command, does not read notes, and never calls the splitter. A separate
folder and draft test exposed a stale proposal binding even with the
right click target. ClewKit now uses the confirmed ID for the target,
the selection it expects to observe, and the proposal binding. A change
of folder before approval prevents the click. The host still owns the
meaning of “signed” or “anim” and the ordering of its records.
