"""Charts from clewkit's local evaluation reports.

Plots are opt-in: they need matplotlib, which ships in the ``ci`` extra
(``pip install clewkit[ci]`` or ``uv run --extra ci ...``). This module imports without it.
JSON reports never depend on it, so callers use :func:`try_plot` to chart when they can.
"""

import importlib
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import mean
from typing import TYPE_CHECKING, cast

from clew.evaluation import FactorPoint, RankerWeightPoint, Result, SweepResult, label_name
from clew.run_tags import ordered_tags
from clew.telemetry import span

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

    from clew.thresholds import ThresholdRow

__all__ = ["PLOT_HINT", "PlottingUnavailable", "plot", "try_plot"]

PLOT_HINT = (
    "plots are off: matplotlib is not installed. Install clewkit[ci] (uv run --extra ci ...)."
)


class PlottingUnavailable(ImportError):
    """matplotlib is not installed, so no chart can be drawn."""


def try_plot(source: Path, output: Path, *, case: str | None = None) -> bool:
    """Chart a report or one ranker case. Without matplotlib, return False and print a hint."""
    try:
        plot(source, output, case=case)
    except PlottingUnavailable:
        print(f"clew: {PLOT_HINT}", file=sys.stderr)

        return False

    return True


def _name(row: Result | SweepResult) -> str:
    """The model a sweep row or an evaluation result belongs to."""
    label = row.get("label")

    return cast(SweepResult, row)["model"] if "model" in row else label_name(label)


def _saved_rows(source: Path | Sequence[Result]) -> Sequence[Result | SweepResult]:
    """Read a saved report, or use the given attempts as they are."""
    if isinstance(source, Path):
        with span("clew.load.results", clew_path=source.as_posix()):
            data = json.loads(source.read_text(encoding="utf-8-sig"))
            rows = cast(Sequence[Result | SweepResult], data)
    else:
        rows = source

    return rows


def plot(source: Path | Sequence[Result], output: Path, *, case: str | None = None) -> None:
    """Plot a saved report or a collection of evaluation attempts."""
    try:
        importlib.import_module("matplotlib")
        # NOTE: needs the optional `ci` extra, so only the code that uses it imports it.
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
    except ImportError as exc:
        raise PlottingUnavailable(PLOT_HINT) from exc

    rows = _saved_rows(source)

    if not rows:
        raise ValueError("the evaluation report has no rows")

    if "tuning" in rows[0] and "kind" in rows[0]:
        figure = Figure(layout="constrained")
        FigureCanvasAgg(figure)
        _threshold_panels(figure, cast("list[ThresholdRow]", rows))

        with span("clew.write.threshold_plot", clew_path=output.as_posix()):
            output.parent.mkdir(parents=True, exist_ok=True)
            figure.savefig(output, dpi=130)

        return

    if "remaining_gaps" in rows[0] and "share" in rows[0]:
        figure = Figure(figsize=(8, 4.5), layout="constrained")
        FigureCanvasAgg(figure)
        _ranker_lines(figure, cast(list[RankerWeightPoint], rows), case)

        with span("clew.write.ranker_plot", clew_path=output.as_posix()):
            output.parent.mkdir(parents=True, exist_ok=True)
            figure.savefig(output)

        return

    figure = Figure(figsize=(8, 4.5), layout="constrained")
    FigureCanvasAgg(figure)
    axis = figure.subplots()

    if (
        not isinstance(source, Path)
        or ("thresholds" in (rows[0].get("label") or {}) and "guidance" in rows[0])
        or any(
            "assessment" in row or ("case" in row and "tag" in row.get("label", {}))
            for row in rows
        )
    ):
        attempts = [row for row in cast(list[Result], rows) if case is None or row["case"] == case]

        if not attempts:
            raise ValueError(f"no evaluation attempts for case {case!r}")

        _permutation_chart(figure, attempts)

        with span("clew.write.permutation_plot", clew_path=output.as_posix()):
            output.parent.mkdir(parents=True, exist_ok=True)
            figure.savefig(output)

        return

    if case is not None:  # colint: ignore[API-006] - "" is not None
        raise ValueError("case selection requires a ranker weight or permutation report")

    if "factor" in rows[0]:
        _factor_lines(axis, cast(list[FactorPoint], rows))
        output.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(output)

        return

    models = list(dict.fromkeys(_name(row) for row in rows))

    if "weights" in rows[0] and len(models) > 1:
        _model_by_weights(figure, axis, cast(list[SweepResult], rows), models)
    elif "weights" in rows[0]:
        sweep_rows = cast(list[SweepResult], rows)

        for group, label in (("tune", "Tuning"), ("holdout", "Holdout")):
            scores = [
                (i + 1, score)
                for i, row in enumerate(sweep_rows)
                if isinstance(score := row.get(group), (int, float))
            ]

            if scores:
                x, y = zip(*scores, strict=True)
                axis.plot(x, y, marker="o", label=label)

        axis.set(
            xlabel="Weight combination (ranked by tuning score)",
            ylabel="Step accuracy",
            ylim=(0, 1.05),
        )
        axis.legend()
    else:
        for model in models:
            by_group: dict[tuple[bool, int], list[float]] = defaultdict(list)

            for row in cast(list[Result], rows):
                if _name(row) == model:
                    by_group[(row["holdout"], row["level"])].append(row["distance"])

            prefix = f"{model} " if len(models) > 1 else ""

            for holdout, label in ((False, "Tuning"), (True, "Holdout")):
                points = sorted(
                    (level, mean(scores))
                    for (group, level), scores in by_group.items()
                    if group == holdout
                )

                if points:
                    x, y = zip(*points, strict=True)
                    axis.plot(x, y, marker="o", label=prefix + label)

        axis.set(xlabel="Information level", ylabel="Mean path edit distance")
        modes = {r["level"]: r["guidance"] for r in cast(list[Result], rows) if "guidance" in r}

        if modes:
            axis.set_xticks(sorted(modes), [modes[k] for k in sorted(modes)], rotation=20)
            axis.set_xlabel("Guidance")

        axis.legend()

    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output)


def _model_by_weights(
    figure: "Figure", axis: "Axes", rows: list[SweepResult], models: list[str]
) -> None:
    """Heatmap of tuning score: one row per model, one column per weight combination."""
    combos: dict[tuple[tuple[str, float], ...], dict[str, float]] = {}

    for row in rows:
        weights = cast(Mapping[str, float], row["weights"])
        score = row.get("tune")

        if isinstance(score, (int, float)):
            combos.setdefault(tuple(sorted(weights.items())), {})[_name(row)] = float(score)

    ranked = sorted(combos.values(), key=lambda scores: -mean(scores.values()))
    grid = [[scores.get(model, float("nan")) for scores in ranked] for model in models]
    image = axis.imshow(grid, aspect="auto", vmin=0, vmax=1, cmap="viridis")
    axis.set_yticks(range(len(models)), models)
    axis.set(xlabel="Weight combination (ranked by mean tuning score)", title="Step accuracy")
    figure.colorbar(image, ax=axis)


def _factor_lines(axis: "Axes", rows: list[FactorPoint]) -> None:
    series: dict[tuple[str, str], list[FactorPoint]] = defaultdict(list)

    for point in rows:
        series[point["model"], point["factor"]].append(point)

    multi = len({model for model, _ in series}) > 1
    missing = []
    axis.axhline(0, color="0.5", linewidth=0.8)
    colors = ("#0072B2", "#D55E00", "#009E73", "#CC79A7", "#7357BC")

    for i, ((model, factor), points) in enumerate(series.items()):
        name = f"{model} / {factor}" if multi else factor

        if not points[0]["available"]:
            missing.append(name)

            continue

        for holdout in (False, True):
            values = []

            for point in points:
                delta = point["holdout_delta"] if holdout else point["tune_delta"]

                if delta is not None:
                    values.append((point["weight"], delta))

            if values:
                x, y = zip(*sorted(values), strict=True)
                axis.plot(
                    x,
                    y,
                    "--" if holdout else "-",
                    marker="o",
                    color=colors[i % len(colors)],
                    label=name + (" (holdout)" if holdout else ""),
                )

    title = "Change from baseline" + ("\nUnavailable: " + ", ".join(missing) if missing else "")
    axis.set(
        xlabel="Factor weight (other weights fixed)",
        ylabel="Step accuracy change (percentage points)",
        title=title,
    )

    if axis.get_legend_handles_labels()[0]:
        axis.legend(loc="center left", bbox_to_anchor=(1, 0.5))


def _ranker_lines(figure: "Figure", rows: list[RankerWeightPoint], case: str | None) -> None:
    # NOTE: needs the optional `ci` extra, so only the code that uses it imports it.
    from matplotlib.ticker import MaxNLocator, PercentFormatter

    labels = {
        "keyword": "Keyword", "meaning": "Meaning", "ui": "UI continuity",
        "followed": "Scenario continuity",
        "ui_disruption": "UI disruption",
        "selection_continuity": "Selection continuity",
        "prerequisite_readiness": "Prerequisite readiness",
        "chunk_continuity": "Chunk continuity",
    }
    series: dict[str, list[tuple[float, float, int]]] = defaultdict(list)
    baseline: tuple[int, float] | None = None

    for row in rows:
        if case is None:  # colint: ignore[API-006] - "" is not None
            score, gaps = row["mean_route_score"], row["remaining_gaps"]
        else:
            match = next((result for result in row["cases"] if result["case"] == case), None)

            if match is None:
                raise ValueError(f"unknown ranker case: {case}")

            score, gaps = match["route_score"], match["remaining_gaps"]

        series[row["factor"]].append((row["share"], score, gaps))

        if row["baseline"]:
            baseline = gaps, score

    axis = figure.subplots()

    for label, points in series.items():
        _, scores, gap_counts = zip(*sorted(points), strict=True)
        (line,) = axis.plot(gap_counts, scores, marker=".", alpha=0.8, label=labels[label])
        color = line.get_color()
        axis.plot(gap_counts[0], scores[0], marker="o", mfc="none", color=color)
        axis.plot(gap_counts[-1], scores[-1], marker="s", mfc="none", color=color)

    if baseline:
        axis.plot(*baseline, marker="*", color="0.2", markersize=11, label="Base weights", zorder=5)

    max_gaps = max(gaps for points in series.values() for _, _, gaps in points)
    axis.set(
        xlabel="Remaining gaps (fewer →)",
        ylabel="Route match" if case else "Mean route match",
        xlim=(max(max_gaps, 1) + 0.12, -0.05),
        ylim=(0, 1.04),
    )
    axis.xaxis.set_major_locator(MaxNLocator(integer=True))

    if max_gaps == 0:
        axis.set_xticks([0])

    axis.yaxis.set_major_formatter(PercentFormatter(1))
    axis.grid(alpha=0.2)
    axis.legend(loc="lower left", fontsize="small")
    axis.set_title("Weight share: ○ 0%   □ 100%", loc="left", fontsize="small")
    axis.set_title("Better ↗ · 100% route match, 0 gaps", loc="right", fontsize="small")
    title = case if case is not None else f"{len(rows[0]['cases'])} cases"
    figure.suptitle(f"Ranking weight effects · {title}")


def _permutation_groups(rows: list[Result]) -> dict[str, list[Result]]:
    """Group attempts by tag, case, guidance and settings, in tag order."""
    groups: dict[str, list[Result]] = {}
    tags = ordered_tags(row.get("label", {}).get("tag") for row in rows)
    tag_order = {tag: index for index, tag in enumerate(tags)}

    for row in sorted(rows, key=lambda value: tag_order[value.get("label", {}).get("tag")]):
        labels = row.get("label", {})
        settings = ", ".join(f"{k}={v}" for k, v in sorted(labels.items()) if k != "tag")
        guidance = row.get("guidance", str(row["level"]))
        tag = labels.get("tag", "Untagged") if tags != [None] else ""
        name = " · ".join(filter(None, (tag, row["case"], guidance, settings)))
        groups.setdefault(name, []).append(row)

    return groups


# wanna-split: ignore[WS201] # this is already the helper for one value
def _metric_value(row: Result, section: str, key: str) -> object:
    """Read one metric of an attempt, falling back to its assessment for grades."""
    data = row.get(section)
    value = data.get(key) if isinstance(data, dict) else None

    if value is None and section == "grade":
        assessment = row.get("assessment", {})
        value = assessment.get("exact_route_and_outcome" if key == "passed" else key)

    if key == "passed" and "error" in row:
        value = False

    return value


def _metric_samples(runs: list[Result], section: str, key: str) -> list[float]:
    """Collect the metric from each attempt that has it. A failed attempt does not pass."""
    samples = []

    for row in runs:
        value = _metric_value(row, section, key)

        if isinstance(value, (int, float)):
            samples.append(float(value))

    return samples


def _permutation_chart(figure: "Figure", rows: list[Result]) -> None:
    groups = _permutation_groups(rows)

    figure.clear()
    axes = figure.subplots(1, 6, sharey=True)
    metrics = (
        ("Pass rate", "grade", "passed"), ("Route score", "grade", "route_score"),
        ("Outcome score", "assessment", "outcome_score"), ("Net points", "assessment", "points"),
        ("Review fulfillment", "review", "fulfillment"),
        ("Review efficiency", "review", "efficiency"),
    )
    figure.set_size_inches(20, max(4, 1.5 + 0.42 * len(groups)))

    for axis, (title, section, key) in zip(axes, metrics, strict=True):
        for index, runs in enumerate(groups.values()):
            samples = _metric_samples(runs, section, key)

            if samples:
                axis.scatter(samples, [index] * len(samples), s=12, alpha=0.45)
                axis.scatter([mean(samples)], [index], marker="|", s=90)

            axis.text(
                1.02, index, f"{len(samples)}/{len(runs)}",
                transform=axis.get_yaxis_transform(), va="center", fontsize=7,
            )

        if key != "points":
            axis.set_xlim(-0.04, 1.04)

        axis.set_title(title)
        axis.grid(axis="x", alpha=0.2)

    axes[0].set_yticks(range(len(groups)), list(groups), fontsize=8)
    axes[0].invert_yaxis()


def _panel_groups(rows: "list[ThresholdRow]") -> "dict[str, list[ThresholdRow]]":
    """Give each swept setting its rows. Without sweeps, group the named setups."""
    groups: dict[str, list[ThresholdRow]] = defaultdict(list)

    for row in rows:
        if "setting" in row:
            groups[row["setting"]].append(row)

    named = [row for row in rows if "setting" not in row]

    if not groups:
        groups["Setups"] = named

    return groups


def _threshold_panels(figure: "Figure", rows: "list[ThresholdRow]") -> None:
    """One small panel per swept setting. Without sweeps, one panel of named setups."""
    colors = {"right": "#257de0", "wrong": "#f47230"}

    def share(row: "ThresholdRow", outcome: str) -> float:
        counts = (row["tuning"], row["holdout"])

        if any(c.get("unanswered", 0) for c in counts):
            return float("nan")

        found = sum(c["right"] if outcome == "right" else c["wrong"] for c in counts)

        return found / sum(c["requests"] for c in counts)

    groups = _panel_groups(rows)

    columns = min(4, len(groups))
    lines = -(-len(groups) // columns)
    figure.set_size_inches(max(6, 3.6 * columns), 2.5 * lines + 0.9)
    grid = figure.subplots(lines, columns, sharey=True, squeeze=False)

    for axis in grid.flat[len(groups) :]:
        axis.set_visible(False)

    for axis, (setting, points) in zip(grid.flat, groups.items(), strict=False):
        spots = range(len(points))

        for outcome, color in colors.items():
            start = share(rows[0], outcome)
            axis.axhline(start, color="#666666", linewidth=1, linestyle=(0, (6, 4)))
            axis.plot(spots, [share(row, outcome) for row in points], marker="o", markersize=5,
                      linewidth=2, color=color, label=outcome.capitalize())

        axis.set_title(setting, loc="left", fontsize="medium")
        names = [f"{row['value']:g}" if isinstance(row.get("value"), (int, float))
                 else str(row.get("value", row["name"])) for row in points]
        axis.set_xticks(list(spots), names, rotation=45, ha="right", fontsize="x-small")
        axis.set_ylim(0, 1)
        axis.yaxis.set_major_formatter(lambda value, _: f"{value:.0%}")
        axis.grid(axis="y", alpha=0.2)
        axis.spines[["top", "right"]].set_visible(False)

    handles, labels = grid.flat[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="outside upper right", ncols=2, frameon=False)
    figure.suptitle("Share by setting. Gaps indicate missing replies. Dashed: starting setup",
                    x=0.01, ha="left",
                    fontsize="medium")
