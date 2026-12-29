"""Scenario-authoring tools: the recorder, drafts, preview and save, as JSON-in / JSON-out calls.

This module has no MCP dependency. ``AuthoringTools`` is the one place the behaviour lives; hosts
reach it three ways, all with the same recording mechanism:

- from Python (``tools.record_action(...)`` or ``recorder.record(...)`` directly);
- as plain tool definitions (``tools.definitions()``: name, description, JSON schema, handler) that
  a host adds to its own MCP server or agent;
- through ClewKit's ready-made server (``clew.mcp_server``), which serves those same definitions.

The host decides *where* scenarios go. ``save_scenario`` hands the finished text to a ``sink`` the
host supplies (``(name, feature_text, layout_text) -> where it went``); ClewKit never needs a file
system. ``folder_sink`` is a convenience for hosts that do want a folder.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from clew.handoff import PlanningBusy
from clew.lint import Catalog
from clew.model import Fact, ObservedState
from clew.recording import Draft, Preview, Recorder
from clew.telemetry import span, state_change
from clew.vocabulary import Vocabulary
from clew.writer import scenario_filename

__all__ = [
    "AuthoringTools", "Handler", "Sink", "ToolDef", "ToolFailure", "folder_sink", "state_from_json",
]

Handler = Callable[..., dict[str, object]]  # type: ignore[explicit-any]
"""A tool function: keyword arguments in, a JSON-ready dict out."""
Sink = Callable[[str, str, str], str]
"""``(name, feature_text, layout_text) -> where it was stored`` (a path, a URL, an id...)."""

_REPEAT_REVIEW = (
    "Review actions that could duplicate work, such as a third-party write, asynchronous "
    "job submission or subprocess that publishes files. For these actions, flag the draft "
    "before saving. Add # repeatable: false under the step anchor in the feature and use "
    "schema 1.1.0 in both files. For strict lint include # repeat-message:, "
    "# repeat-confirm: and # repeat-confirm-tip: to explain what repeating does. "
    "edit_step cannot set this policy. Read-only checks and "
    "waits need no protection."
)


class ToolFailure(ValueError):
    """A tool call that can't be done. Structured issues apply only to this call."""

    def __init__(self, message: str, *, issue: dict[str, object] | None = None) -> None:
        """Store the message and the structured issue, if there is one."""
        super().__init__(message)
        self.response: dict[str, object] | None = None
        self._issue = issue

    @property
    def issues(self) -> list[dict[str, object]]:
        """Preserve a refusal raised by a nested session even through a tool wrapper."""
        if self._issue:
            return [dict(self._issue)]

        if isinstance(self.__cause__, PlanningBusy | ToolFailure):
            return self.__cause__.issues

        return []


@dataclass(frozen=True)
class ToolDef:
    """One authoring tool as offered to an agent: name, description, schema and handler."""
    name: str
    description: str
    schema: dict[str, object]
    """JSON Schema for the arguments."""
    handler: Handler


class AuthoringTools:
    """A running memory of what the user did, plus the drafts built from it."""

    def __init__(
        self,
        recorder: Recorder | None = None,
        *,
        sink: Sink | None = None,
        vocabulary: Vocabulary | None = None,
        observe: Callable[[], ObservedState] | None = None,
        catalog: Catalog | None = None,
    ) -> None:
        """``observe`` is the host's way to look at its UI (here or on the ``Recorder``).

        ``catalog`` makes unknown widget ids or elements a problem in every preview.
        """
        self.recorder = recorder if recorder is not None else Recorder()
        self.sink = sink
        self.vocabulary = vocabulary
        self.catalog = catalog
        self._observe = observe if observe is not None else self.recorder.observe
        self._drafts: dict[str, Draft] = {}
        self._count = 0

    # -- recording --------------------------------------------------------------------------------
    def start_recording(self, state: Mapping[str, object] | None = None) -> dict[str, object]:
        """Say what the UI looks like now, so the next action has a starting point."""
        try:
            self.recorder.start(state_from_json(state) if state is not None else None)
        except ValueError as error:
            raise ToolFailure(str(error)) from error

        return {"ok": True}

    def record_action(
        self,
        target: str,
        value: str | None = None,
        state: Mapping[str, object] | None = None,
        source: str = "chatbot",
    ) -> dict[str, object]:
        """Report one action (``widget/element[key]``) and, if you can, the state after it."""
        try:
            record = self.recorder.record(
                target,
                state_from_json(state) if state is not None else None,
                value=value,
                source=source,
            )
        except ValueError as error:
            raise ToolFailure(str(error)) from error

        return record.to_json()

    def describe_ui(self) -> dict[str, object]:
        """What is open and selected right now, as the host sees it (the host decides how)."""
        if self._observe is None:
            raise ToolFailure("this host did not provide a way to look at the UI")

        return _state_to_json(self._observe())

    def list_records(self, last: int | None = None) -> dict[str, object]:
        """What was recorded (oldest first), noise flagged, for choosing what to keep."""
        return {"records": self.recorder.describe(last)}

    # -- drafts -----------------------------------------------------------------------------------
    def draft_scenario(
        self, name: str = "Recorded scenario", record_ids: list[int] | None = None
    ) -> dict[str, object]:
        """Return a draft_id and preview for the chosen records (default all). Nothing is saved."""
        try:
            draft = self.recorder.draft(record_ids, name=name)
        except ValueError as error:
            raise ToolFailure(str(error)) from error

        self._count += 1
        draft_id = f"draft{self._count}"
        self._drafts[draft_id] = draft

        return {"draft_id": draft_id, **self._show(draft)}

    def edit_step(
        self, draft_id: str, step_id: str, changes: Mapping[str, object]
    ) -> dict[str, object]:
        """Change a step.

        Fields: ``action``, ``look``, ``explanation_target``, ``action_tip``, ``explanation_tip``,
        ``id``.
        """
        allowed = {"action", "look", "explanation_target", "action_tip", "explanation_tip", "id"}

        if unknown := set(changes) - allowed:
            raise ToolFailure(f"can't change {sorted(unknown)}; choose from {sorted(allowed)}")

        return self._update(draft_id, lambda d: d.edit(step_id, **changes), step_id)

    def drop_step(self, draft_id: str, step_id: str) -> dict[str, object]:
        """Remove a step from a draft and return the updated preview."""
        return self._update(draft_id, lambda d: d.drop(step_id), step_id)

    def generalize(self, draft_id: str, slots: Mapping[str, str]) -> dict[str, object]:
        """Turn concrete values into slots: ``{"shot": "sh0040"}`` makes ``<shot>``."""
        return self._update(draft_id, lambda d: d.generalize(slots))

    def rename_draft(self, draft_id: str, name: str) -> dict[str, object]:
        """Rename a draft and return the updated preview."""
        return self._update(draft_id, lambda d: d.rename(name))

    def preview_scenario(self, draft_id: str) -> dict[str, object]:
        """Show the files, problems and dropped records without saving."""
        return {"draft_id": draft_id, **self._show(self._draft(draft_id))}

    def save_scenario(self, draft_id: str, name: str | None = None) -> dict[str, object]:
        """Save through the host's sink. Refuses a draft that has problems."""
        draft = self._draft(draft_id)

        if name is not None:  # colint: ignore[API-006] - "" is not None
            draft = draft.rename(name)

        preview = self._saveable_preview(draft)

        if self.sink is None:
            raise ToolFailure("this host did not provide a place to save scenarios")

        location = self.sink(draft.name, preview.feature, preview.layout)

        return {"saved": True, "location": location, "preview": preview.to_json()}

    def _saveable_preview(self, draft: Draft) -> Preview:
        """Render ``draft`` and raise if it has problems that block saving."""
        preview = draft.preview(self.vocabulary, self.catalog)

        if not preview.ok:
            raise ToolFailure("not saved: " + "; ".join(preview.problems))

        return preview

    # -- plumbing ---------------------------------------------------------------------------------
    def _draft(self, draft_id: str) -> Draft:
        try:
            return self._drafts[draft_id]
        except KeyError:
            raise ToolFailure(f"no draft {draft_id!r}; call draft_scenario first") from None

    def _show(self, draft: Draft) -> dict[str, object]:
        preview = draft.preview(self.vocabulary, self.catalog)

        return {
            "name": draft.name,
            "steps": [
                {"id": s.id, "records": list(s.records), "action": s.action, "look": s.look}
                for s in draft.steps
            ],
            "preview": preview.to_json(),
        }

    def _update(
        self, draft_id: str, change: Callable[[Draft], Draft], step_id: str | None = None
    ) -> dict[str, object]:
        draft = self._draft(draft_id)

        try:
            self._drafts[draft_id] = change(draft)
            state_change(f"draft[{draft_id}]", len(draft.steps), len(self._drafts[draft_id].steps))
        except KeyError as error:
            raise ToolFailure(f"no step {step_id or error}") from None
        except ValueError as error:
            raise ToolFailure(str(error)) from error

        return {"draft_id": draft_id, **self._show(self._drafts[draft_id])}

    # -- definitions for hosts ---------------------------------------------------------------------
    def definitions(self) -> list[ToolDef]:
        """Plain tool definitions: add them to any MCP server or agent."""
        text, number = {"type": "string"}, {"type": "integer"}
        state = {
            "type": "object",
            "description": "visible, collapsed, kept_open: lists of widget ids; selection: "
            'object; facts: strings like "selected(shot=sh0040)".',
        }

        def tool(
            tool_name: str,
            handler: Handler,
            required: list[str],
            props: Mapping[str, object] | None = None,
        ) -> ToolDef:
            doc = (handler.__doc__ or tool_name).strip().splitlines()[0]

            if tool_name == "preview_scenario":
                doc = f"{doc} {_REPEAT_REVIEW}"
            elif tool_name in {"draft_scenario", "save_scenario"}:
                doc += " Review # repeatable: false guidance in preview_scenario before saving."

            def traced_handler(*args: object, **kwargs: object) -> dict[str, object]:
                with span(f"clew.tool.{tool_name}", clew_tool_name=tool_name):
                    return handler(*args, **kwargs)

            traced_handler.__doc__ = handler.__doc__
            schema: dict[str, object] = {
                "type": "object",
                "properties": dict(props or {}),
                "required": required,
            }

            return ToolDef(tool_name, doc, schema, traced_handler)

        draft_id = {"draft_id": text}
        step = {**draft_id, "step_id": text}
        address = {
            "type": "string",
            "description": "widget/element[key], e.g. shot_list/row[sh0040]",
        }

        return [
            tool("start_recording", self.start_recording, [], {"state": state}),
            tool(
                "record_action",
                self.record_action,
                ["target"],
                {
                    "target": address,
                    "value": text,
                    "state": state,
                    "source": {"type": "string", "enum": ["chatbot", "host"]},
                },
            ),
            tool("describe_ui", self.describe_ui, []),
            tool("list_records", self.list_records, [], {"last": number}),
            tool(
                "draft_scenario",
                self.draft_scenario,
                [],
                {"name": text, "record_ids": {"type": "array", "items": number}},
            ),
            tool(
                "edit_step",
                self.edit_step,
                ["draft_id", "step_id", "changes"],
                {**step, "changes": {"type": "object"}},
            ),
            tool("drop_step", self.drop_step, ["draft_id", "step_id"], step),
            tool(
                "generalize",
                self.generalize,
                ["draft_id", "slots"],
                {**draft_id, "slots": {"type": "object", "additionalProperties": text}},
            ),
            tool(
                "rename_draft", self.rename_draft, ["draft_id", "name"], {**draft_id, "name": text}
            ),
            tool("preview_scenario", self.preview_scenario, ["draft_id"], draft_id),
            tool("save_scenario", self.save_scenario, ["draft_id"], {**draft_id, "name": text}),
        ]

    def call(self, name: str, arguments: Mapping[str, object] | None = None) -> dict[str, object]:
        """Run one tool by name (for hosts that dispatch tool calls themselves)."""
        for tool in self.definitions():
            if tool.name == name:
                try:
                    return tool.handler(**dict(arguments or {}))
                except TypeError as error:
                    raise ToolFailure(f"{name}: {error}") from error

        raise ToolFailure(f"no tool {name!r}")


def state_from_json(data: Mapping[str, object]) -> ObservedState:
    """``{"visible": [...], "collapsed": [...], "selection": {...}, "facts": ["name(k=v)"]}``."""
    known = {"visible", "collapsed", "selection", "facts", "kept_open"}

    if unknown := set(data) - known:
        raise ToolFailure(f"unknown state keys {sorted(unknown)}; use {sorted(known)}")

    try:
        return ObservedState(
            visible=frozenset(_strings(data, "visible")),
            collapsed=frozenset(_strings(data, "collapsed")),
            selection=_mapping(data, "selection"),
            facts=frozenset(Fact.parse(text) for text in _strings(data, "facts")),
            kept_open=frozenset(_strings(data, "kept_open")),
        )
    except (ValueError, TypeError) as error:
        raise ToolFailure(f"bad state: {error}") from error


def _state_to_json(state: ObservedState) -> dict[str, object]:
    """The inverse of ``state_from_json``."""
    return {
        "visible": sorted(state.visible),
        "collapsed": sorted(state.collapsed),
        "kept_open": sorted(state.kept_open),
        "selection": dict(state.selection),
        "facts": sorted(str(fact) for fact in state.facts),
        "pins": sorted(f"{pin.target} ({pin.scope.value})" for pin in state.pins),
    }


def _strings(data: Mapping[str, object], key: str) -> list[str]:
    # wanna-split: ignore[WS201]  # this function is already that helper
    value = data.get(key, [])

    if not isinstance(value, list | tuple | set | frozenset):
        raise ToolFailure(f"state.{key} must be a list")

    return [str(item) for item in value]


def _mapping(data: Mapping[str, object], key: str) -> dict[str, str]:
    # wanna-split: ignore[WS201]  # this function is already that helper
    value = data.get(key, {})

    if not isinstance(value, Mapping):
        raise ToolFailure(f"state.{key} must be an object")

    return {str(k): str(v) for k, v in value.items()}


def folder_sink(directory: Path | str, *, vocabulary: Vocabulary | None = None) -> Sink:
    """A sink that writes ``name.feature`` + ``name.layout.yaml`` into a folder (never replaces)."""
    folder = Path(directory)

    def save(name: str, feature: str, layout: str) -> str:
        stem = scenario_filename(name)
        target = folder / f"{stem}.feature"

        with span("clew.write.scenario", clew_path=target.as_posix(), clew_scenario_name=name):
            if target.exists():
                raise ToolFailure(f"{target.name} already exists; choose another name")

            folder.mkdir(parents=True, exist_ok=True)
            target.write_text(feature, encoding="utf-8")
            (folder / f"{stem}.layout.yaml").write_text(layout, encoding="utf-8")
            state_change("scenario.file", None, target.name)

        return str(target)

    return save
