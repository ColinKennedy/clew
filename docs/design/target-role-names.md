# Target role names

## Problem

Scenario files, the Python API and saved results called the two step targets `blue` and
`orange`. Those are the colors a stylesheet happens to use. A restyle would have left every
name wrong.

Example, before and after in a `.layout.yaml` file:

```yaml
pick-version: {blue: "version_list/row[<version>]", orange: version_preview}
pick-version: {action: "version_list/row[<version>]", explanation: version_preview}
```

## Decision

Name targets by role. Colors stay as styling only (`CUE_COLORS`, the dashboard palette).

| Before | After |
|---|---|
| YAML `blue`, `orange` | `action`, `explanation` |
| `Step.blue`, `Step.orange` | `Step.action_target`, `Step.explanation_target` |
| `blue_tip`, `orange_tip` | `action_tip`, `explanation_tip` |
| Guidance `blue`, `orange`, `blue-orange` | `action`, `explanation`, `action-explanation` |
| Player state cue keys `blue`, `orange` | `action`, `explanation` |

The Python fields carry `_target` because `Step.action` already holds the action text.

There are no aliases for the old names. `clew` rejects an old sidecar key and says what it was
renamed to (`tests/test_c1.py`). Saved tracker state moved to version 2, so state written
before this change is refused. Host apps must rename their sidecar keys and attribute uses.
Saved evaluation results with the old keys cannot be regraded.

Earlier design notes keep the words they were written with.
