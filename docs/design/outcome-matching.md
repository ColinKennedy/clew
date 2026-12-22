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
- [ ] Bring the [local search](matching-trials.md#how-much-works-without-a-model)
  into the installed planner. Keep the direct route fast. A host can
  omit AI entirely. A cancellation or failed record check still stops.
- [ ] Check the requested result before asking the judge. Test the
  two reported ties, ambiguous cases, and requests for different values.
- [ ] Recognize different ways to request the same change using the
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
