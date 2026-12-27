"""Opt-in live token comparison. Each trial uses a fresh Claude CLI session."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmarks.drivers.compare import HERE, Direct, connect, prepare
from mcp.server import MCPServer

from clew import load_library, replay

LOG = Path("checks.jsonl")


def record(item: str | None) -> None:
    """Save observed IDs independently of the agent's final text."""
    with LOG.open("a") as stream:
        print(json.dumps(item), file=stream)


def serve(route: str, host: Path | None) -> None:
    """Expose either individual actions or one call for both approved steps."""
    prepare(host)
    scenario = load_library(Path("scenarios"))["open_file"]
    server: MCPServer[None] = MCPServer(name="picker", log_level="WARNING")
    kind = "project" if host else "file"
    with connect(route, host) as driver:
        if route == "agent":
            assert isinstance(driver, Direct)

            @server.tool()
            async def select(item: str) -> dict[str, bool]:
                """Select the supplied ID. Read the selection separately to verify it."""
                return driver.select(item)

            @server.tool()
            async def read_selection() -> dict[str, str | None]:
                """Read the current selection."""
                item = driver.observe().selection.get(kind)
                record(item)
                return {"selected": item}

        else:

            @server.tool()
            async def run_steps(first: str, second: str) -> dict[str, list[str]]:
                """Select first then second. Verify each before continuing. Return observed IDs."""
                verified = []
                for item in (first, second):
                    report = replay(scenario, driver, bindings={kind: item})
                    after = report.outcomes[0].after
                    if not report.ok or not after:
                        raise RuntimeError(str(report))
                    verified.append(after.selection[kind])
                    record(verified[-1])
                return {"verified": verified}

        server.run("stdio")


def trial(folder: Path, route: str, host: Path | None, ids: list[str]) -> None:
    """Time a whole fresh CLI invocation, including starting its local tool server."""
    command = ["-m", "benchmarks.drivers.chat", "--serve", route]
    if host:
        command.extend(["--host", str(host)])
    root = HERE.parents[1]
    env = {
        "PYTHONPATH": os.pathsep.join([str(root), str(root / "src")]),
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
    }
    picker = {"command": sys.executable, "args": command, "env": env, "cwd": str(folder)}
    (folder / "config.json").write_text(json.dumps({"mcpServers": {"picker": picker}}))
    prompt = (
        f"Select {ids[0]} then {ids[1]} in that order. Verify each selection before "
        "continuing. Reply with only the verified IDs."
    )
    args = [
        "claude",
        "-p",
        prompt,
        "--model",
        "haiku",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--mcp-config",
        "config.json",
        "--tools",
        "",
        "--allowedTools",
        "mcp__picker__select,mcp__picker__read_selection,mcp__picker__run_steps",
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--max-turns",
        "7",
        "--system-prompt",
        "Operate the test picker using only its provided tools.",
    ]
    start = perf_counter()
    run = subprocess.run(
        args,
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=120,
        env=dict(os.environ, MCP_TIMEOUT="60000"),
    )
    seconds = perf_counter() - start
    if not run.stdout:
        raise RuntimeError(run.stderr[:300])
    response = json.loads(run.stdout)
    log = folder / LOG
    observed = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    usage = response["usage"]
    fields = [
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    ]
    print(
        json.dumps(
            dict(
                app="projects" if host else "files",
                route=route,
                ids=ids,
                observed=observed,
                success=observed == ids and not response["is_error"],
                seconds=round(seconds, 3),
                turns=response["num_turns"],
                models=list(response["modelUsage"]),
                **{field: usage[field] for field in fields},
            )
        ),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--host", type=Path)
    parser.add_argument("--serve", choices=["agent", "python", "yaml"])
    options = parser.parse_args()
    if options.serve:
        serve(options.serve, options.host)
    elif options.live:
        routes = ["agent", "python", "yaml"]
        for i in range(3):
            for host_path in [None, options.host.resolve()] if options.host else [None]:
                pair = ["ORBIT", "HALCYON"] if host_path else ["doc040", "doc050"]
                for mode in routes[i:] + routes[:i]:
                    with TemporaryDirectory() as tmp:
                        trial(Path(tmp), mode, host_path, pair[::-1] if i % 2 else pair)
    else:
        parser.error("--live required. Uses your Claude account for 9 calls per app.")
