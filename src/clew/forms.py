"""One pending, host-authorized input shared by ACP and MCP for a live session."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from clew.authoring import ToolFailure
from clew.plan_tools import PlanTools
from clew.telemetry import span, state_change
from clew.tracking import QuestionKind
from clew.workflows import PlanBook


@dataclass(frozen=True)
class _Input:
    field: str
    message: str
    choices: tuple[str, ...]
    source: object
    snapshot: dict[str, object]
    kind: str
    version: str | None

    def schema(self) -> dict[str, object]:
        field: dict[str, object] = {"type": "string", "minLength": 1}

        if self.choices:
            field["enum"] = list(self.choices)

        if self.kind == "resume":
            field = {"type": "boolean"}

        return {"type": "object", "required": ["value"], "properties": {"value": field}}


@dataclass(frozen=True)
class _Pending:
    request: _Input
    token: str
    presenter: str
    expires: float
    operation: str


class PlanForms:
    """Create one per authorized PlanTools and share it across presenters.

    The host checks access and returns allowed values by field on every call.
    None disables a field. An empty sequence permits free text. Running gaps
    and resume decisions require explicit opt-in because answering may advance.
    """

    def __init__(
        self,
        tools: PlanTools,
        choices: Callable[[str], Sequence[str] | None],
        *,
        allow_running: bool = False,
        book: PlanBook | None = None,
    ) -> None:
        """Set up with no form pending. The class docstring describes the arguments."""
        self.book = book
        self.tools = tools
        self.choices = choices
        self.allow_running = allow_running
        self._pending: _Pending | None = None

    def _input(self, field: str) -> _Input:
        session = self.tools.session
        proposal = session.proposal
        source: object

        if proposal and field in proposal.unbound:
            kind, source, message = "slot", proposal, f"Choose {field} for the proposed plan."
        elif self.allow_running and not proposal and session.state and session.state.question:
            question = session.state.question
            source, message = question, question.text

            if field == "resume" and question.kind in {
                QuestionKind.RESUME,
                QuestionKind.RESUME_OFFER,
            }:
                kind = "resume"
            elif session.pending_gap and field == (session.pending_choice or "gap"):
                kind = "gap"
            else:
                raise ToolFailure("Use the current plan's explicit decision controls.")
        else:
            raise ToolFailure("Refresh the plan and choose an unresolved field.")

        allowed = self._authorized_choices(field)

        snapshot = self.tools.show_plan()
        version = self._state_version(snapshot)

        return _Input(field, message, allowed, source, snapshot, kind, version)

    def _authorized_choices(self, field: str) -> tuple[str, ...]:
        """Ask the host which values ``field`` may take."""
        with span("clew.forms.choices"):
            choices = self.choices(field)

            if choices is None or isinstance(choices, str):
                raise ToolFailure("The host did not authorize this field.")

            return tuple(choices)

    # wanna-split: ignore[WS201, WS202]  # one lookup and its refusals
    def _state_version(self, snapshot: Mapping[str, object]) -> str | None:
        """Return the state token of the shown plan, or None without a plan book."""
        if not self.book:
            return None

        plan = snapshot.get("plan")
        plan_id = plan.get("id") if isinstance(plan, dict) else None

        if not isinstance(plan_id, str) or self.book.open(plan_id) is not self.tools:
            raise ToolFailure("Reopen the current plan before answering.")

        version = self.book.versions().get(plan_id)

        if not version:
            raise ToolFailure("No current state token for this plan.")

        return version

    def begin(self, field: str, presenter: str) -> _Pending:
        """Capture the pending decision, releasing the session lock before display."""
        with span("clew.forms.begin"), self.tools.session.lock:
            if self._pending and self._pending.expires > monotonic():
                raise ToolFailure("An input request is already open for this session.")

            request = self._input(field)
            self._pending = _Pending(
                request, uuid4().hex, presenter, monotonic() + 300, uuid4().hex
            )
            state_change("form.pending", False, True)

            return self._pending

    def finish(
        self, field: str, presenter: str, token: str, content: Mapping[str, object] | None
    ) -> dict[str, object]:
        """Consume the handle once, then check the same live decision and choices."""
        with span("clew.forms.finish"), self.tools.session.lock:
            pending = self._pending

            if not pending or (pending.token, pending.presenter, pending.request.field) != (
                token,
                presenter,
                field,
            ):
                raise ToolFailure("Unknown form. Refresh the card.")

            self._pending = None
            state_change("form.pending", True, False)

            if content is None:  # colint: ignore[API-006] - empty is not None
                return {"outcome": "cancelled"}

            current = self._input(field)

            if (
                monotonic() >= pending.expires
                or current.source is not pending.request.source
                or current != pending.request
            ):
                raise ToolFailure("The form expired or changed. Refresh the card.")

            if set(content) != {"value"}:
                raise ToolFailure("Supply just the requested value.")

            def apply(action: str, arguments: dict[str, object]) -> dict[str, object]:
                if self.book:
                    plan = current.snapshot["plan"]

                    if not isinstance(plan, dict):
                        raise TypeError(
                            f"The plan snapshot must be a dict, not {type(plan).__name__}."
                        )

                    return self.book.command(
                        plan["id"],
                        plan["revision"],
                        action,
                        arguments,
                        current.version,
                        pending.operation,
                    )

                return self.tools.call(action, arguments)

            value = content["value"]

            if current.kind == "resume":
                if not isinstance(value, bool):
                    raise ToolFailure("A resume decision must be a boolean.")

                return apply("answer_plan", {"yes": value})

            if (
                not isinstance(value, str)
                or not value.strip()
                or (current.choices and value not in current.choices)
            ):
                raise ToolFailure("Choose an available value.")

            if current.kind == "gap":
                return apply("supply_gap_input", {"text": value})

            return apply("set_slots", {"values": {field: value}})
