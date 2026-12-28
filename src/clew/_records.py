"""Partition the portable JSON document into independently addressable records."""

import json
from hashlib import sha256
from typing import Any

Record = tuple[str, str]
SCHEMA = 1


def supports_schema(version: object) -> bool:
    """Check the portable document schema independently of the database format."""
    return type(version) is int and version == SCHEMA


def _encode(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def split(document: str) -> dict[Record, bytes]:
    """Extract records only at known schema paths. User text can never denote references."""
    data = json.loads(document)

    if not supports_schema(data.get("schema")) or "events" not in data:
        return {("plans", "current"): document.encode()}

    return partition(data)


def _plan_template(  # type: ignore[explicit-any]
    revision: dict[str, Any], proposal: dict[str, Any]
) -> tuple[dict[str, Any], Any]:
    """Find a revision's plan fields, and its paused tracker if the plan was denied."""
    source = proposal.get("plan") or revision.get("running") or {}
    denied = (revision.get("denied") or {}).get("entries", [])

    if not source and denied:
        template, progress = denied[-1][1]

        return template["fields"], progress["tracker"]

    return source.get("fields", {}), None


# API-002: it copies so the caller's checkpoint stays unchanged.
# Nested tracker, template and host payloads each have their own JSON schema.
def partition(checkpoint: dict[str, Any]) -> dict[Record, bytes]:  # type: ignore[explicit-any]  # colint: ignore[API-002]
    """Copy only containers that are modified while separating the rows."""
    data = checkpoint.copy()
    rows: dict[Record, bytes] = {}
    events = data.pop("events")

    for index, event in enumerate(events):
        encoded = _encode(event)
        rows["events", f"{index:012}"] = encoded

        if event.get("attempt_id"):
            rows["execution_attempts", event["attempt_id"] + ":" + event["operation"]] = encoded

    data["event_count"] = len(events)
    archive = data.pop("archive")
    data["archived"] = len(archive)
    current = data.pop("current")
    origins: dict[str, int] = {}

    for index, original in enumerate([*archive, current]):
        revision = original.copy()
        name = f"{index:012}"
        state = (revision.get("state") or {}).get("tracker")

        if state:
            state = state.copy()
            revision["state"] = dict(revision["state"], tracker=state)

        proposal = (revision.get("proposal") or {}).get("fields", {})

        if proposal:
            proposal = proposal.copy()
            revision["proposal"] = dict(revision["proposal"], fields=proposal)

        plan, paused = _plan_template(revision, proposal)

        planned = plan.get("steps", [])
        tracked = (state or paused or {}).get("steps", [])
        steps = planned if proposal else tracked
        complete = 0

        for number, item in enumerate(steps, 1):
            fields = item["fields"] if proposal else item
            progress = fields.get("progress", "pending")
            complete += int(progress != "pending")
            row_id = f"{name}:{number:012}"
            occurrence = fields.get("occurrence_id")
            inherited = origins.get(occurrence) if progress != "pending" else None

            if occurrence and progress != "pending":
                origins[occurrence] = index

            rows["summaries", "step:" + row_id] = _encode(
                {
                    "number": number,
                    "previous_completion": inherited,
                    "id": fields.get("occurrence_id"),
                    "title": fields.get("intent"),
                    "progress": progress,
                }
            )

        phase = "proposal" if proposal else "running" if state else "inactive"
        status = state["status"] if state and not proposal else "proposal" if proposal else None

        if paused:
            phase, status = "denied", paused["status"]

        summary = _encode(
            {
                "id": revision["plan_id"],
                "revision": revision["revision"],
                "request": plan.get("request", ""),
                "step_count": len(steps),
                "completed_count": complete,
                "phase": phase,
                "status": status,
                "has_question": bool(state and state["question"] and not proposal),
                "position": index,
            }
        )
        rows["summaries", "revision:" + name] = summary

        if index == len(archive):
            rows["summaries", "current"] = summary

        for label, template in (("run", revision["running"]), ("proposal", proposal.get("plan"))):
            if template:
                refs = []

                for step in template["fields"]["steps"]:
                    raw = _encode(step)
                    digest = sha256(raw).hexdigest()
                    rows["plan_steps", digest] = raw
                    refs.append(digest)

                rows["plan_revisions", label + name] = _encode(refs)
                fields = dict(template["fields"], steps=None)
                rows["plan_revisions", "template:" + label + name] = _encode(fields)

                if label == "run":
                    revision["running"] = dict(template, fields=None)
                else:
                    proposal["plan"] = dict(template, fields=None)

        if state:
            if index == len(archive) and not proposal and state["status"] in ("waiting", "paused"):
                for fact in state["waiting_for"]:
                    digest = sha256(_encode(fact)).hexdigest()
                    rows["waits", "active:" + digest] = _encode(fact)

            for number, step in enumerate(tracked, 1):
                rows["revision_steps", f"{name}:{number:012}"] = _encode(step)

            state["steps"] = len(tracked)

            for field, table in (
                ("question", "questions"),
                ("waiting_for", "waits"),
                ("attempts", "execution_attempts"),
                ("intents", "plan_revisions"),
            ):
                rows[table, "tracker:" + name] = _encode(state.pop(field))

        host = revision.pop("host").copy()
        views = revision.get("views", {})

        for step, handle in views.get("runs", {}).get("entries", []):
            rows["summaries", f"view:{name}:{step}:"] = _encode(handle)

        if isinstance(host.get("views"), dict):
            for handle, view in host["views"].items():
                rows["view_snapshots", f"{name}:{handle}"] = _encode(view)

            host["views"] = list(host["views"])

        rows["view_snapshots", name] = _encode(host)
        rows["plan_revisions", name] = _encode(revision)

    rows["plans", "current"] = _encode(data)

    return rows


# wanna-split: ignore[WS202] # the whole body is the check
def _step_definition(rows: dict[Record, bytes], ref: str) -> object:
    """Load one step definition, rejecting it if it no longer matches its digest."""
    raw = rows["plan_steps", ref]

    if sha256(raw).hexdigest() != ref:
        raise ValueError("Changed step definition.")

    return json.loads(raw)


def join(rows: dict[Record, bytes]) -> str:
    document = rows["plans", "current"]
    data = json.loads(document)

    if "archived" not in data:
        return document.decode()

    data["events"] = [
        json.loads(rows["events", f"{i:012}"]) for i in range(data.pop("event_count"))
    ]

    for event in data["events"]:
        if event.get("attempt_id"):
            name = event["attempt_id"] + ":" + event["operation"]

            if json.loads(rows["execution_attempts", name]) != event:
                raise ValueError("Attempt and event disagree.")

    revisions = []

    for index in range(data.pop("archived") + 1):
        name = f"{index:012}"
        revision = json.loads(rows["plan_revisions", name])
        proposal = (revision.get("proposal") or {}).get("fields", {})

        for label, template in (("run", revision["running"]), ("proposal", proposal.get("plan"))):
            if template:
                fields = json.loads(rows["plan_revisions", "template:" + label + name])

                refs = json.loads(rows["plan_revisions", label + name])
                fields["steps"] = [_step_definition(rows, ref) for ref in refs]
                template["fields"] = fields

        if revision.get("state"):
            state = revision["state"]["tracker"]
            state["steps"] = [
                json.loads(rows["revision_steps", f"{name}:{n:012}"])
                for n in range(1, state["steps"] + 1)
            ]

            for field, table in (
                ("question", "questions"),
                ("waiting_for", "waits"),
                ("attempts", "execution_attempts"),
                ("intents", "plan_revisions"),
            ):
                state[field] = json.loads(rows[table, "tracker:" + name])

        host = json.loads(rows["view_snapshots", name])

        if isinstance(host.get("views"), list):
            host["views"] = {
                h: json.loads(rows["view_snapshots", f"{name}:{h}"]) for h in host["views"]
            }

        revision["host"] = host
        revisions.append(revision)

    data["current"] = revisions.pop()
    data["archive"] = revisions

    return _encode(data).decode()
