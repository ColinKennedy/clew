"""Summarize `slm_matrix.py` results into one table (markdown + JSON)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import NotRequired, TypedDict, cast


class DeviceRow(TypedDict):
    """One model's timings and scores on one device."""
    itemize_ms_median: float
    itemize_ms_p95: float
    judge_ms_median: float
    split_route_ok: float
    count_ok: float
    ids_kept: float
    judge_route_ok: float


class ModelRow(TypedDict):
    """One model's size and its results per device."""
    size_mb: float | None
    cpu: NotRequired[DeviceRow]
    gpu: NotRequired[DeviceRow]
    reference: NotRequired[object]
    claude_quality: NotRequired[float]


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("matrix_dir", type=Path)
    ap.add_argument("--quality", type=Path, help="grade_outputs.py JSON (optional)")
    ap.add_argument("--sizes", type=Path, help="JSON {model_stem: size_mb} (optional)")
    ap.add_argument("-o", "--output", type=Path, required=True)

    return ap.parse_args()


def _collect_table(args: argparse.Namespace) -> dict[str, ModelRow]:
    """Merge the per-device result files into one row per model."""
    quality = json.loads(args.quality.read_text())["summary"] if args.quality else {}
    sizes = json.loads(args.sizes.read_text()) if args.sizes else {}
    table: dict[str, ModelRow] = {}

    for path in sorted(args.matrix_dir.glob("*.json")):
        model, device = path.stem.rsplit(".", 1)
        r = json.loads(path.read_text(encoding="utf-8"))
        e = table.setdefault(model, {"size_mb": sizes.get(model)})
        device_row: DeviceRow = {
            "itemize_ms_median": r["itemizer"]["latency_ms"]["median"],
            "itemize_ms_p95": r["itemizer"]["latency_ms"]["p95"],
            "judge_ms_median": r["judge"]["latency_ms"]["median"],
            "split_route_ok": r["itemizer"]["plan_ok_rate"],
            "count_ok": r["itemizer"]["count_ok_rate"],
            "ids_kept": r["itemizer"]["ids_kept_rate"],
            "judge_route_ok": r["judge"]["plan_ok_rate"],
        }

        if device == "cpu":
            e["cpu"] = device_row
        elif device == "gpu":
            e["gpu"] = device_row
        else:
            # Other devices remain part of the JSON output.

            cast(dict[str, object], e)[device] = device_row

        e["reference"] = r["reference"]

        if model in quality:
            e["claude_quality"] = quality[model]["mean"]

    return table


def _print_table(table: dict[str, ModelRow]) -> None:
    """Print the Markdown comparison table for models that have a CPU run."""

    def pct(value: float) -> str:
        return f"{100 * value:.0f}%"

    print(
        "| model | size MB | split ms CPU (p95) | split ms GPU | judge ms CPU "
        "| route ok (split) | count ok | ids kept | route ok (judge) | Claude "
        "1-5 |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")

    for model, e in table.items():
        c, g = e.get("cpu"), e.get("gpu")

        if not c:
            continue

        print(
            f"| {model} | {e['size_mb'] or '-'} | "
            f"{c['itemize_ms_median']:.0f} ({c['itemize_ms_p95']:.0f}) | "
            f"{g['itemize_ms_median']:.0f} | {c['judge_ms_median']:.0f} | "
            if g
            else f"| {model} | ... | ",
            end="",
        )
        quality = e.get("claude_quality", "-")

        if not isinstance(quality, str):
            quality = format(quality, ".2f")

        print(
            f"{pct(c['split_route_ok'])} | {pct(c['count_ok'])} | "
            f"{pct(c['ids_kept'])} | {pct(c['judge_route_ok'])} | "
            f"{quality} |"
        )


def main() -> int:
    """Combine the matrix results into one JSON table and print it."""
    args = _parse_args()

    table = _collect_table(args)

    args.output.write_text(json.dumps(table, indent=2), encoding="utf-8")
    _print_table(table)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
