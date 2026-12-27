"""Keep the evaluation inputs frozen. Share the additional checks with the real host."""

import json
from typing import NotRequired, TypedDict

from request_suite import FIXTURES, OUTCOMES, Outcome, read_cases


class MeasuredCase(TypedDict):
    case: str
    screen: str
    request: str
    review: bool
    selection: NotRequired[dict[str, str]]
    executed: NotRequired[list[str]]
    reply: NotRequired[str | list[str] | int | bool]
    outcome: NotRequired[str]


class Extra(TypedDict, total=False):
    selection: dict[str, str]
    executed: list[str]
    reply: str | list[str] | int | bool


CASES: list[MeasuredCase] = [
    json.loads(line)
    for line in (FIXTURES / "matching-effects.jsonl").read_text(encoding="utf-8").splitlines()
]
REWRITES = [c for c in CASES if c["case"].startswith("rewrite-")]

# The original experiment had no workflow result for these three rewrites.
# Use the same selection and returned data as the fully spelled requests.
_EXTRA: dict[str, Extra] = {
    "rewrite-079": {"selection": OUTCOMES["pick-shot-4"]["selection"], "executed": ["pick-shot"]},
    "rewrite-094": {"selection": OUTCOMES["pick-shot-4"]["selection"], "executed": ["pick-shot"]},
    "rewrite-108": {
        "selection": OUTCOMES["read-shot-frames-5"]["selection"],
        "reply": OUTCOMES["read-shot-frames-5"]["reply"],
        "executed": ["read-shot-frames"],
    },
}
_PLANS = {r["case"]: r["outcome"] for r in read_cases("local-plans.tsv")}
MEASURED: list[MeasuredCase] = [
    {**c, **_EXTRA.get(c["case"], {}), "outcome": _PLANS[c["case"]]}
    for c in CASES
    if c["case"] in _PLANS
]

_PICK, _START = OUTCOMES["pick-task-start-task"]["steps"]
_TASK = OUTCOMES["pick-task-start-task"]["bindings"]
EXPECTED: dict[str, Outcome] = {
    **OUTCOMES,
    "choose-and-start": {
        "bindings": _TASK,
        "steps": [{**_PICK, "ref": "submit_task/choose-animation-task"}, _START],
    },
    "pick-and-submit": {
        "bindings": _TASK,
        "steps": [_PICK, *OUTCOMES["send-task-for-review"]["steps"]],
    },
    "failed-job": {
        "steps": [
            {
                "ref": "inspect_failed_job/inspect-failed-review",
                "look": "job_monitor",
                "guard": {"job": "job_0001"},
            }
        ],
    },
    "write-comp": {
        "bindings": {"body": "the comp"},
        "steps": [
            {
                "ref": "add_review_note/write-note",
                "target": "notes/input[the comp]",
                "look": "notes",
                "guard": {"version": "ORBIT_sh0040_anim_v002"},
            }
        ],
    },
}
