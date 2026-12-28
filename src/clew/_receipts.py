"""Check host-verified evidence without performing another action."""

from collections.abc import Mapping
from dataclasses import replace

from clew.binding import bind_fact, slots_of
from clew.handoff import outside
from clew.model import Fact, Step
from clew.plugins import Driver, ResultProvider, StepReceipt
from clew.telemetry import annotate


def lookup(
    driver: Driver, attempt_id: str, step: Step, bindings: Mapping[str, str],
) -> tuple[frozenset[Fact], dict[str, str]] | None:
    """Accept only an unambiguous receipt for this occurrence and every declared result."""
    if not isinstance(driver, ResultProvider):  # colint: ignore[API-001]  # noqa: E501 - None means there is no receipt; keeps the capability check in one place
        return None
    inputs = {k: v for k, v in bindings.items() if k not in step.output_slots}
    try:
        with outside("clew.driver.lookup_result", clew_step=step.id):
            attempt = replace(step, attempt_id=attempt_id)
            receipt = driver.lookup_result(attempt_id, attempt, dict(inputs))
            if not isinstance(receipt, StepReceipt) or receipt.attempt_id != attempt_id:
                return None
            if any(inputs.get(k) != v for k, v in receipt.inputs.items()):
                return None
            needed = slots_of(step) - step.output_slots
            if not needed.issubset(receipt.inputs):
                return None
            outputs = dict(receipt.outputs)
            if outputs.keys() != step.output_slots or any(
                not isinstance(v, str) or not v.strip() or v == "*" or any(c in v for c in "<>\n\r")
                for v in outputs.values()
            ):
                return None
            required = (bind_fact(f, inputs | outputs) for f in step.results_in)
            if not all(any(f.matches(actual) for actual in receipt.facts) for f in required):
                return None
            return receipt.facts, outputs
    except Exception:
        # Verification failure leaves the guard in place. The nested span records the error.
        annotate(clew_receipt_unavailable=True)
        return None
