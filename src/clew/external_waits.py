"""Route externally observed readiness across plans on one host UI surface."""

from dataclasses import dataclass

from .model import Fact, ObservedState
from .ranking import missing_facts, observed_facts
from .session import Session, Turn
from .telemetry import state_change, traced
from .tracking import PlanStatus, TrackerEvent, TrackerState


@dataclass(frozen=True)
class WaitReadiness:
    """A waiting plan's readiness from one published host observation."""

    plan_id: str
    revision: int
    facts: frozenset[Fact]
    ready: bool
    owns_surface: bool  # noqa: DC06 - read by the host's Continue control


class ExternalWaits:
    """Manage waits on one UI surface from the host's serialized UI dispatcher.

    The host registers approved plans and uses a ticket obtained before starting
    a refresh. Only the focused plan may continue through this coordinator. The
    host routes other UI-driving commands through the same execution ownership.
    """

    def __init__(self) -> None:
        """Start with no registered plans and no focused plan."""
        self._plans: dict[str, tuple[int, Session]] = {}
        self._automatic: set[str] = set()
        self._owner: str | None = None
        self._ticket = 0
        self._readiness: dict[str, WaitReadiness] = {}
        self._published_states: dict[str, tuple[TrackerState, int | None]] = {}
        self._requested_states: dict[str, tuple[TrackerState, int | None]] = {}

    def _invalidate(self) -> None:
        self._ticket += 1
        self._readiness.clear()
        self._published_states.clear()
        self._requested_states.clear()

    @traced("clew.external_waits.register")
    def register(self, plan_id: str, revision: int, session: Session) -> None:
        """Register an approved plan or replace its previous revision."""
        previous = self._plans.get(plan_id)

        if previous is not None and revision <= previous[0]:
            raise ValueError("The replacement revision must be newer.")

        if any(other is session for key, (_, other) in self._plans.items() if key != plan_id):
            raise ValueError("Independent plans need independent sessions.")

        self._plans[plan_id] = revision, session
        self._invalidate()
        state_change("external_waits.revision", previous[0] if previous else None, revision)

    @traced("clew.external_waits.focus")
    def focus(self, plan_id: str | None) -> None:  # noqa: DC04 - host selects the active plan
        """Give an approved plan execution ownership, or release ownership."""
        # Kept explicit: "" is not None
        if plan_id is not None and plan_id not in self._plans:  # colint: ignore[API-006]
            raise KeyError(plan_id)

        if plan_id != self._owner:
            state_change("external_waits.owner", self._owner, plan_id)
            self._owner = plan_id
            self._invalidate()

    @traced("clew.external_waits.auto_continue")
    def set_auto_continue(self, plan_id: str, enabled: bool) -> None:  # noqa: DC04 - host preference
        """Set automatic continuation for this plan, including later revisions."""
        if plan_id not in self._plans:
            raise KeyError(plan_id)

        before = plan_id in self._automatic

        if enabled:
            self._automatic.add(plan_id)
        else:
            self._automatic.discard(plan_id)

        state_change("external_waits.auto_continue", before, enabled)

    def refresh_ticket(self) -> int:  # noqa: DC04 - host starts a refresh
        """Capture a ticket before requesting an observation on this surface."""
        self._ticket += 1
        self._requested_states = {
            plan_id: (state, state.current)
            for plan_id, (_, session) in self._plans.items()
            if (state := session.state) is not None
        }

        return self._ticket

    def _continue_owner(self) -> None:
        """Continue the owner's plan if it opted in and is still waiting."""
        if self._owner in self._automatic and self._owner in self._readiness:
            _, session = self._plans[self._owner]

            if session.state is not None and session.state.status is PlanStatus.WAITING:
                self.continue_plan(self._readiness[self._owner])

    @traced("clew.external_waits.refresh")
    def refresh(self, ticket: int, observed: ObservedState) -> tuple[WaitReadiness, ...]:
        """Publish readiness and run any opted-in continuation for the owner."""
        if ticket != self._ticket:
            return ()

        self._ticket += 1
        facts = observed_facts(observed)
        self._readiness.clear()
        self._published_states = self._requested_states

        for plan_id, (revision, session) in self._plans.items():
            state = session.state

            if state is None or session.proposal is not None:
                continue

            awaited = _awaited_facts(state)

            if not awaited:
                continue

            requested = self._requested_states.get(plan_id)

            if requested is None or requested[0] is not state or requested[1] != state.current:
                continue

            missing = missing_facts(awaited, facts)

            if state.current is not None:
                missing |= session.tracker._async_missing(state, state.current, facts)

            self._readiness[plan_id] = WaitReadiness(
                plan_id, revision, awaited, not missing, plan_id == self._owner,
            )

        readiness = tuple(self._readiness.values())

        self._continue_owner()

        return readiness

    @traced("clew.external_waits.continue")
    def continue_plan(self, readiness: WaitReadiness) -> list[TrackerEvent]:
        """Continue the current owner from its latest still-applicable readiness."""
        plan_id = readiness.plan_id

        if (plan_id != self._owner or not readiness.ready
                or self._readiness.get(plan_id) is not readiness):
            return []

        revision, session = self._plans[plan_id]
        state = session.state
        requested = self._published_states.get(plan_id)

        if (revision != readiness.revision or session.proposal is not None or state is None
                or requested is None or requested[0] is not state or requested[1] != state.current
                or state.status not in (PlanStatus.WAITING, PlanStatus.PAUSED)
                or _awaited_facts(state) != readiness.facts):
            return []

        del self._readiness[plan_id]

        return session.turn(Turn.RESUME)


def _awaited_facts(state: TrackerState) -> frozenset[Fact]:
    if state.current is None:
        return state.waiting_for

    return state.waiting_for | state.deferred.get(state.steps[state.current].key, frozenset())
