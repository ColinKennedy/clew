# mypy: disable-error-code="explicit-any,untyped-decorator,no-any-unimported,no-any-return,misc,unused-ignore"
"""ClewKit's ready-made MCP server for scenario authoring (needs the optional ``mcp`` package).

Two ways to use the same tools:

- **Add them to your own MCP server:** ``register(your_server, tools)``.
- **Run ClewKit's:** ``build_server(tools)`` returns a server; ``python -m clew.mcp_server --save-to
  DIR`` runs one over stdio that saves scenarios into ``DIR``.

Install with ``pip install clewkit[mcp]``. The local server can also configure refinement studies
on request. Authoring and evaluation use ``clew.authoring`` and ``clew.refinement``.
Failures come back as tool errors with a message the caller can act on.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from threading import Lock
from types import MappingProxyType
from typing import Annotated
from uuid import uuid4

from mcp.server import MethodHandler, MethodMiddleware, ServerRequestContext  # type: ignore[import-not-found,unused-ignore]
from mcp.server.mcpserver import (  # type: ignore[import-not-found,unused-ignore]
    Context,
    MCPServer,
)
from mcp.server.mcpserver.exceptions import (  # type: ignore[import-not-found,unused-ignore]
    ToolError,
)
from mcp.shared.subscriptions import (  # type: ignore[import-not-found,unused-ignore]
    SUBSCRIPTION_ID_META_KEY,
    ResourceUpdated,
    event_to_notification,
)
from mcp_types import (  # type: ignore[import-not-found,unused-ignore]
    CallToolResult,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
    SubscriptionsListenRequestParams,
    SubscriptionsListenResult,
    TextContent,
    ToolAnnotations,
)
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt, ValidationError  # type: ignore[import-not-found,unused-ignore]

from clew import _plan_response as wire
from clew._mcp_discovery import Discovery
from clew.authoring import AuthoringTools, ToolFailure, folder_sink
from clew.config import DEFAULT_CATEGORIES, EXPERIMENTAL_CATEGORIES, Matching
from clew.forms import PlanForms
from clew.handoff import PlanningBusy
from clew.plan_tools import PlanTools, planning_guide
from clew.refinement import Refinement
from clew.session import PreviousStepAction
from clew.telemetry import configure_from_env, extract_context, span, state_change
from clew.workflows import PlanBook, SessionHooks

__all__ = ["build_server", "main", "register", "register_book", "register_planning"]

_Result = dict[str, object]
_READ = ToolAnnotations(read_only_hint=True)
_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)


class _IssueError(ToolError):
    """A deliberate ClewKit refusal with a JSON body for the MCP error channel."""

_Category = Annotated[str, Field(json_schema_extra={
    "enum": [*DEFAULT_CATEGORIES, *EXPERIMENTAL_CATEGORIES]
})]
_Categories = Annotated[list[_Category], Field(min_length=1, json_schema_extra={"uniqueItems": True})]
_Weights = dict[str, Annotated[StrictFloat, Field(ge=0, allow_inf_nan=False)]]


def _carrier(ctx: Context | None) -> dict[str, str]:
    """The W3C trace headers a client put in the request's ``_meta``, if any."""
    try:
        meta = ctx.request_context.meta if ctx is not None else None
    except ValueError:  # called outside a request
        return {}
    if meta is None:
        return {}
    items = (
        dict(meta) if isinstance(meta, Mapping) else dict(getattr(meta, "model_extra", None) or {})
    )
    return {
        k: v for k, v in items.items() if k in ("traceparent", "tracestate") and isinstance(v, str)
    }


def _run(name: str, ctx: Context | None, call: Callable[[], _Result]) -> _Result:
    """Run one tool call in a span that joins the caller's trace (OpenTelemetry MCP conventions)."""
    with (
        extract_context(_carrier(ctx)),
        span(
            f"tools/call {name}",
            mcp_method_name="tools/call",
            gen_ai_tool_name=name,
            gen_ai_operation_name="execute_tool",
        ),
    ):
        try:
            return call()
        except (ToolFailure, PlanningBusy) as error:
            if error.response is not None:
                raise _IssueError(json.dumps(error.response, ensure_ascii=False)) from error
            if error.issues:
                raise _IssueError(json.dumps({"issues": error.issues}, ensure_ascii=False)) from error
            raise ToolError(str(error)) from error


def register(mcp: MCPServer[None], tools: AuthoringTools) -> None:
    """Add the authoring tools to ``mcp`` (yours or ClewKit's)."""

    descriptions = {tool.name: tool.description for tool in tools.definitions()}

    @mcp.tool(annotations=_WRITE,
        description=(
            "Say what the UI looks like now (visible, collapsed, selection, facts), so the "
            "next action has a starting point. Skip it if the host already feeds the "
            "recorder."
        )
    )
    def start_recording(
        state: Annotated[Mapping[str, object] | None, Field(description="Starting UI state with visible and collapsed widget IDs, selection and facts.")] = None,
        *,
        ctx: Context,
    ) -> _Result:
        """Say what the UI looks like now (visible, collapsed, selection, facts), so the next
        action has a starting point.

        Args:
            state: Starting UI state with visible and collapsed widget IDs, selection and facts.
            ctx: Request context supplied by the MCP server.
        """
        return _run("start_recording", ctx, lambda: tools.start_recording(state))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Report one user action on `target` (widget/element[key], e.g. "
            "shot_list/row[sh0040]) and, if you can, the state after it. The recorder filters"
            " duplicate reports of the same action. Never perform the action again just to "
            "record it."
        )
    )
    def record_action(
        target: Annotated[str, Field(description="Widget or element the user acted on, such as shot_list/row[sh0040].")],
        value: Annotated[str | None, Field(description="Value entered or chosen during the action, if any.")] = None,
        state: Annotated[Mapping[str, object] | None, Field(description="Observed UI state after the action, including visible widgets, selection and facts.")] = None,
        source: Annotated[str, Field(description="Origin of the action report, such as chatbot or a host recorder.")] = "chatbot",
        *,
        ctx: Context,
    ) -> _Result:
        """Report one user action on `target` (widget/element[key], e.g. shot_list/row[sh0040])
        and, if you can, the state after it.

        Args:
            target: Widget or element the user acted on, such as shot_list/row[sh0040].
            value: Value entered or chosen during the action, if any.
            state: Observed UI state after the action, including visible widgets, selection and
                facts.
            source: Origin of the action report, such as chatbot or a host recorder.
            ctx: Request context supplied by the MCP server.
        """
        return _run("record_action", ctx, lambda: tools.record_action(target, value, state, source))

    @mcp.tool(annotations=_READ,
        description=(
            "What is open and selected right now, as the host sees it. Use it to fill in a "
            "draft's start screen or requires, or to check widget ids, when you did not "
            "record the actions."
        )
    )
    def describe_ui(*, ctx: Context) -> _Result:
        """What is open and selected right now, as the host sees it.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return _run("describe_ui", ctx, tools.describe_ui)

    @mcp.tool(annotations=_READ,
        description=(
            "What was recorded (oldest first) with noise flagged, to choose what to keep."
        )
    )
    def list_records(
        last: Annotated[int | None, Field(description="Number of most recent records to return. Omit for the full recording.")] = None,
        *,
        ctx: Context,
    ) -> _Result:
        """What was recorded (oldest first) with noise flagged, to choose what to keep.

        Args:
            last: Number of most recent records to return. Omit for the full recording.
            ctx: Request context supplied by the MCP server.
        """
        return _run("list_records", ctx, lambda: tools.list_records(last))

    @mcp.tool(annotations=_WRITE, description=descriptions["draft_scenario"])
    def draft_scenario(
        name: Annotated[str, Field(description="Scenario title for the new draft.")] = 'Recorded scenario',
        record_ids: Annotated[list[int] | None, Field(description="Record IDs from list_records to include. Omit to use all records.")] = None,
        *,
        ctx: Context,
    ) -> _Result:
        """Make a draft from the chosen records (default all).

        Args:
            name: Scenario title for the new draft.
            record_ids: Record IDs from list_records to include. Omit to use all records.
            ctx: Request context supplied by the MCP server.
        """
        return _run("draft_scenario", ctx, lambda: tools.draft_scenario(name, record_ids))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Change a step's wording or targets: action, look, explanation_target, "
            "action_tip, explanation_tip, id."
        )
    )
    def edit_step(
        draft_id: Annotated[str, Field(description="Draft ID returned by draft_scenario.")],
        step_id: Annotated[str, Field(description="Step ID in the current draft preview.")],
        changes: Annotated[Mapping[str, object], Field(description="Step fields to replace, such as action, look, action_tip, explanation_tip, explanation_target or id.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Change a step's wording or targets: action, look, explanation_target, action_tip,
        explanation_tip, id.

        Args:
            draft_id: Draft ID returned by draft_scenario.
            step_id: Step ID in the current draft preview.
            changes: Step fields to replace, such as action, look, action_tip, explanation_tip,
                explanation_target or id.
            ctx: Request context supplied by the MCP server.
        """
        return _run("edit_step", ctx, lambda: tools.edit_step(draft_id, step_id, changes))

    @mcp.tool(annotations=_WRITE, description="Remove a step from a draft.")
    def drop_step(
        draft_id: Annotated[str, Field(description="Draft ID returned by draft_scenario.")],
        step_id: Annotated[str, Field(description="Step ID in the current draft preview.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Remove a step from a draft.

        Args:
            draft_id: Draft ID returned by draft_scenario.
            step_id: Step ID in the current draft preview.
            ctx: Request context supplied by the MCP server.
        """
        return _run("drop_step", ctx, lambda: tools.drop_step(draft_id, step_id))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Turn concrete values into slots, e.g. {\"shot\": \"sh0040\"} makes <shot>."
        )
    )
    def generalize(
        draft_id: Annotated[str, Field(description="Draft ID returned by draft_scenario.")],
        slots: Annotated[Mapping[str, str], Field(description="Map each slot name to the concrete value it replaces, for example shot to sh0040.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Turn concrete values into slots, e.g. {"shot": "sh0040"} makes <shot>.

        Args:
            draft_id: Draft ID returned by draft_scenario.
            slots: Map each slot name to the concrete value it replaces, for example shot to
                sh0040.
            ctx: Request context supplied by the MCP server.
        """
        return _run("generalize", ctx, lambda: tools.generalize(draft_id, slots))

    @mcp.tool(annotations=_WRITE, description="Rename the scenario.")
    def rename_draft(
        draft_id: Annotated[str, Field(description="Draft ID returned by draft_scenario.")],
        name: Annotated[str, Field(description="New scenario title for the draft.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Rename the scenario.

        Args:
            draft_id: Draft ID returned by draft_scenario.
            name: New scenario title for the draft.
            ctx: Request context supplied by the MCP server.
        """
        return _run("rename_draft", ctx, lambda: tools.rename_draft(draft_id, name))

    @mcp.tool(annotations=_READ, description=descriptions["preview_scenario"])
    def preview_scenario(
        draft_id: Annotated[str, Field(description="Draft ID returned by draft_scenario.")],
        *,
        ctx: Context,
    ) -> _Result:
        """The exact files that would be saved, plus problems and what was dropped.

        Args:
            draft_id: Draft ID returned by draft_scenario.
            ctx: Request context supplied by the MCP server.
        """
        return _run("preview_scenario", ctx, lambda: tools.preview_scenario(draft_id))

    @mcp.tool(annotations=_WRITE, description=descriptions["save_scenario"])
    def save_scenario(
        draft_id: Annotated[str, Field(description="Draft ID returned by draft_scenario.")],
        name: Annotated[str | None, Field(description="Title to save under. Omit to keep the draft title.")] = None,
        *,
        ctx: Context,
    ) -> _Result:
        """Save through the host's chosen destination.

        Args:
            draft_id: Draft ID returned by draft_scenario.
            name: Title to save under. Omit to keep the draft title.
            ctx: Request context supplied by the MCP server.
        """
        return _run("save_scenario", ctx, lambda: tools.save_scenario(draft_id, name))


class _LayoutChoice(BaseModel):
    widget: Annotated[str, Field(description="Widget ID from review_layout.")]
    step: Annotated[int | None, Field(description="One-based step where the change starts. Defaults to the step in the review.")] = None


_PLAN_URIS = MappingProxyType({
    "plan_status": "clew://plan/status",
    "show_plan": "clew://plan/current",
})


class _PlanSubscriptions(MethodMiddleware):
    """Attach to the SDK's listen stream. It owns acknowledgment and cancellation."""

    def __init__(self, tools: PlanTools) -> None:
        self.tools = tools

    async def on_subscriptions_listen(  # noqa: DC04 - invoked by MCP MethodMiddleware
        self, ctx: ServerRequestContext, params: SubscriptionsListenRequestParams,
        call_next: MethodHandler[SubscriptionsListenRequestParams, SubscriptionsListenResult],
    ) -> SubscriptionsListenResult:
        requested = params.notifications.resource_subscriptions or ()
        reads = frozenset(name for name, uri in _PLAN_URIS.items() if uri in requested)
        if not reads or ctx.request_id is None:
            return await call_next(ctx, params)
        loop = asyncio.get_running_loop()
        wake = asyncio.Event()
        pending: set[str] = set()
        request_id = ctx.request_id

        def mark(name: str) -> None:
            pending.add(name)
            wake.set()

        def changed(name: str) -> None:
            # A host observation can arrive on another thread during disconnect.
            try:
                loop.call_soon_threadsafe(mark, name)
            except RuntimeError:
                logging.getLogger(__name__).debug("Plan subscription loop closed")

        async def publish() -> None:
            while True:
                await wake.wait()
                wake.clear()
                while pending:
                    uri = _PLAN_URIS[pending.pop()]
                    with span("clew.mcp.plan_updated", resource_uri=uri):
                        notification = event_to_notification(
                            ResourceUpdated(uri=uri), {SUBSCRIPTION_ID_META_KEY: request_id},
                        )
                        await ctx.session.send_notification(notification, related_request_id=request_id)

        with self.tools._listen(reads, changed):
            async with asyncio.TaskGroup() as group:
                sender = group.create_task(publish())
                try:
                    return await call_next(ctx, params)
                finally:
                    sender.cancel()


def _plan_resources(mcp: MCPServer[None], tools: PlanTools) -> None:
    mcp.middleware.append(_PlanSubscriptions(tools))

    async def read(name: str, call: Callable[[], _Result]) -> str:
        with span("clew.mcp.plan_read", resource_uri=_PLAN_URIS[name]):
            result = await asyncio.to_thread(call)
            return json.dumps(result, ensure_ascii=False, separators=(",", ":"))

    @mcp.resource(_PLAN_URIS["plan_status"], mime_type="application/json")
    async def plan_progress() -> str:  # noqa: DC02 - MCP resource
        """Read current progress, issues and the pending question without the full step list."""
        return await read("plan_status", tools.plan_status)

    @mcp.resource(_PLAN_URIS["show_plan"], mime_type="application/json")
    async def current_plan() -> str:  # noqa: DC02 - MCP resource
        """Read the full plan with its steps, inputs, views and active issues."""
        return await read("show_plan", tools.show_plan)


_VERSIONS = "clew://plans/versions"


class _BookSubscriptions(MethodMiddleware):
    def __init__(self, book: PlanBook) -> None:
        self.book = book

    async def on_subscriptions_listen(  # noqa: DC04
        self, ctx: ServerRequestContext, params: SubscriptionsListenRequestParams,
        call_next: MethodHandler[SubscriptionsListenRequestParams, SubscriptionsListenResult],
    ) -> SubscriptionsListenResult:
        if _VERSIONS not in (params.notifications.resource_subscriptions or ()) or ctx.request_id is None:
            return await call_next(ctx, params)
        request = ctx.request_id
        known = await asyncio.to_thread(self.book.versions)

        async def publish() -> None:
            async for _ in self.book.updates(known):
                with span("clew.mcp.plan_updated", resource_uri=_VERSIONS):
                    notification = event_to_notification(
                        ResourceUpdated(uri=_VERSIONS), {SUBSCRIPTION_ID_META_KEY: request},
                    )
                    await ctx.session.send_notification(notification, related_request_id=request)

        async with asyncio.TaskGroup() as group:
            task = group.create_task(publish())
            try:
                return await call_next(ctx, params)
            finally:
                task.cancel()


def register_book(
    mcp: MCPServer[None], book: PlanBook, *, session_hooks: SessionHooks | None = None
) -> None:
    """Register only on a server scoped to the host's authorized conversation."""

    mcp.middleware.append(Discovery())
    mcp.middleware.append(_BookSubscriptions(book))

    if session_hooks is not None:
        @mcp.tool(annotations=_WRITE, description="Finish linking plans to a child chat already confirmed by the host.")
        async def complete_session_fork(  # noqa: DC02
            child_session_id: Annotated[str, Field(min_length=1, description="Existing child chat ID confirmed by the host for this conversation. Reuse it to retry.")],
            *, ctx: Context,
        ) -> _Result:
            """Publish independent plan cards in a previously created child chat.

            Args:
                child_session_id: Confirmed child chat ID. Reuse this ID for a retry.
                ctx: Request context supplied by the MCP server.
            """
            def finish() -> _Result:
                try:
                    copies = session_hooks.on_fork(book, child_session_id)
                except (PermissionError, KeyError, ValueError):
                    return dict(wire.refusal([{
                        "code": "fork_unavailable", "next": "ask_user",
                        "guidance": "Check chat access, parentage and retained message checkpoints.",
                    }]))
                except Exception:
                    return dict(wire.refusal([{
                        "code": "fork_pending", "next": "retry",
                        "guidance": "Keep child cards inactive. Retry linking the same child chat.",
                    }]))
                return {
                    "outcome": "applied", "plan": None, "events": [],
                    "result": {"plans": copies}, "issues": [],
                }

            return await asyncio.to_thread(_run, "complete_session_fork", ctx, finish)

    @mcp.resource(_VERSIONS, mime_type="application/json")
    async def plan_versions() -> str:  # noqa: DC02
        """Read change tokens in the authorized conversation. Subscribe to invalidate cached cards."""
        with span("clew.mcp.plan_read", resource_uri=_VERSIONS):
            return json.dumps(await asyncio.to_thread(book.versions))

    @mcp.tool(annotations=_READ,
        description=(
            "List plan summaries for this conversation without changing the selection."
        )
    )
    async def list_plans(  # noqa: DC02 - registered MCP tool
        offset: Annotated[int, Field(description="How many plans to skip.")] = 0,
        limit: Annotated[int, Field(description="Page size from 1 to 100.")] = 25,
        slots: Annotated[list[str] | None, Field(description="Up to 100 visible plan IDs. Omit for a page of all plans.")] = None,
        positions: Annotated[list[int | None] | None, Field(description="One zero-based history position per slot, or null for current. Omit for current plans.")] = None,
        *, ctx: Context,
    ) -> _Result:
        """List plan summaries for this conversation without changing the selection.

        Args:
            offset: How many plans to skip.
            limit: Page size from 1 to 100.
            slots: Up to 100 visible plan IDs. Omit for a page of all plans.
            positions: One zero-based history position per slot, or null for current. Omit for
                current plans.
            ctx: Request context supplied by the MCP server.
        """
        return await asyncio.to_thread(_run, "list_plans", ctx, lambda: {
            "plans": book.summaries(
                offset, limit, tuple(slots or ()), None if positions is None else tuple(positions)
            )
        })

    @mcp.tool(annotations=_WRITE, description="Keep the workflow state for a message without invoking any actions.")
    async def link_plan(  # noqa: DC02
        plan_id: Annotated[str, Field(description="ID of the workflow attached to this message.")],
        message_id: Annotated[str, Field(description="Host message identifier. Reuse on retry.")],
        *, ctx: Context,
    ) -> _Result:
        """Keep the workflow state for a message without invoking any actions.

        Args:
            plan_id: ID of the workflow attached to this message.
            message_id: Host message identifier. Reuse on retry.
            ctx: Request context supplied by the MCP server.
        """
        return await asyncio.to_thread(_run, "link_plan", ctx, lambda: book.link(plan_id, message_id))

    @mcp.tool(annotations=_WRITE, description="Fork plans with independent future progress. No action is executed.")
    async def fork_plans(  # noqa: DC02
        plan_ids: Annotated[list[str], Field(description="Current plans to branch in this authorized chat.")],
        operation_id: Annotated[str, Field(description="Stable ID for this fork. Repeat it to recover a lost response.")],
        messages: Annotated[dict[str, str] | None, Field(description="Plan ID to linked message ID. Omit to fork current states.")] = None,
        *, ctx: Context,
    ) -> _Result:
        """Fork plans with independent future progress.

        Args:
            plan_ids: Current plans to branch in this authorized chat.
            operation_id: Stable ID for this fork. Repeat it to recover a lost response.
            messages: Plan ID to linked message ID. Omit to fork current states.
            ctx: Request context supplied by the MCP server.
        """
        return await asyncio.to_thread(_run, "fork_plans", ctx, lambda: {
            "plans": book.fork(operation_id, tuple(plan_ids), messages=messages)
        })

    @mcp.tool(annotations=_READ, description="Read a page of plan history without restoring a workspace.")
    async def plan_history(  # noqa: DC02
        plan_id: Annotated[str, Field(description="ID of the saved plan.")],
        section: Annotated[str, Field(description="Choose revisions, steps, details, attempts or events.")],
        position: Annotated[int, Field(description="History position returned by revisions.")] = 0,
        offset: Annotated[int, Field(description="Number of records to skip.")] = 0,
        limit: Annotated[int, Field(description="Page size from 1 to 100.")] = 25,
        *, ctx: Context,
    ) -> _Result:
        """Read a page of plan history without restoring a workspace.

        Args:
            plan_id: ID of the saved plan.
            section: Choose revisions, steps, details, attempts or events.
            position: History position returned by revisions.
            offset: Number of records to skip.
            limit: Page size from 1 to 100.
            ctx: Request context supplied by the MCP server.
        """
        return await asyncio.to_thread(_run, "plan_history", ctx, lambda: {
            "records": book.history(plan_id, section, position, offset, limit)
        })

    @mcp.tool(annotations=_WRITE, description="Propose an independent plan, leaving existing plans alone.")
    async def create_plan(  # noqa: DC02 - registered MCP tool
        request: Annotated[str, Field(description="The user's new workflow request.")],
        operation_id: Annotated[str | None, Field(description="Unique request ID. Reuse it only to recover a lost reply.")] = None,
        *, ctx: Context,
    ) -> _Result:
        """Propose an independent plan, leaving existing plans alone.

        Args:
            request: The user's new workflow request.
            operation_id: Unique request ID. Reuse it only to recover a lost reply.
            ctx: Request context supplied by the MCP server.
        """
        return await asyncio.to_thread(_run, "create_plan", ctx, lambda: book.propose(request, operation_id))

    @mcp.tool(annotations=_WRITE, description="Read or act on one specific plan and revision.")
    async def plan_command(  # noqa: DC02 - registered MCP tool
        plan_id: Annotated[str, Field(description="ID from list_plans.")],
        revision: Annotated[int, Field(description="Revision shown to the caller.")],
        action: Annotated[str, Field(description="Planning tool name, such as show_plan, approve_plan or answer_plan.")],
        arguments: Annotated[dict[str, object] | None, Field(description="Named arguments for that tool, including question_id for decisions.")] = None,
        state_version: Annotated[str | None, Field(description="State token read with this card. Stale writes are refused.")] = None,
        operation_id: Annotated[str | None, Field(description="Stable operation ID for reconnecting after a lost response.")] = None,
        *, ctx: Context,
    ) -> _Result:
        """Read or act on one specific plan and revision.

        Args:
            plan_id: ID from list_plans.
            revision: Revision shown to the caller.
            action: Planning tool name, such as show_plan, approve_plan or answer_plan.
            arguments: Named arguments for that tool, including question_id for decisions.
            state_version: State token read with this card. Stale writes are refused.
            operation_id: Stable operation ID for reconnecting after a lost response.
            ctx: Request context supplied by the MCP server.
        """
        return await asyncio.to_thread(_run, "plan_command", ctx, lambda: book.command(
            plan_id, revision, action, arguments, state_version, operation_id
        ))


def register_planning(
    mcp: MCPServer[None], tools: PlanTools, on_change: Callable[[], None] | None = None,
    *, forms: PlanForms | None = None,
) -> None:
    """Add the plan-review tools to ``mcp``: propose, reject and re-plan, approve, continue.

    Step numbers start at 1. Plans may be continued at any step from any screen.

    Each tool runs in a worker thread, so a plugin that calls back into the server's own event
    loop (an AI itemizer, say) cannot deadlock it. A tool called while the session waits for a
    plugin or driver is refused (see ``clew.handoff``). ``on_change`` is called, in that thread,
    after each tool finishes, except when a revision was declined and left the plan unchanged."""

    if forms is not None:
        if forms.tools is not tools:
            raise ValueError("Forms must belong to this planning session.")
        _register_forms(mcp, forms, on_change)
    mcp.middleware.append(Discovery(tools.response_version))
    versioned = tools.response_version == 2
    if versioned:
        _plan_resources(mcp, tools)
    if isinstance(mcp, _ClewServer):
        mcp.versioned_plans = versioned

    async def run(name: str, ctx: Context, call: Callable[[], _Result]) -> _Result:
        def work() -> _Result:
            def locked() -> _Result:
                with tools.session.lock:
                    result = call()
                    if (on_change is not None and result.get("revision_applied") is not False
                            and result.get("outcome") not in ("read", "rejected", "unchanged")):
                        on_change()
                    return result

            # Lock inside the tool's span, so a refused nested call is reported and traced.
            def guarded() -> _Result:
                try:
                    return locked()
                except (ToolFailure, PlanningBusy) as error:
                    if versioned and name in wire.COMMANDS:
                        error.response = dict(wire.refusal(error.issues))
                    raise

            return _run(name, ctx, guarded)

        if name in {"propose_plan", "revise_plan"} and ctx.protocol_version:
            await ctx.report_progress(0, message="Matching the request against scenarios")
        return await asyncio.to_thread(work)

    @mcp.tool(annotations=_WRITE,
        description=(
            "On user request, set this session's inclusive auto-run step limit (default 1, 0 "
            "disables)."
        )
    )
    async def configure_auto_run(
        auto_run_max_steps: Annotated[int, Field(strict=True, ge=0, description="Maximum number of steps a plan can have to start automatically. Zero disables automatic starts.")],
        *,
        ctx: Context,
    ) -> _Result:
        """On user request, set this session's inclusive auto-run step limit (default 1, 0
        disables).

        Args:
            auto_run_max_steps: Maximum number of steps a plan can have to start automatically.
                Zero disables automatic starts.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "configure_auto_run", ctx, lambda: tools.configure_auto_run(auto_run_max_steps),
        )

    @mcp.tool(annotations=_WRITE,
        description=(
            "On user request, set whether this session auto-continues external waits. Default"
            " false."
        )
    )
    async def configure_auto_continue(
        auto_continue_after_wait: Annotated[StrictBool, Field(description="Whether to continue automatically when an external wait finishes.")],
        *,
        ctx: Context,
    ) -> _Result:
        """On user request, set whether this session auto-continues external waits.

        Args:
            auto_continue_after_wait: Whether to continue automatically when an external wait
                finishes.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "configure_auto_continue", ctx,
            lambda: tools.configure_auto_continue(auto_continue_after_wait),
        )

    @mcp.tool(annotations=_WRITE,
        description=(
            "On user request, set whether approvals run until blocked. The session default is"
            " off."
        )
    )
    async def configure_run_on_approve(
        run_on_approve: Annotated[StrictBool, Field(description="Whether approval runs the plan until blocked by default.")],
        *,
        ctx: Context,
    ) -> _Result:
        """On user request, set whether approvals run until blocked.

        Args:
            run_on_approve: Whether approval runs the plan until blocked by default.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "configure_run_on_approve", ctx, lambda: tools.configure_run_on_approve(run_on_approve),
        )

    @mcp.tool(annotations=_WRITE,
        description=(
            "Set the session default for future proposals and revisions on user request. "
            "classic keeps the original planner. batched keeps confident matches local and "
            "checks unresolved choices together. ai asks once even for a confident match. The"
            " latter two require a batch judge. Use matching on propose_plan or revise_plan "
            "for a single call."
        )
    )
    async def configure_matching(
        default_matching: Annotated[Matching, Field(description="Matching mode for future proposals and revisions in this session.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Set the session default for future proposals and revisions on user request. classic
        keeps the original planner. batched keeps confident matches local and checks
        unresolved choices together. ai asks once even for a confident match.

        Args:
            default_matching: Matching mode for future proposals and revisions in this session.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "configure_matching", ctx, lambda: tools.configure_matching(default_matching)
        )

    @mcp.tool(annotations=_WRITE,
        description=(
            "Set Previous in this session to restore a saved view (default) or view the step "
            "adaptively."
        )
    )
    async def configure_navigation(
        previous_step_action: Annotated[PreviousStepAction, Field(description="Use restore for the saved view or view to adapt the step to the current screen.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Set Previous in this session to restore a saved view (default) or view the step
        adaptively.

        Args:
            previous_step_action: Use restore for the saved view or view to adapt the step to the
                current screen.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "configure_navigation", ctx, lambda: tools.configure_navigation(previous_step_action),
        )

    @mcp.tool(annotations=_WRITE,
        description=(
            "Only on user request, set the full list of categories for this idle session. "
            "Defaults are keyword, meaning, ui, followed. Other categories are experimental. "
            "Weights override selected categories or ui_preference. Omitted weights keep "
            "their current values. The ui_preference category is enabled by a request's "
            "preference list. For ui_disruption, ui_costs can override show, hide, collapse "
            "or expand."
        )
    )
    async def configure_ranking(
        categories: Annotated[_Categories, Field(description="Complete list of ranking categories to enable for this session.")],
        weights: Annotated[_Weights | None, Field(description="Nonnegative weights by active category or ui_preference. Omit entries to keep their weights.")] = None,
        ui_costs: Annotated[_Weights | None, Field(description="Costs by widget operation (show, hide, collapse or expand) when ui_disruption is enabled.")] = None,
        *,
        ctx: Context,
    ) -> _Result:
        """Only on user request, set the full list of categories for this idle session.

        Args:
            categories: Complete list of ranking categories to enable for this session.
            weights: Nonnegative weights by active category or ui_preference. Omit entries to keep
                their weights.
            ui_costs: Costs by widget operation (show, hide, collapse or expand) when ui_disruption
                is enabled.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "configure_ranking", ctx, lambda: tools.configure_ranking(categories, weights, ui_costs)
        )

    @mcp.tool(annotations=_WRITE, description=(
        "Propose the user's whole UI request before taking action. Short matches can start "
        "automatically. Confirm interpretations marked requires_review before approval. "
        "Use bindings for known inputs and ui_preferences for preferred surfaces. "
        + wire.GUIDE if versioned else (
            "Call this first when the user asks to open, find, review or change something in "
            "the app, before using other tools or building your own UI. Strong short matches "
            "can start automatically. If auto_started is true, report the outcome or ask for "
            "input using the returned status, events and question. Otherwise show the "
            "proposal. `bindings` are known slot values like {\"shot\": \"sh0040\"}; `unbound` "
            "lists slots still missing. The host can resolve `deferred_slots` when the plan "
            "reaches the step that needs them. Pass the user's preferred surfaces in "
            "`ui_preferences`, favorite first, using the host's surface names. Keep the task "
            "itself in `request`. Omit matching for the session default. For this call only, "
            "use ai when the user requests AI assistance, batched for uncertain choices only,"
            " or classic for the original planner. If requires_review is true, confirm the "
            "suggested interpretation with the user before approval. If `uncovered_intents` "
            "is not empty, no scenario covers that part: read `guidance`. It is not a dead "
            "end; do it another way, rephrase, or ask the user a follow-up question."
        )
    ))
    async def propose_plan(
        request: Annotated[str, Field(description="The user's entire request, including targets and restrictions.")],
        bindings: Annotated[Mapping[str, object] | None, Field(description="Known input values keyed by slot name, for example shot to sh0040.")] = None,
        *,
        ui_preferences: Annotated[list[str] | None, Field(description="Preferred UI surfaces for this plan, most preferred first.")] = None,
        matching: Annotated[Matching | None, Field(description="Matching mode for this call only. Omit to use the session default.")] = None,
        ctx: Context,
    ) -> _Result:
        """Call this first when the user asks to open, find, review or change something in the
        app, before using other tools or building your own UI.

        Args:
            request: The user's entire request, including targets and restrictions.
            bindings: Known input values keyed by slot name, for example shot to sh0040.
            ui_preferences: Preferred UI surfaces for this plan, most preferred first.
            matching: Matching mode for this call only. Omit to use the session default.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "propose_plan", ctx,
            lambda: tools.propose_plan(request, bindings, ui_preferences=ui_preferences, matching=matching)
        )

    @mcp.tool(annotations=_WRITE, description=(
        "Submit rejected step numbers (1-based) and the correction together. On rejection "
        "keep the original numbers and send the complete ordered revised_intents including "
        "accepted work. Use denied_plan to revise an archive, or [] and ui_preferences for "
        "a route change. An applied revision can still have unresolved issues."
        if versioned else (
            "Submit the 1-based rejected steps and the user's correction in one call. Read "
            "revision_status. \"revised\" returns a proposal for review. \"needs_guidance\" "
            "explains what the host can do next. If revision_applied is false, the original "
            "step numbers still apply. The host can send revised_intents as the full ordered "
            "list of intents, including the accepted intents. Pass denied_plan to start a "
            "fresh proposal from a denied plan without changing it. To change the UI route, "
            "pass a replacement ui_preferences list, favorite first. For a route-only "
            "correction send rejected_steps=[] and omit note. Omit ui_preferences to keep the"
            " current list, or pass [] to clear it. Omit matching for the session default or "
            "override this revision only with classic, batched or ai. Use ai for a one-time "
            "request for AI assistance."
        )
    ))
    async def revise_plan(
        rejected_steps: Annotated[list[StrictInt], Field(description="One-based step numbers to replace. Use [] for a change to surface preferences alone.")],
        note: Annotated[str, Field(description="The user's correction to apply while revising the plan.")] = '',
        revised_intents: Annotated[list[str] | None, Field(description="Complete ordered list of intended actions, including those the user accepted.")] = None,
        *,
        ui_preferences: Annotated[list[str] | None, Field(description="Replacement surfaces in preference order. Omit to keep the list or send [] to clear it.")] = None,
        matching: Annotated[Matching | None, Field(description="Matching mode for this call only. Omit to use the session default.")] = None,
        denied_plan: Annotated[int | None, Field(description="ID from deny_plan to revise an archived plan instead of the current one.")] = None,
        ctx: Context,
    ) -> _Result:
        """Submit the 1-based rejected steps and the user's correction in one call.

        Args:
            rejected_steps: One-based step numbers to replace. Use [] for a change to surface
                preferences alone.
            note: The user's correction to apply while revising the plan.
            revised_intents: Complete ordered list of intended actions, including those the user
                accepted.
            ui_preferences: Replacement surfaces in preference order. Omit to keep the list or send
                [] to clear it.
            matching: Matching mode for this call only. Omit to use the session default.
            denied_plan: ID from deny_plan to revise an archived plan instead of the current one.
            ctx: Request context supplied by the MCP server.
        """
        return await run(
            "revise_plan", ctx,
            lambda: tools.revise_plan(
                rejected_steps, note, revised_intents, ui_preferences=ui_preferences, matching=matching,
                denied_plan=denied_plan,
            ),
        )

    @mcp.tool(annotations=_WRITE,
        description=(
            "Give data slots real values, e.g. {\"shot\": \"sh0040\"}, before or during a plan."
        )
    )
    async def set_slots(
        values: Annotated[Mapping[str, object], Field(description="Map slot names to their real values for the plan.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Give data slots real values, e.g. {"shot": "sh0040"}, before or during a plan.

        Args:
            values: Map slot names to their real values for the plan.
            ctx: Request context supplied by the MCP server.
        """
        return await run("set_slots", ctx, lambda: tools.set_slots(values))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Accept the reviewed plan. On user request, run_through overrides this approval "
            "only."
        )
    )
    async def approve_plan(
        *,
        run_through: Annotated[StrictBool | None, Field(description="Run until blocked for this approval only. Omit to use the session setting.")] = None,
        ctx: Context,
    ) -> _Result:
        """Accept the reviewed plan.

        Args:
            run_through: Run until blocked for this approval only. Omit to use the session setting.
            ctx: Request context supplied by the MCP server.
        """
        return await run("approve_plan", ctx, lambda: tools.approve_plan(run_through))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Only on explicit user request, advance once. Never loop or do a user action for "
            "them."
        )
    )
    async def advance_plan(*, ctx: Context) -> _Result:
        """Only on explicit user request, advance once.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return await run("advance_plan", ctx, tools.advance_plan)

    @mcp.tool(annotations=_WRITE, description="Discard the proposal currently under review.")
    async def discard_plan(*, ctx: Context) -> _Result:
        """Discard the proposal currently under review.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return await run("discard_plan", ctx, tools.discard_plan)

    @mcp.tool(annotations=_WRITE,
        description=(
            "On user request, stop the approved plan and return its ID for re-approval."
        )
    )
    async def deny_plan(*, ctx: Context) -> _Result:
        """On user request, stop the approved plan and return its ID for re-approval.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return await run("deny_plan", ctx, tools.deny_plan)

    @mcp.tool(annotations=_WRITE,
        description=(
            "On explicit user approval, restore the denied plan without repeating completed "
            "actions."
        )
    )
    async def reapprove_plan(
        denied_plan: Annotated[int, Field(description="ID returned by deny_plan for the plan the user approved again.")],
        *,
        ctx: Context,
    ) -> _Result:
        """On explicit user approval, restore the denied plan without repeating completed
        actions.

        Args:
            denied_plan: ID returned by deny_plan for the plan the user approved again.
            ctx: Request context supplied by the MCP server.
        """
        return await run("reapprove_plan", ctx, lambda: tools.reapprove_plan(denied_plan))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Answer for the user. For repeats, send the question_id and their explicit "
            "decision."
        )
    )
    async def answer_plan(
        yes: Annotated[StrictBool, Field(description="The user's decision on the open question. A repeat requires explicit consent.")],
        question_id: Annotated[str | None, Field(description="ID of the current question. Required to answer a repeat or retry prompt.")] = None,
        *,
        ctx: Context,
    ) -> _Result:
        """Answer for the user.

        Args:
            yes: The user's decision on the open question. A repeat requires explicit consent.
            question_id: ID of the current question. Required to answer a repeat or retry prompt.
            ctx: Request context supplied by the MCP server.
        """
        return await run("answer_plan", ctx, lambda: tools.answer_plan(yes, question_id))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Check whether an outstanding action succeeded without executing it again."
        )
    )
    async def recheck_plan(*, ctx: Context) -> _Result:
        """Check whether an outstanding action succeeded without executing it again.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return await run("recheck_plan", ctx, tools.recheck_plan)

    @mcp.tool(annotations=_WRITE, description="Send the user's reply to an open gap. Use set_slots for named values.")
    async def supply_gap_input(
        text: Annotated[str, Field(description="The user's reply to the outstanding request for missing information.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Send the user's reply to an open gap.

        Args:
            text: The user's reply to the outstanding request for missing information.
            ctx: Request context supplied by the MCP server.
        """
        return await run("supply_gap_input", ctx, lambda: tools.supply_gap_input(text))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Continue the plan at step `step` from wherever the user is now. "
            "Only what that step needs is fixed; the user's screen is never forced "
            "back."
        )
    )
    async def continue_at_step(
        step: Annotated[StrictInt, Field(description="One-based step number where execution should resume.")],
        *,
        ctx: Context,
    ) -> _Result:
        """Continue the plan at step `step` from wherever the user is now.

        Args:
            step: One-based step number where execution should resume.
            ctx: Request context supplied by the MCP server.
        """
        return await run("continue_at_step", ctx, lambda: tools.continue_at_step(step))

    if tools.session.views.supported:

        @mcp.tool(annotations=_WRITE,
            description=(
                "Restore a saved view from show_plan (0 for start). Leave progress unchanged."
            )
        )
        async def restore_plan_view(
            step: Annotated[StrictInt, Field(description="Saved step number from show_plan. Use 0 for the starting view.")],
            *,
            ctx: Context,
        ) -> _Result:
            """Restore a saved view from show_plan (0 for start).

            Args:
                step: Saved step number from show_plan. Use 0 for the starting view.
                ctx: Request context supplied by the MCP server.
            """
            return await run("restore_plan_view", ctx, lambda: tools.restore_plan_view(step))

    if tools.session.views.previews_supported:

        @mcp.tool(annotations=_WRITE,
            description=(
                "Show a numbered step from the live screen without executing the step."
            )
        )
        async def view_plan_step(
            step: Annotated[StrictInt, Field(description="One-based step number to preview without executing it.")],
            *,
            ctx: Context,
        ) -> _Result:
            """Show a numbered step from the live screen without executing the step.

            Args:
                step: One-based step number to preview without executing it.
                ctx: Request context supplied by the MCP server.
            """
            return await run("view_plan_step", ctx, lambda: tools.view_plan_step(step))

        if tools.session.views.supported:

            @mcp.tool(annotations=_WRITE,
                description=(
                    "Restore the first preview of a numbered step. Leave progress unchanged."
                )
            )
            async def restore_step_view(
                step: Annotated[StrictInt, Field(description="One-based step number whose original preview should be restored.")],
                *,
                ctx: Context,
            ) -> _Result:
                """Restore the first preview of a numbered step.

                Args:
                    step: One-based step number whose original preview should be restored.
                    ctx: Request context supplied by the MCP server.
                """
                return await run("restore_step_view", ctx, lambda: tools.restore_step_view(step))

    if tools.session.layouts.supported:

        @mcp.tool(annotations=_WRITE,
            description=(
                "List the panels the user opened, closed or moved during this plan, and the "
                "step where each change starts. Saves nothing."
            )
        )
        async def review_layout(*, ctx: Context) -> _Result:
            """List the panels the user opened, closed or moved during this plan, and the step
            where each change starts.

            Args:
                ctx: Request context supplied by the MCP server.
            """
            return await run("review_layout", ctx, tools.review_layout)

        @mcp.tool(annotations=_WRITE,
            description=(
                "On user request, save panels from review_layout for every later run. Omit "
                "`changes` to save all of them, or pass [] to close the review without "
                "saving."
            )
        )
        async def prefer_layout(
            changes: Annotated[list[_LayoutChoice] | None, Field(description="Panel choices from review_layout. Omit to save all or send [] to save none.")] = None,
            *,
            ctx: Context,
        ) -> _Result:
            """On user request, save panels from review_layout for every later run.

            Args:
                changes: Panel choices from review_layout. Omit to save all or send [] to save
                    none.
                ctx: Request context supplied by the MCP server.
            """
            chosen = None if changes is None else [c.model_dump() for c in changes]
            return await run("prefer_layout", ctx, lambda: tools.prefer_layout(chosen))

        @mcp.tool(annotations=_WRITE,
            description=(
                "On user request, remove the saved layout from a step. The screen stays as it"
                " is."
            )
        )
        async def use_original_layout(
            step: Annotated[int, Field(description="One-based step number whose saved layout should be removed.")],
            *,
            ctx: Context,
        ) -> _Result:
            """On user request, remove the saved layout from a step.

            Args:
                step: One-based step number whose saved layout should be removed.
                ctx: Request context supplied by the MCP server.
            """
            return await run("use_original_layout", ctx, lambda: tools.use_original_layout(step))

    if tools.session.explanation_mode is not None:

        @mcp.tool(annotations=_WRITE, description="Show or hide visual guidance as the plan proceeds.")
        async def set_explanation_mode(
            enabled: Annotated[bool, Field(description="Whether to display visual guidance during the plan.")],
            *,
            ctx: Context,
        ) -> _Result:
            """Show or hide visual guidance as the plan proceeds.

            Args:
                enabled: Whether to display visual guidance during the plan.
                ctx: Request context supplied by the MCP server.
            """
            return await run("set_explanation_mode", ctx, lambda: tools.set_explanation_mode(enabled))

    @mcp.tool(annotations=_READ,
        description=(
            "Check progress, issues and the current question. Use show_plan for the full "
            "plan."
        )
    )
    async def plan_status(*, ctx: Context) -> _Result:
        """Check progress, issues and the current question.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return await run("plan_status", ctx, tools.plan_status)

    @mcp.tool(annotations=_READ,
        description=(
            "The current plan (a proposal under review or the running plan), changing "
            "nothing."
        )
    )
    async def show_plan(*, ctx: Context) -> _Result:
        """The current plan (a proposal under review or the running plan), changing nothing.

        Args:
            ctx: Request context supplied by the MCP server.
        """
        return await run("show_plan", ctx, tools.show_plan)


class _RefinementRun(BaseModel):
    id: Annotated[str, Field(description="Saved run ID to include in the comparison.")]
    tag: Annotated[str | None, Field(description="Optional display label for this run in the comparison.")] = None


def _register_forms(
    mcp: MCPServer[None], forms: PlanForms, on_change: Callable[[], None] | None,
) -> None:
    @mcp.tool(annotations=_WRITE, description="Ask for one host-authorized plan input. Never use this for approvals or credentials.")
    async def ask_plan_input(  # noqa: DC02 - MCP tool
        field: Annotated[str, Field(min_length=1, description="Unbound slot name or an enabled running input.")],
        *, ctx: Context,
    ) -> CallToolResult | InputRequiredResult:
        """Request one answer on the current card.

        Args:
            field: Name of the pending input.
            ctx: Current MCP request.
        """
        def complete(data: _Result) -> CallToolResult:
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(data))], structured_content=data)

        def handle() -> CallToolResult | InputRequiredResult:
            if ctx.request_state is not None or ctx.input_responses is not None:
                answer = (ctx.input_responses or {}).get("plan")
                if not isinstance(answer, ElicitResult) or not ctx.request_state:
                    raise ToolFailure("Refresh the plan before answering.")
                result = forms.finish(
                    field, "mcp", ctx.request_state,
                    answer.content if answer.action == "accept" else None,
                )
                if on_change and result.get("outcome") != "cancelled":
                    on_change()
                return complete(result)
            caps = ctx.client_capabilities
            support = caps.elicitation if caps else None
            if (ctx.protocol_version is None or ctx.protocol_version < "2026-07-28"
                    or support is None or (support.form is None and support.url is not None)):
                return complete(forms.tools.show_plan())
            pending = forms.begin(field, "mcp")
            return InputRequiredResult(
                input_requests={"plan": ElicitRequest(params=ElicitRequestFormParams(
                    message=pending.request.message, requested_schema=pending.request.schema(),
                ))},
                request_state=pending.token,
            )

        with extract_context(_carrier(ctx)), span(
            "tools/call ask_plan_input", mcp_method_name="tools/call",
            gen_ai_tool_name="ask_plan_input", gen_ai_operation_name="execute_tool",
        ):
            try:
                return await asyncio.to_thread(handle)
            except ToolFailure as error:
                raise ToolError(str(error)) from error


def _register_refinement(
    mcp: MCPServer[None], refinement: Refinement | None, *, allow_inline: bool,
) -> None:
    studies = {"default": refinement} if refinement is not None else {}
    active_id = "default" if refinement is not None else None
    lock = Lock()

    def study(refinement_id: str | None) -> Refinement:
        with lock:
            lookup = active_id if refinement_id is None else refinement_id
            if lookup is None:
                raise ValueError("call configure_refinement before starting a refinement")
            if lookup not in studies:
                raise ValueError(f"unknown refinement_id {lookup!r}")
            return studies[lookup]

    async def run(name: str, ctx: Context, call: Callable[[], _Result]) -> _Result:
        if name in {"start_refinement", "refine_scenarios"} and ctx.protocol_version:
            await ctx.report_progress(0, message="Evaluating scenarios")
        try:
            return await asyncio.to_thread(_run, name, ctx, call)
        except (OSError, ValueError, KeyError, ImportError, AttributeError) as error:
            raise ToolError(str(error)) from error

    if allow_inline:
        @mcp.tool(annotations=_WRITE,
            description=(
                "Configure refinement with an inline object. Relative paths use directory or "
                "CWD. Set scenarios to a directory or list of directories, output to the run "
                "directory, and evaluator to an argv list such as [\"python\", \"evaluate.py\"]. "
                "Set agent to an argv list to let run_refinement request edits. Optional "
                "evaluation settings and result_file use the same format as the CLI "
                "configuration. Returns a refinement_id and the tutor before running any "
                "evaluator or authoring command."
            )
        )
        async def configure_refinement(  # noqa: DC02 - MCP tool
            config: Annotated[dict[str, object], Field(description="Refinement settings including scenarios, output directory and evaluator command arguments.")],
            ctx: Context,
            *,
            directory: Annotated[str | None, Field(description="Base directory for relative paths in the configuration. Defaults to the working directory.")] = None,
        ) -> _Result:
            """Configure refinement with an inline object.

            Args:
                config: Refinement settings including scenarios, output directory and evaluator
                    command arguments.
                ctx: Request context supplied by the MCP server.
                directory: Base directory for relative paths in the configuration. Defaults to the
                    working directory.
            """
            def configure() -> _Result:
                nonlocal active_id
                base = Path(directory) if directory is not None else Path.cwd()
                configured = Refinement.from_settings(config, directory=base)
                tutor = configured.tutor()
                refinement_id = uuid4().hex
                with lock:
                    studies[refinement_id] = configured
                    state_change("refinement.active_id", active_id, refinement_id)
                    active_id = refinement_id
                return {"refinement_id": refinement_id, "clewkit-tutor": tutor}

            return await run("configure_refinement", ctx, configure)

    @mcp.tool(annotations=_READ,
        description=(
            "Read ClewKit's scenario authoring tutor and the configured host context."
        )
    )
    async def clewkit_tutor(  # noqa: DC02 - MCP tool
        ctx: Context,
        *,
        refinement_id: Annotated[str | None, Field(description="Study ID from configure_refinement. Omit to use the active study.")] = None,
    ) -> _Result:
        """Read ClewKit's scenario authoring tutor and the configured host context.

        Args:
            ctx: Request context supplied by the MCP server.
            refinement_id: Study ID from configure_refinement. Omit to use the active study.
        """
        return await run("clewkit_tutor", ctx, lambda: study(refinement_id).tutor())

    @mcp.tool(annotations=_WRITE,
        description=(
            "Get the authoring tutor and run the fixed baseline before submitting edits."
        )
    )
    async def start_refinement(  # noqa: DC02 - MCP tool
        ctx: Context,
        *,
        tag: Annotated[str | None, Field(description="Optional label for the resulting run.")] = None,
        refinement_id: Annotated[str | None, Field(description="Study ID from configure_refinement. Omit to use the active study.")] = None,
    ) -> _Result:
        """Get the authoring tutor and run the fixed baseline before submitting edits.

        Args:
            ctx: Request context supplied by the MCP server.
            tag: Optional label for the resulting run.
            refinement_id: Study ID from configure_refinement. Omit to use the active study.
        """
        return await run("start_refinement", ctx, lambda: study(refinement_id).start(tag=tag))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Evaluate edits keyed by relative stem, with [feature, layout] or null for "
            "deletion."
        )
    )
    async def refine_scenarios(  # noqa: DC02 - MCP tool
        parent: Annotated[str, Field(description="ID of the saved run whose scenarios these edits modify.")],
        edits: Annotated[dict[str, tuple[str, str] | None], Field(description="Map relative scenario stems to [feature text, layout text] pairs or null to delete.")],
        ctx: Context,
        *,
        tag: Annotated[str | None, Field(description="Optional label for the resulting run.")] = None,
        refinement_id: Annotated[str | None, Field(description="Study ID from configure_refinement. Omit to use the active study.")] = None,
    ) -> _Result:
        """Evaluate edits keyed by relative stem, with [feature, layout] or null for deletion.

        Args:
            parent: ID of the saved run whose scenarios these edits modify.
            edits: Map relative scenario stems to [feature text, layout text] pairs or null to
                delete.
            ctx: Request context supplied by the MCP server.
            tag: Optional label for the resulting run.
            refinement_id: Study ID from configure_refinement. Omit to use the active study.
        """
        return await run(
            "refine_scenarios", ctx, lambda: study(refinement_id).iterate(parent, edits, tag=tag),
        )

    @mcp.tool(annotations=_READ, description="Read the saved comparison for one refinement run.")
    async def refinement_report(  # noqa: DC02 - MCP tool
        run_id: Annotated[str, Field(description="ID of the saved run to inspect.")],
        ctx: Context,
        *,
        refinement_id: Annotated[str | None, Field(description="Study ID from configure_refinement. Omit to use the active study.")] = None,
    ) -> _Result:
        """Read the saved comparison for one refinement run.

        Args:
            run_id: ID of the saved run to inspect.
            ctx: Request context supplied by the MCP server.
            refinement_id: Study ID from configure_refinement. Omit to use the active study.
        """
        return await run("refinement_report", ctx, lambda: study(refinement_id).report(run_id))

    @mcp.tool(annotations=_WRITE,
        description=(
            "Export two or more saved runs as HTML and JSON. Each run can override its tag."
        )
    )
    async def compare_refinement(  # noqa: DC02 - MCP tool
        ctx: Context,
        *,
        runs: Annotated[list[_RefinementRun] | None, Field(description="Two or more saved runs in display order. Omit when using before and after.")] = None,
        refinement_id: Annotated[str | None, Field(description="Study ID from configure_refinement. Omit to use the active study.")] = None,
        before: Annotated[str | None, Field(description="Baseline run ID for a two-run comparison. Supply with after.")] = None,
        after: Annotated[str | None, Field(description="Comparison run ID for a two-run comparison. Supply with before.")] = None,
        before_tag: Annotated[str | None, Field(description="Optional display label for the baseline in a two-run comparison.")] = None,
        after_tag: Annotated[str | None, Field(description="Optional display label for the second run in a two-run comparison.")] = None,
    ) -> _Result:
        """Export two or more saved runs as HTML and JSON.

        Args:
            ctx: Request context supplied by the MCP server.
            runs: Two or more saved runs in display order. Omit when using before and after.
            refinement_id: Study ID from configure_refinement. Omit to use the active study.
            before: Baseline run ID for a two-run comparison. Supply with after.
            after: Comparison run ID for a two-run comparison. Supply with before.
            before_tag: Optional display label for the baseline in a two-run comparison.
            after_tag: Optional display label for the second run in a two-run comparison.
        """
        def compare() -> _Result:
            if runs is not None:
                if any(value is not None for value in (before, after, before_tag, after_tag)):
                    raise ValueError("use runs or the before/after pair")
                selections = [(entry.id, entry.tag) for entry in runs]
            elif before is not None and after is not None:
                selections = [(before, before_tag), (after, after_tag)]
            else:
                raise ValueError("supply at least two entries in runs")
            return study(refinement_id).compare(selections)

        return await run("compare_refinement", ctx, compare)

    @mcp.tool(annotations=_WRITE,
        description=(
            "Give the configured authoring agent the tutor and run up to this many proposals."
        )
    )
    async def run_refinement(  # noqa: DC02 - MCP tool
        iterations: Annotated[int, Field(description="Maximum number of proposals the authoring agent may submit.")],
        ctx: Context,
        *,
        tag_prefix: Annotated[str | None, Field(description="Prefix for labels assigned to the generated runs.")] = None,
        refinement_id: Annotated[str | None, Field(description="Study ID from configure_refinement. Omit to use the active study.")] = None,
    ) -> _Result:
        """Give the configured authoring agent the tutor and run up to this many proposals.

        Args:
            iterations: Maximum number of proposals the authoring agent may submit.
            ctx: Request context supplied by the MCP server.
            tag_prefix: Prefix for labels assigned to the generated runs.
            refinement_id: Study ID from configure_refinement. Omit to use the active study.
        """
        loop = asyncio.get_running_loop()
        active = True

        async def publish(count: int, message: str) -> None:
            if active and ctx.protocol_version:
                await ctx.report_progress(count, message=message)

        def report(count: int, message: str) -> None:
            if active:
                asyncio.run_coroutine_threadsafe(publish(count, message), loop).result()

        try:
            return await run(
                "run_refinement", ctx,
                lambda: study(refinement_id).run_loop(
                    iterations, tag_prefix=tag_prefix, progress=report,
                ),
            )
        finally:
            active = False


class _ClewServer(MCPServer[None]):
    """Normalize SDK validation failures that occur before any tool handler runs."""

    versioned_plans = False

    async def call_tool(
        self, name: str, arguments: dict[str, object], context: Context[None] | None = None,
    ) -> CallToolResult | InputRequiredResult:
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as error:
            # The SDK adds a prose prefix around handler errors. Keep our JSON parseable.
            if isinstance(error.__cause__, _IssueError):
                raise ToolError(str(error.__cause__)) from error
            if not isinstance(error.__cause__, ValidationError):
                raise
            # Only the field path is safe to return. The SDK message can echo rejected values.
            problem = error.__cause__.errors(include_input=False)[0]
            argument = ".".join(map(str, problem["loc"]))
            issue = {
                "code": "invalid_input", "tool": name, "argument": argument,
                "next": "correct_input",
                "guidance": f"Check {argument} against the {name} input schema.",
            }
            if self.versioned_plans and name in wire.COMMANDS:
                raise ToolError(json.dumps(wire.refusal([issue]))) from error
            raise ToolError(json.dumps({"issues": [issue]})) from error


def build_server(
    tools: AuthoringTools, *, name: str = "clewkit", plan: PlanTools | None = None,
    refinement: Refinement | None = None, allow_inline_refinement: bool = False,
) -> MCPServer[None]:
    """ClewKit's own server with the authoring tools registered, plus the plan-review tools
    when the host passes ``plan`` (they need a live ``Session``)."""
    mcp: MCPServer[None] = _ClewServer(
        name=name,
        title="ClewKit scenario authoring",
        instructions=(
            "Keep a running memory of what the user does (record_action), then turn it into a "
            "scenario on request: list_records, draft_scenario, edit_step, preview_scenario, "
            "save_scenario. Choose which records to keep and show the preview. "
            "Before saving, flag actions that could duplicate a third-party write, asynchronous "
            "job or subprocess output. These need # repeatable: false in the feature. "
            "See preview_scenario for details."
            + (
                " To help the user do a task, call propose_plan. Report the outcome when it "
                "starts automatically. For a proposal, show the steps and wait for approval. "
                "If they reject steps, call revise_plan with the step numbers and their reason.\n\n"
                + planning_guide(plan.session.planner)
                + ("\n\n" + wire.GUIDE if plan.response_version == 2 else "")
                if plan is not None
                else ""
            )
            + (
                "\n\nCall configure_refinement with an inline configuration to start a new study. "
                "Keep its refinement_id to select that study in later calls."
                if allow_inline_refinement else ""
            )
            + (
                "\n\nCall start_refinement before editing scenario pairs. It returns the "
                "ClewKit tutor and baseline. Use clewkit_tutor to reread the instructions."
                if refinement is not None or allow_inline_refinement else ""
            )
        ),
        log_level="WARNING",
    )
    register(mcp, tools)
    if plan is not None:
        register_planning(mcp, plan)
    if refinement is not None or allow_inline_refinement:
        _register_refinement(mcp, refinement, allow_inline=allow_inline_refinement)
    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="ClewKit scenario-authoring MCP server (stdio)")
    parser.add_argument("--save-to", help="folder where saved scenarios are written")
    parser.add_argument(
        "--refinement-config", type=Path, help="enable refinement tools for this JSON configuration",
    )
    parser.add_argument(
        "--no-inline-refinement", action="store_true", help="disable inline refinement configuration",
    )
    driver = parser.add_mutually_exclusive_group()
    driver.add_argument("--driver", type=Path, help="Serve plans using a trusted local MCP app mapping.")
    driver.add_argument("--check-driver", type=Path, help="Validate a mapping and read live state without taking actions.")
    args = parser.parse_args(argv)
    configure_from_env("clewkit-mcp")
    if args.driver or args.check_driver:
        from clew.mcp_driver import mapped_session
        from clew.plugins import DriverError

        if args.save_to or args.refinement_config:
            parser.error("Mapped planning does not support authoring or refinement options.")
        try:
            with mapped_session(args.driver or args.check_driver) as tools:
                if args.check_driver:
                    print("Mapping valid. Read app state without running actions.")
                    return
                server: MCPServer[None] = _ClewServer(
                    name="clewkit-planning", log_level="WARNING",
                    instructions="Propose a plan and wait for user approval. " + wire.GUIDE,
                )
                register_planning(server, tools)
                server.run("stdio")
        except (DriverError, ValueError, OSError) as error:
            parser.error(str(error))
        return
    sink = folder_sink(args.save_to) if args.save_to else None
    refinement = Refinement.from_config(args.refinement_config) if args.refinement_config else None
    build_server(
        AuthoringTools(sink=sink), refinement=refinement,
        allow_inline_refinement=not args.no_inline_refinement,
    ).run("stdio")


if __name__ == "__main__":
    main()
