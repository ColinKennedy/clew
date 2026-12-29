"""Ask Sol once per distinct close choice, after local runs have been saved."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from benchmarks.host_fixture import host_module
from fast_path_fixtures import study_library

from .study import close_pair, report, signature

if TYPE_CHECKING:
    from typing import Any

AcpClient = host_module("acp.client").AcpClient
agent_command = host_module("acp.config").agent_command


def _codex_client(parts: list[str]) -> Any:  # type: ignore[explicit-any]
    """Build a tool-free Codex client that appends its reply text to `parts`."""

    def _update(event: dict[str, str]) -> None:
        if event["kind"] == "text":
            parts.append(event["text"])

    client = AcpClient(
        agent_command(agent="codex"),
        _update,
        system_prompt="Return the requested JSON only. Do not use tools.",
        allow_tool=lambda _: False,
        model="gpt-6.2-sol",
    )

    return client


async def main() -> None:
    """Ask for votes on unanswered close choices, then report."""
    rows = [
        json.loads(line) for file in sys.argv[2:] for line in Path(file).read_text().splitlines()
    ]
    output = Path(sys.argv[1])
    votes = json.loads(output.read_text()) if output.exists() else {}
    lib = study_library()
    steps = {name: step for (_, name), step in lib.steps.items()}

    if all(
        signature(row["request"], d["plans"]) in votes
        for row in rows
        for d in row["decisions"].values()
        if close_pair(d["plans"])
    ):
        report(rows, votes)

        return

    parts: list[str] = []

    client = _codex_client(parts)

    try:
        for row in rows:
            for d in row["decisions"].values():
                key = signature(row["request"], d["plans"])

                if not close_pair(d["plans"]) or key in votes:
                    continue

                candidates = [[steps[n] for n in p[1]] for p in d["plans"]]
                start = perf_counter()
                parts.clear()
                options = [
                    [step.action or step.look or step.id for step in path] for path in candidates
                ]
                prompt = (
                    "Rank these zero-based candidates for the intent. "
                    "Return a JSON array of indices. "
                    + json.dumps({"intent": row["request"], "candidates": options})
                )

                async with asyncio.timeout(90):
                    if not client.started:
                        await client.start()

                    await client.prompt(prompt)

                order = json.loads("".join(parts).strip().removeprefix("```json").strip("` \r\n"))
                duration = (perf_counter() - start) * 1000

                if (
                    not isinstance(order, list)
                    or not order
                    or type(order[0]) is not int
                    or not 0 <= order[0] < len(options)
                ):
                    raise ValueError("No valid choice")

                votes[key] = [order[0], duration]
                print(row["case"], votes[key], flush=True)
                output.write_text(json.dumps(votes, indent=2))
    finally:
        await client.close()

    report(rows, votes)


if __name__ == "__main__":
    asyncio.run(main())
