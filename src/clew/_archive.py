"""Persist resolved plans and execution evidence without serializing live plugins."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, cast

from clew import _records
from clew._request_issues import TargetCheck
from clew.config import Matching
from clew.handoff import outside
from clew.model import Fact, Pin, PinScope, Placement, Step, Target, WidgetChange, WidgetChangeKind
from clew.persistence import Conversation, HostState, PlanStore, StaleConversation
from clew.phrases import PhraseMatch
from clew.planning import PinBlock, Plan, PlannedStep, Rejection, StepKind, StepRole
from clew.session import (
    PreviousStepAction,
    Proposal,
    RevisionFeedback,
    Session,
    preview_keys,
)
from clew.telemetry import traced
from clew.tracking import GapRequest, StepProgress, TrackerState, TrackingConfig

# Only these data constructors can be read. Never import a type named in a file.
_TYPES = (
    Proposal,
    Plan,
    PlannedStep,
    Step,
    Fact,
    Target,
    Pin,
    Placement,
    WidgetChange,
    Rejection,
    RevisionFeedback,
    GapRequest,
    PhraseMatch,
    TargetCheck,
    PinBlock,
)
_ENUMS = (StepKind, StepRole, StepProgress, PinScope, WidgetChangeKind)


class _Constructor(Protocol):
    def __call__(self, **fields: object) -> object: ...


class Journal:
    """One current checkpoint, displaced revisions and a compact ledger per conversation."""

    def __init__(self, store: PlanStore, key: Conversation, host: HostState | None) -> None:
        self.store = store
        self.key = key
        self.host = host
        self.token: str | None = None
        self.links: dict[str, object] = {}
        self.origin: object = None
        self.current: dict[str, object] = {}
        self.archive: list[dict[str, object]] = []
        self.events: list[dict[str, object]] = []
        self.uncertain = False
        self.blocked = False
        self.created = _now()
        self._plan: Plan | None = None
        self._encoded: object = None

    def _check_saved_format(self, data: Mapping[str, object]) -> None:
        """Reject a record from another conversation or an unreadable format."""
        formats = data.get("formats", {})

        if (
            not _records.supports_schema(data.get("schema"))
            or not _compatible(data.get("format", "1.0.0"))
            or not isinstance(formats, dict)
            or not _compatible(formats.get("plan", "1.0.0"))
            or data.get("required_features")
            or data.get("owner") != self.key.owner
            or data.get("chat") != self.key.chat
            or data.get("slot", "") != self.key.slot
        ):
            raise ValueError("Unsupported schema or wrong conversation.")

    @traced("clew.history.open")
    def reopen(self, session: Session) -> None:
        with outside("clew.history.load"):
            record = self.store.load(self.key)

        if record is None:
            return

        data = record.read()
        self._check_saved_format(data)

        self.token = record.token
        self.created = str(data["created"])
        self.origin = data.get("origin")
        self.links = cast(dict[str, object], data.get("links", {}))
        self.archive = cast(list[dict[str, object]], data["archive"])
        self.events = cast(list[dict[str, object]], data["events"])
        self.current = current = cast(dict[str, object], data["current"])
        _restore_session(session, current)

        if current["host"] and self.host is None:
            raise ValueError("Reopen this conversation with its host state adapter.")

        if self.host:
            with outside("clew.history.reopen_host"):
                self.host.reopen(cast(dict[str, object], current["host"]))

            _restore_views(session, cast(dict[str, object], current["views"]))

    def check(self) -> None:
        if self.blocked:
            raise StaleConversation("Reopen the conversation before continuing.")

    @traced("clew.history.save")
    def save(
        self,
        session: Session,
        operation: str,
        *,
        pending: TrackerState | None = None,
        gap: GapRequest | None = None,
        attempt: dict[str, object] | None = None,
    ) -> None:
        """Do not let this worker act on uncommitted state after a backend failure."""
        self.check()
        self.blocked = True
        state = pending or session.state
        proposal = session.proposal
        plan_id, revision = _checkpoint_plan(session, proposal, state)
        host: dict[str, object] = {}

        if self.host:
            with outside("clew.history.capture_host"):
                host = self.host.capture()

        # The approved template is immutable across advances. Avoid walking it for
        # every receipt while still taking a fresh copy of mutable tracker state.
        if self._plan is not session._plan:
            self._plan = session._plan
            self._encoded = _pack(self._plan)

        tracker = state.to_dict() if state else None
        current: dict[str, object] = {
            "plan_id": plan_id,
            "revision": revision,
            "running": self._encoded if state else None,
            "state": {"tracker": tracker} if tracker else None,
            "proposal": _pack(proposal),
            "resuming": session._resume is not None,
            "typed": dict(session._typed),
            "carry": _pack(session._carry),
            "denied": _pack(session._denied),
            "next_denial": session._next_denial,
            "reapproved": session.reapproved_plan,
            "gap": _pack(gap or session._pending_gap),
            "detail": session._fill_detail,
            "feedback": _pack(session.revision_feedback),
            "settings": dict(session._settings),
            "tracking": session.tracker.config.to_dict(),
            "stepwise": session.tracker.stepwise,
            "matching": session.default_matching,
            "navigation": session.previous_step_action,
            "defaults": session._use_example_defaults,
            "explain": session.explanation_mode,
            "host": host,
            "views": _views(session),
        }

        if self.current.get("plan_id") and (
            self.current["plan_id"] != plan_id or self.current["revision"] != revision
        ):
            self.archive.append(self.current)

        now = _now()
        self.events.append(
            {
                "at": now,
                "operation": operation,
                **({"client_operation": session.operation_id} if session.operation_id else {}),
                "plan_id": plan_id,
                "revision": revision,
                "status": state.status.value if state else None,
                **(attempt or {}),
            }
        )
        checkpoint = {
            "schema": _records.SCHEMA,
            "origin": self.origin,
            "links": self.links,
            "owner": self.key.owner,
            "chat": self.key.chat,
            "slot": self.key.slot,
            "format": "1.0.0",
            "formats": {"plan": "1.0.0", "host": host.get("version"),
                        "tracker": tracker["version"] if tracker else None},
            "created": self.created,
            "updated": now,
            "current": current,
            "archive": self.archive,
            "events": self.events,
        }

        with outside("clew.history.commit"):
            save_checkpoint = getattr(self.store, "save_checkpoint", None)

            if save_checkpoint:
                self.token = save_checkpoint(self.key, checkpoint, self.token)
            else:
                document = json.dumps(
                    checkpoint, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                )
                self.token = self.store.save(self.key, document, self.token)

        self.current = current
        self.uncertain = pending is not None
        self.blocked = False


def _restore_session(session: Session, current: Mapping[str, object]) -> None:
    """Unpack a saved checkpoint into the session, then check what it unpacked to."""
    session.state = cast(TrackerState | None, _unpack(current["state"]))
    session._plan = cast(Plan | None, _unpack(current["running"]))
    session.proposal = cast(Proposal | None, _unpack(current["proposal"]))
    session._resume = session.state if current["resuming"] else None
    session._carry = cast(dict[int, tuple[StepProgress, int]], _unpack(current["carry"]))
    session._typed = cast(dict[str, str], current["typed"])
    session._pending_gap = cast(GapRequest | None, _unpack(current["gap"]))
    session._fill_detail = str(current["detail"])
    session.revision_feedback = cast(RevisionFeedback | None, _unpack(current["feedback"]))
    session._denied = cast(dict[int, tuple[Plan, TrackerState]], _unpack(current["denied"]))
    session._next_denial = int(str(current["next_denial"]))
    reapproved = current["reapproved"]

    if isinstance(reapproved, int) and session.state:
        session._reapproved = (reapproved, session.state)

    session._settings = cast(dict[str, int | bool], current["settings"])
    session.tracker.stepwise = bool(current["stepwise"])
    session.tracker.config = TrackingConfig.from_mapping(
        cast(dict[str, object], current["tracking"])
    )
    session._use_example_defaults = bool(current["defaults"])
    session._explanation_mode = bool(current["explain"])
    session._default_matching = cast(Matching, current["matching"])
    session._previous_step_action = cast(PreviousStepAction, current["navigation"])

    _check_restored_types(session)


def _check_restored_types(session: Session) -> None:
    """Reject saved data that unpacked into the wrong kind of object."""
    if session.state and not isinstance(session.state, TrackerState):
        raise ValueError("Invalid tracker state.")

    if session.proposal and not isinstance(session.proposal, Proposal):
        raise ValueError("Invalid proposal.")

    if session._plan and not isinstance(session._plan, Plan):
        raise ValueError("Invalid running plan.")


def _checkpoint_plan(
    session: Session, proposal: Proposal | None, state: TrackerState | None
) -> tuple[str | None, int | None]:
    """Name the plan and revision a checkpoint belongs to.

    A proposal wins over the running plan, which wins over the latest denied plan.
    """
    plan = proposal.plan if proposal else session._plan if state else None

    if plan is None and (denial := session.latest_denied_plan) is not None:
        denied_plan, denied_state = session._denied_plan(denial)

        return denied_plan.plan_id, denied_state.revision

    revision = proposal.revision if proposal else state.revision if state else None

    return plan.plan_id if plan else None, revision


def _pack(value: object) -> object:
    """Distinguish user mappings, immutable collections and data classes in JSON."""
    if isinstance(value, StrEnum):
        return {"enum": type(value).__name__, "value": value.value}

    if isinstance(value, TrackerState):
        return {"tracker": value.to_dict()}

    if is_dataclass(value) and not isinstance(value, type) and type(value) in _TYPES:
        return {
            "type": type(value).__name__,
            "fields": {
                field.name: _pack(getattr(value, field.name))
                for field in fields(value)
                if field.init and field.name != "trace"
            },
        }

    if isinstance(value, Mapping):
        return {"entries": [[_pack(k), _pack(v)] for k, v in value.items()]}

    if isinstance(value, frozenset | set):
        return {"set": [_pack(v) for v in sorted(value, key=str)]}

    if isinstance(value, tuple):
        return [_pack(v) for v in value]

    if value is None or isinstance(value, str | int | float):
        return value

    raise TypeError(f"Unsupported plan data {type(value).__name__}")


def _unpack(value: object) -> object:
    if isinstance(value, list):
        return tuple(_unpack(v) for v in value)

    if not isinstance(value, dict):
        return value

    if "tracker" in value:
        return TrackerState.from_dict(value["tracker"])

    if "entries" in value:
        return {_unpack(k): _unpack(v) for k, v in value["entries"]}

    if "set" in value:
        return frozenset(_unpack(v) for v in value["set"])

    for enum in _ENUMS:
        if value.get("enum") == enum.__name__:
            return enum(value["value"])

    for constructor in _TYPES:
        if value.get("type") == constructor.__name__:
            args = {k: _unpack(v) for k, v in value["fields"].items()}

            return cast(_Constructor, constructor)(**args)

    raise ValueError("Unsupported record in saved conversation.")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _views(session: Session) -> dict[str, object]:
    views = session.views

    return {
        "runs": _pack(views._runs.handles if views._runs else {}),
        "previews": {
            str(i): views._previews.handles[key]
            for i, key in enumerate(preview_keys(views._steps()))
            if views._previews and key in views._previews.handles
        },
    }


def _restore_views(session: Session, saved: dict[str, object]) -> None:
    views = session.views

    if views._runs:
        views._runs.handles = cast(dict[int, str], _unpack(saved["runs"]))

    if views._previews:
        steps = views._steps()
        keys = preview_keys(steps)

        for number, handle in cast(dict[str, str], saved["previews"]).items():
            key = keys[int(number)]
            views._preview_refs[key] = steps[int(number)]
            views._previews.handles[key] = handle


def _compatible(version: object) -> bool:
    if not isinstance(version, str):
        return False

    parts = version.split(".")

    return len(parts) == 3 and parts[0] == "1" and all(p.isdecimal() for p in parts)
