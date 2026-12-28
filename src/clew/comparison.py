"""Compare the inputs to matching and replay without executing a scenario."""

from collections.abc import Mapping
from dataclasses import asdict

from clew.index import build_docs
from clew.model import Scenario


def _inputs(library: Mapping[str, Scenario]) -> dict[str, dict[str, object]]:
    inputs: dict[str, dict[str, object]] = {}

    for key, scenario in library.items():
        fields: dict[str, object] = {
            "name": scenario.name,
            "start": sorted(scenario.start),
            "examples": scenario.examples,
            "chunks": [asdict(chunk) for chunk in scenario.chunks],
            "step_order": [step.id for step in scenario.steps],
            "visibility": scenario.visibility.to_tag(),
            "example_visibility": [rule.to_tag() for rule in scenario.example_visibility],
        }

        for step in scenario.steps:
            values = asdict(step)

            for name in ("requires", "results_in"):
                values[name] = sorted(map(str, getattr(step, name)))

            values["slots"] = sorted(step.slots)

            for name, value in values.items():
                if name != "id" and value is not None:
                    fields[f"steps/{step.id}/{name}"] = value

        inputs[key] = fields

    for doc in build_docs(library):
        inputs[doc.scenario][f"search/{doc.id}"] = doc.text

    return inputs


def _field_changes(
    left: Mapping[str, object], right: Mapping[str, object]
) -> dict[str, object]:
    """Return the before and after values of each field that differs."""
    return {
        field: {"before": left.get(field), "after": right.get(field)}
        for field in left.keys() | right.keys()
        if left.get(field) != right.get(field)
    }


def _changed_entries(
    old: Mapping[str, Mapping[str, object]], new: Mapping[str, Mapping[str, object]]
) -> dict[str, object]:
    """Mark each added or removed scenario and list the changed fields of the others."""
    result: dict[str, object] = {}

    for key in old.keys() | new.keys():
        if key not in old or key not in new:
            result[key] = "added" if key in new else "removed"

            continue

        diff = _field_changes(old[key], new[key])

        if diff:
            result[key] = diff

    return result


def changes(
    before: Mapping[str, Scenario], after: Mapping[str, Scenario]
) -> dict[str, object]:
    """Return only the changed fields, keyed by relative scenario path."""
    return _changed_entries(_inputs(before), _inputs(after))
