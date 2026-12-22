"""Summarize `slm_matrix.py` results into one table (markdown + JSON)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("matrix_dir", type=Path)
    ap.add_argument("--quality", type=Path, help="grade_outputs.py JSON (optional)")
    ap.add_argument("--sizes", type=Path, help="JSON {model_stem: size_mb} (optional)")
    ap.add_argument("-o", "--output", type=Path, required=True)
    args = ap.parse_args()
    quality = json.loads(args.quality.read_text())["summary"] if args.quality else {}
    sizes = json.loads(args.sizes.read_text()) if args.sizes else {}
    table: dict[str, dict[str, object]] = {}
    for path in sorted(args.matrix_dir.glob("*.json")):
        model, device = path.stem.rsplit(".", 1)
        r = json.loads(path.read_text(encoding="utf-8"))
        e = table.setdefault(model, {"size_mb": sizes.get(model)})
        e[device] = {
            "itemize_ms_median": r["itemizer"]["latency_ms"]["median"],
            "itemize_ms_p95": r["itemizer"]["latency_ms"]["p95"],
            "judge_ms_median": r["judge"]["latency_ms"]["median"],
            "split_route_ok": r["itemizer"]["plan_ok_rate"],
            "count_ok": r["itemizer"]["count_ok_rate"],
            "ids_kept": r["itemizer"]["ids_kept_rate"],
            "judge_route_ok": r["judge"]["plan_ok_rate"],
        }
        e["reference"] = r["reference"]
        if model in quality:
            e["claude_quality"] = quality[model]["mean"]
    args.output.write_text(json.dumps(table, indent=2), encoding="utf-8")
    pct = lambda v: f"{100 * v:.0f}%"  # noqa: E731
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
