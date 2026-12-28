"""Lint MCP declarations without importing the SDK, then check what clients see."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mcp.server.mcpserver import MCPServer

    MCPServerNone = MCPServer[None]


import ast
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from clew.authoring import AuthoringTools
from clew.forms import PlanForms
from clew.plan_tools import PlanTools
from clew.session import Session
from clew.workflows import PlanBook, SessionHooks

SOURCE = Path(__file__).resolve().parents[1] / "src" / "clew"


def _literal_text(node: ast.expr | None) -> str | bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip()


def _description(call: ast.Call) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == "description"), None)


def _documented(annotation: ast.expr | None) -> bool:
    """Only outer metadata describes the argument itself, rather than a list item."""
    if not (
        isinstance(annotation, ast.Subscript)
        and ast.unparse(annotation.value) == "Annotated"
        and isinstance(annotation.slice, ast.Tuple)
    ):
        return False

    return any(
        isinstance(meta, ast.Call)
        and ast.unparse(meta.func) == "Field"
        and _literal_text(_description(meta))
        for meta in annotation.slice.elts[1:]
    )


def _declarations(
    tree: ast.Module,
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.Call]]:
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in fn.decorator_list:
                if (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "tool"
                ):
                    yield fn, decorator


def _described(node: ast.expr | None) -> str | bool:
    if isinstance(node, ast.IfExp):
        return _described(node.body) and _described(node.orelse)

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _described(node.left) or _described(node.right)

    # Dynamic values are also checked against the published SDK schemas.
    return _literal_text(node) or isinstance(node, (ast.Name, ast.Attribute, ast.Subscript))


def _problems(tree: ast.Module) -> Iterator[str]:
    for fn, decorator in _declarations(tree):
        if not _described(_description(decorator)):
            yield f"{fn.lineno}: {fn.name} needs an explicit tool description"

        doc = ast.get_docstring(fn) or ""
        section = re.search(r"(?ms)^Args:[ \t]*\n((?:[ \t]+[^\n]*\n?)+)", doc)
        documented = set()

        if section:
            documented = set(re.findall(r"(?m)^    (\w+):[ \t]+\S", section[1]))

        args = fn.args

        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
            if arg is None:
                continue

            if arg.arg not in documented:
                yield f"{arg.lineno}: {fn.name}.{arg.arg} needs an Args entry"

            if arg.annotation and ast.unparse(arg.annotation) == "Context":
                continue

            if not _documented(arg.annotation):
                yield f"{arg.lineno}: {fn.name}.{arg.arg} needs Field(description=...)"

    for model in ast.walk(tree):
        if isinstance(model, ast.ClassDef) and any(
            ast.unparse(base) == "BaseModel" for base in model.bases
        ):
            for field in model.body:
                if isinstance(field, ast.AnnAssign) and not _documented(field.annotation):
                    name = ast.unparse(field.target)

                    yield f"{field.lineno}: {model.name}.{name} needs Field(description=...)"


def _sources() -> Iterator[tuple[Path, ast.Module]]:
    for path in SOURCE.rglob("*.py"):
        source = path.read_text(encoding="utf-8")

        if ".tool" in source or "BaseModel" in source:
            yield path.relative_to(SOURCE), ast.parse(source, filename=str(path))


def test_static_mcp_descriptions() -> None:
    """Check every MCP declaration for tool and argument documentation offline."""
    problems = [f"{path}:{error}" for path, tree in _sources() for error in _problems(tree)]
    assert not problems, "\n" + "\n".join(problems)


def test_lint_reports_undocumented_arguments_even_on_optional_tools() -> None:
    """Detect missing descriptions even on conditionally registered tools."""
    tree = ast.parse('''
if enabled:
    @server.tool()
    async def missing(ctx: Context, *, step: int = 1):
        pass

@server.tool(description="  ")
def blank(ctx: str, name: Annotated[str, Field(description=" ")]):
    """Overridden by the blank description."""

@server.tool(description="Read the current view.")
def read(view: Annotated[str, Field(description="View ID")]):
    pass

class Choice(BaseModel):
    widget: str
''')
    errors = [error.partition(": ")[2] for error in _problems(tree)]
    assert sorted(errors) == sorted(
        [
            "blank needs an explicit tool description",
            "blank.ctx needs an Args entry",
            "blank.ctx needs Field(description=...)",
            "blank.name needs an Args entry",
            "blank.name needs Field(description=...)",
            "missing needs an explicit tool description",
            "missing.ctx needs an Args entry",
            "missing.step needs an Args entry",
            "missing.step needs Field(description=...)",
            "read.view needs an Args entry",
            "Choice.widget needs Field(description=...)",
        ]
    )


def test_docstring_does_not_replace_an_explicit_description() -> None:
    """Require explicit decorator text and nonempty argument documentation."""
    tree = ast.parse('''
@server.tool()
def read():
    """Read a plan."""

@server.tool(description="New" if versioned else None)
def version():
    """Return the version."""

@server.tool(description="Show the plan.")
def show(plan: Annotated[str, Field(description="Plan ID")]):
    """Show a plan.

    Args:
        plan:
    """
''')
    assert ["read", "version", "show.plan"] == [error.split()[1] for error in _problems(tree)]


@pytest.mark.parametrize("version", [1, 2])
def test_published_mcp_descriptions(version: int) -> None:
    """Verify clients receive descriptions for tools and nested schema fields."""
    pytest.importorskip("mcp")
    _assert_tools_described(_build_full_server(version))


def _build_full_server(version: int) -> MCPServerNone:
    """Build a server with every tool set registered, using planning response `version`."""
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server, register_book, register_planning

    server = build_server(AuthoringTools(), allow_inline_refinement=True)
    session = Mock(
        spec=Session,
        views=SimpleNamespace(supported=True, previews_supported=True),
        layouts=SimpleNamespace(supported=True),
        explanation_mode=False,
    )
    book = PlanBook(lambda _: PlanTools(session))
    hooks = SessionHooks(lambda _: book, lambda *_: [], lambda *_: None)
    register_book(server, book, session_hooks=hooks)

    planning = PlanTools(session, response_version=version)
    register_planning(server, planning, forms=PlanForms(planning, lambda _: None))

    return server


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def _assert_tools_described(server: MCPServerNone) -> None:
    """Check that clients see every declared tool and field with a description."""
    tools = asyncio.run(server.list_tools())
    expected = {fn.name for _, tree in _sources() for fn, _ in _declarations(tree)}
    assert expected and {tool.name for tool in tools} == expected

    for tool in tools:
        assert tool.description and tool.description.strip(), tool.name
        assert tool.annotations is not None, tool.name
        assert isinstance(tool.annotations.read_only_hint, bool), tool.name
        schema = tool.input_schema
        assert "ctx" not in schema.get("properties", {})

        for obj in [schema, *schema.get("$defs", {}).values()]:
            for key, field in obj.get("properties", {}).items():
                assert field.get("description", "").strip(), f"{tool.name}.{key}"
