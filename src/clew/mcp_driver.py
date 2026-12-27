# mypy: disable-error-code="explicit-any"
"""Map a trusted local application's MCP tools to the synchronous Driver contract."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Literal

import yaml
from anyio import TASK_STATUS_IGNORED
from anyio.abc import TaskStatus
from anyio.from_thread import BlockingPortal, start_blocking_portal
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.types import Tool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clew import GapFillResult, Planner, PlanTools, PlanTracker, SearchIndex, load_library
from clew.model import Fact, ObservedState, Pin, PinScope, Step, Target
from clew.plugins import DriverError
from clew.session import Session
from clew.telemetry import span, state_change


class _Loader(yaml.SafeLoader):
    """Reject duplicate rules before YAML can silently replace a mapping."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[object, object]:
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise DriverError(f"Duplicate mapping key near line {node.start_mark.line + 1}")
        return dict(result)


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)  # noqa: DC06


class _Observation(_Fields):
    tool: str
    visible: str
    collapsed: str
    pins: str
    selection: dict[str, str]
    facts: dict[str, str] = Field(default_factory=dict)

    def check_facts(self, step: Step) -> None:
        """Check the shapes produced by _snapshot before allowing an app action."""
        for fact in sorted(step.requires | step.results_in, key=str):
            if not fact.args and fact.name in self.facts:
                continue
            if fact.name == "selected" and len(fact.args) == 1:
                kind, _ = fact.args[0]
                if kind in self.selection:
                    continue
                raise DriverError(
                    f"{step.id}: {self.tool} cannot observe selected({kind}=…). "
                    f"Map observe.selection.{kind} to the app's selected ID."
                )
            raise DriverError(
                f"{step.id}: {self.tool} cannot observe {fact.name}. "
                "Map a boolean fact or use a custom driver for parameterized facts."
            )


class _Action(_Fields):
    tool: str
    key: str | None = None
    arguments: dict[str, str | int | float | bool] = Field(default_factory=dict)

    def bind(self, target: Target) -> dict[str, object]:
        """Only the row key is dynamic. A slot cannot select a different tool."""
        _, value = target.element_address
        result: dict[str, object] = dict(self.arguments)
        if self.key is not None:
            if not value or "<" in value or ">" in value or self.key in result:
                raise DriverError(f"Invalid or unbound key for {target.widget}: {self.key}")
            result[self.key] = value
        return result


class _Mapping(_Fields):
    version: Literal[1]
    scenarios: str
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    timeout: float = Field(default=30, gt=0, le=600)
    observe: _Observation
    actions: dict[str, _Action] = Field(min_length=1)

    def action(self, step: Step) -> _Action:
        target = step.action_target
        if (
            not target
            or step.changes
            or step.placements
            or not step.repeatable
            or step.output_slots
            or not step.results_in
        ):
            raise DriverError(
                f"{step.id}: expected a repeatable action with results and no layout changes"
            )
        self.observe.check_facts(step)
        element, key = target.element_address
        name = str(Target(target.widget, element))
        rule = self.actions.get(name)
        if not rule or (rule.key is None) != (key is None) or (key is None and str(target) != name):
            raise DriverError(f"{step.id}: no matching action for {name}")
        return rule


class _Lock(_Fields):
    target: str
    scope: Literal["layout", "all"]


def _field(data: object, path: str) -> object:
    """An omitted field never means an empty selection or an unlocked UI."""
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            raise DriverError(f"Missing observation field {path}")
        data = data[part]
    return data


def _widgets(value: object, path: str) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(w, str) and w for w in value):
        raise DriverError(f"Expected a widget list at {path}")
    return frozenset(value)


def _snapshot(rule: _Observation, data: object) -> ObservedState:
    visible = _widgets(_field(data, rule.visible), rule.visible)
    collapsed = _widgets(_field(data, rule.collapsed), rule.collapsed)
    if not collapsed <= visible:
        raise DriverError("Collapsed widgets must be visible")
    locks = _field(data, rule.pins)
    if not isinstance(locks, list):
        raise DriverError(f"Expected a pin list at {rule.pins}")
    pins: set[Pin] = set()
    try:
        for item in locks:
            lock = _Lock.model_validate(item)
            pins.add(Pin(Target.parse_address(lock.target), PinScope(lock.scope)))
    except ValueError:
        raise DriverError(f"Invalid pin at {rule.pins}") from None
    selection: dict[str, str] = {}
    facts: set[Fact] = set()
    for kind, path in rule.selection.items():
        value = _field(data, path)
        if value is None:
            continue
        if not isinstance(value, str) or not value or value == "*":
            raise DriverError(f"Expected a selection ID or null at {path}")
        selection[kind] = value
        facts.add(Fact("selected", ((kind, value),)))
    for name, path in rule.facts.items():
        flag = _field(data, path)
        if not isinstance(flag, bool):
            raise DriverError(f"Expected a boolean at {path}")
        if flag:
            facts.add(Fact(name))
    return ObservedState(visible, collapsed, frozenset(pins), selection, frozenset(facts))


async def _serve_client(
    client: Client,
    stop: asyncio.Event,
    *,
    task_status: TaskStatus[None] = TASK_STATUS_IGNORED,
) -> None:
    """Enter and exit the SDK's task group in the same task."""
    async with client:
        task_status.started()
        await stop.wait()


async def _discover(client: Client) -> dict[str, Tool]:
    tools: dict[str, Tool] = {}
    seen: set[str] = set()
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor)
        for tool in page.tools:
            if tool.name in tools:
                raise DriverError(f"Duplicate tool {tool.name}")
            tools[tool.name] = tool
        cursor = page.next_cursor
        if cursor is None:
            return tools
        if cursor in seen:
            raise DriverError("Application repeated a discovery cursor")
        seen.add(cursor)


def _validate(
    tools: Mapping[str, Tool],
    name: str,
    arguments: dict[str, object],
    dynamic: str | None = None,
) -> None:
    if name not in tools:
        raise DriverError(f"App does not expose {name}")
    schema = tools[name].input_schema
    if dynamic is not None:
        properties = schema.get("properties", {})
        if dynamic not in properties:
            raise DriverError(f"{name}: invalid arguments, missing field {dynamic}")
        field = properties[dynamic]
        if field.get("type", "string") != "string":
            raise DriverError(f"{name}: {dynamic} must accept a string key")
        # Only real keys can be checked against the app's pattern or enum.
        schema = {**schema, "properties": {**properties, dynamic: {"type": "string"}}}
    errors = Draft202012Validator(schema).iter_errors(arguments)
    error = next(errors, None)
    if error:
        raise DriverError(f"{name}: invalid arguments at {error.json_path} ({error.validator})")


class _Driver:
    def __init__(self, config: _Mapping, portal: BlockingPortal, client: Client) -> None:
        self.config = config
        self.portal = portal
        self.client = client
        with span("clew.mcp_driver.discover"):
            self.tools = portal.call(_discover, client)
            _validate(self.tools, config.observe.tool, {})
            for name, action in config.actions.items():
                target = Target.parse_address(name)
                if (
                    str(target) != name
                    or target.element_address[1]
                    or "/" in (target.element or "")
                ):
                    raise DriverError(f"Use widget or widget/element for {name}")
                if action.tool == config.observe.tool:
                    raise DriverError(f"{name}: observation and action tools must differ")
                args: dict[str, object] = dict(action.arguments)
                if action.key is not None:
                    if not action.key or action.key in args:
                        raise DriverError(f"{name}: duplicate or empty key argument")
                    args[action.key] = "sample"
                _validate(self.tools, action.tool, args, action.key)

    def _call(self, tool: str, arguments: dict[str, object]) -> object:
        """Use the single-round SDK operation so a write is never transparently retried."""
        with span("clew.mcp_driver.call", clew_tool=tool):
            _validate(self.tools, tool, arguments)
            try:
                reply = self.portal.call(
                    partial(
                        self.client.session.call_tool,
                        tool,
                        arguments,
                        read_timeout_seconds=self.config.timeout,
                    )
                )
            except Exception:
                raise DriverError(f"{tool}: app call failed, check the live state") from None
            if reply.is_error:
                raise DriverError(f"{tool}: app refused the call, check the live state")
            return reply.structured_content

    def observe(self) -> ObservedState:
        with span("clew.mcp_driver.observe"):
            rule = self.config.observe
            return _snapshot(rule, self._call(rule.tool, {}))

    def execute(self, step: Step) -> None:
        with span("clew.mcp_driver.execute", clew_step=step.id):
            rule = self.config.action(step)
            target = step.action_target
            assert target is not None
            args = rule.bind(target)
            state = self.observe()
            if target.widget not in state.visible or target.widget in state.collapsed:
                raise DriverError(f"{target.widget} is unavailable")
            if any(pin.blocks_content(target) for pin in state.pins):
                raise DriverError(f"{target.widget} is pinned")
            if state.missing(step.requires):
                raise DriverError(f"{step.id}: requirements changed")
            if step.results_in and not state.missing(step.results_in):
                return
            self._call(rule.tool, args)


class _Manual:
    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        return GapFillResult(False, "Complete the missing requirement in the app.")


@contextmanager
def mapped_session(path: Path) -> Iterator[PlanTools]:
    """Keep one trusted local app process alive for the planning session."""
    with span("clew.mcp_driver.load", clew_path=str(path)):
        try:
            raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)
            config = _Mapping.model_validate(raw)
        except yaml.YAMLError:
            raise DriverError(f"Invalid YAML in {path}") from None
        except ValidationError as error:
            raise DriverError(str(error)) from None
        library = load_library(path.parent / config.scenarios)
        for scenario in library.values():
            for step in scenario.steps:
                if step.action or step.action_target or step.changes:
                    config.action(step)
                else:
                    config.observe.check_facts(step)
        planner = Planner(library, SearchIndex.build(library))
    params = StdioServerParameters(
        command=sys.executable if config.command == "python" else config.command,
        args=config.args,
        cwd=path.resolve().parent,
    )
    with start_blocking_portal() as portal:
        stop = asyncio.Event()
        client = Client(params, read_timeout_seconds=config.timeout)
        with span("clew.mcp_driver.connect"):
            task, _ = portal.start_task(_serve_client, client, stop)
            state_change("mcp_driver.connected", False, True)
        try:
            driver = _Driver(config, portal, client)
            driver.observe()
            session = Session(
                planner, PlanTracker(driver, library=planner.lib, stepwise=True), _Manual()
            )
            tools = PlanTools(session)
            tools.configure_auto_run(0)
            yield tools
        finally:
            with span("clew.mcp_driver.disconnect"):
                portal.call(stop.set)
                task.result()
                state_change("mcp_driver.connected", True, False)
