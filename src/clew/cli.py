"""The ``clew`` command line."""

from __future__ import annotations

import argparse
import importlib
import io
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

from clew import __version__
from clew.lint import Catalog, lint
from clew.telemetry import span
from clew.vocabulary import Vocabulary

if TYPE_CHECKING:
    from clew.evaluation import Result


class _HelpMapAction(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[str] | None,
        option_string: str | None = None,
    ) -> None:
        with span("clew.cli.help_map", clew_cli_command=parser.prog):
            print("\n".join(_help_map_lines(parser, parser.prog, summary=self.const)))

        parser.exit()


def _read_results(path: Path) -> list[Result]:
    with span("clew.load.results", clew_path=path.as_posix()):
        return cast("list[Result]", json.loads(path.read_text(encoding="utf-8-sig")))


def _subcommands(
    parser: argparse.ArgumentParser,
) -> dict[str, tuple[argparse.ArgumentParser, str | None]]:
    children: dict[str, tuple[argparse.ArgumentParser, str | None]] = {}

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            summaries = {choice.dest: choice.help for choice in action._choices_actions}
            children.update(
                (name, (child, summaries.get(name))) for name, child in action.choices.items()
            )

    return children


def _usage(parser: argparse.ArgumentParser) -> str:
    """Put a parser's own arguments on one line, without help flags or subcommands."""
    arguments = [
        action
        for action in parser._actions
        if not isinstance(action, argparse._SubParsersAction)
        and "--help" not in action.option_strings
        and "--help-map" not in action.option_strings
    ]
    formatter = argparse.HelpFormatter("")
    formatter.add_usage(None, arguments, parser._mutually_exclusive_groups, prefix="")
    usage = " ".join(formatter.format_help().split())

    return usage


def _help_map_lines(
    parser: argparse.ArgumentParser, name: str, depth: int = 0, summary: str | None = None
) -> list[str]:
    usage = _usage(parser)
    description = " ".join((parser.description or summary or "").split())
    line = f"{'    ' * depth}- {name}"

    if usage:
        line += f" {usage}"

    if description:
        line += f"  {{{description}}}"

    lines = [line]

    for child_name, (child, child_summary) in sorted(_subcommands(parser).items()):
        lines.extend(_help_map_lines(child, child_name, depth + 1, child_summary))

    return lines


def _add_help_options(parser: argparse.ArgumentParser, summary: str | None = None) -> None:
    parser.add_argument("--help", action="help", help="show this help message and exit")
    parser.add_argument(
        "--help-map",
        action=_HelpMapAction,
        nargs=0,
        const=summary,
        default=argparse.SUPPRESS,
        help="show this command and its subcommands as a tree",
    )

    for child, child_summary in _subcommands(parser).values():
        if "--help-map" not in child._option_string_actions:
            _add_help_options(child, child_summary)


def _add_compare_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``compare`` subcommand."""
    compare = sub.add_parser(
        "compare", add_help=False, help="show changes in loaded scenarios and search text"
    )
    compare.add_argument("before", type=Path, help="original scenario directory")
    compare.add_argument("after", type=Path, help="edited scenario directory")
    compare.add_argument("--vocabulary", help="fact vocabulary for both directories (MODULE:ATTR)")


def _add_lint_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``lint`` subcommand."""
    lint_parser = sub.add_parser("lint", add_help=False, help="check scenario directories or files")
    lint_parser.add_argument(
        "paths", nargs="+", metavar="PATH", help="scenario directories or files"
    )
    lint_parser.add_argument(
        "--allow-legacy", action="store_true", help="accept pairs without schema declarations"
    )
    lint_parser.add_argument(
        "--strict", action="store_true",
        help="require repeat-message, repeat-confirm and repeat-confirm-tip on protected steps",
    )
    lint_parser.add_argument("--catalog", help="widget catalog file (JSON or YAML)")
    lint_parser.add_argument(
        "--root",
        help="project root that qml:/python: targets are relative to "
        "(default: nearest folder with a pyproject.toml; the git root is never used)",
    )
    lint_parser.add_argument(
        "--import-path",
        action="append",
        default=[],
        metavar="DIR",
        help="extra folder (relative to the root) searched for QML types and Python modules",
    )
    lint_parser.add_argument(
        "--vocabulary",
        metavar="MODULE:ATTR",
        help="fact vocabulary to use instead of the default: a clew.vocabulary.Vocabulary "
        "(or a function returning one)",
    )


def _add_refine_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``refine`` subcommand."""
    refine = sub.add_parser(
        "refine", add_help=False, help="evaluate isolated edits to a scenario library"
    )
    operations = refine.add_subparsers(dest="operation", required=True)

    for name, description in (
        ("tutor", "print the authoring tutor"), ("start", "evaluate the baseline"),
        ("iterate", "evaluate a JSON map of edits"), ("run", "run an agent-driven loop"),
        ("report", "read a saved run report"), ("compare", "visualize two tagged runs"),
        ("apply", "apply a reviewed snapshot"),
    ):
        operation = operations.add_parser(name, add_help=False, help=description)
        operation.add_argument("config", type=Path, help="refinement configuration (JSON)")

        if name in {"report", "apply"}:
            operation.add_argument("run_id", metavar="RUN", help="saved run ID")
        elif name == "compare":
            operation.add_argument("runs", nargs="*", metavar="RUN")
            operation.add_argument("--tagged", action="append", nargs=2, metavar=("TAG", "RUN"))
            operation.add_argument("--before-tag", help="override the first of two positional runs")
            operation.add_argument("--after-tag", help="override the second of two positional runs")
        elif name == "iterate":
            operation.add_argument("edits", type=Path)
            operation.add_argument("--parent", default="baseline", help="snapshot to edit")
            operation.add_argument("--tag", help="tag for the candidate's evaluation attempts")
        elif name == "run":
            operation.add_argument("--iterations", type=int, default=1, help="maximum proposals")
            operation.add_argument("--tag-prefix", help="prefix for numbered candidate tags")
        elif name == "start":
            operation.add_argument("--tag", help="tag for the baseline's evaluation attempts")


def _add_audit_duplicates_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``audit-duplicates`` subcommand."""
    audit_parser = sub.add_parser(
        "audit-duplicates",
        add_help=False,
        help="print an AI prompt to review near-duplicate scenario wording",
    )
    audit_parser.add_argument(
        "paths", nargs="+", type=Path, metavar="PATH", help="scenario files or directories"
    )


def _add_index_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``index`` subcommand."""
    index_parser = sub.add_parser(
        "index",
        add_help=False,
        help="build the search index for a library (keyword search, no model unless --model)",
        description="Build the search index for a library. It uses keyword search and no model. "
        "Older versions downloaded an English model and added meaning search by default. To get "
        "that back, add --model BAAI/bge-small-en-v1.5 --download.",
    )
    index_parser.add_argument("directory", help="directory holding *.feature + *.layout.yaml")
    index_parser.add_argument("--output", required=True, help="artifact directory to write")
    index_parser.add_argument(
        "--model",
        help="add meaning search with this fastembed model, such as BAAI/bge-small-en-v1.5. "
        "The model files must be on every computer that uses the index (default: no model)",
    )
    index_parser.add_argument(
        "--download", action="store_true",
        help="allow downloading the model from the internet. Without it, only local files are used",
    )
    index_parser.add_argument(
        "--model-cache-dir", help="directory holding the model files (fastembed cache)"
    )
    index_parser.add_argument(
        "--no-embeddings", action="store_true",
        help="ignore --model. An index has no model by default",
    )
    index_parser.add_argument(
        "--vocabulary", metavar="MODULE:ATTR", help="fact vocabulary (see 'clew lint')"
    )
    index_parser.add_argument(
        "--config", type=Path,
        help="ranking settings. If they set example_model, its data for the example lines is "
        "saved in the index",
    )


def _add_hook_options(evaluate_parser: argparse.ArgumentParser) -> None:
    """Add the options that plug in an agent or judges, and that label their results."""
    evaluate_parser.add_argument("--agent", metavar="MODULE:ATTR")
    evaluate_parser.add_argument("--gap-judge", metavar="MODULE:ATTR")
    evaluate_parser.add_argument("--route-judge", metavar="MODULE:ATTR")
    evaluate_parser.add_argument(
        "--label",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="opaque label recorded on the results and cached traces, e.g. agent=claude "
        "(repeatable). Also exported to the --agent hook as CLEW_LABEL_<KEY>",
    )
    evaluate_parser.add_argument(
        "--model", help="shorthand for --label model=NAME (the AI model that produced the results)"
    )


def _add_evaluate_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``evaluate`` subcommand."""
    evaluate_parser = sub.add_parser(
        "evaluate", add_help=False, help="score local Gherkin request fixtures"
    )
    evaluate_parser.add_argument("cases", type=Path)
    evaluate_parser.add_argument("directory", type=Path)
    evaluate_parser.add_argument("--index", type=Path, required=True)
    evaluate_parser.add_argument("--config", type=Path)
    evaluate_parser.add_argument("--repeats", type=int, default=1)
    evaluate_parser.add_argument("--tag", help="date, release version, or text label")
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.evaluation import Guidance

    variants = evaluate_parser.add_mutually_exclusive_group()
    variants.add_argument("--levels", nargs="+", type=int, default=[1])
    variants.add_argument("--guidance", nargs="+", choices=[mode.value for mode in Guidance])
    evaluate_parser.add_argument("--case", action="append", help="exact case name (repeatable)")
    evaluate_parser.add_argument("--min-route-score", type=float)
    _add_hook_options(evaluate_parser)
    evaluate_parser.add_argument("--output", type=Path, required=True)
    evaluate_parser.add_argument("--chart", type=Path, help="chart file (needs the 'ci' extra)")


def _add_bench_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``bench`` subcommand."""
    bench_parser = sub.add_parser(
        "bench",
        add_help=False,
        help="measure the speed and quality of an itemizer and/or judge plugin",
    )
    bench_parser.add_argument("cases", type=Path)
    bench_parser.add_argument("directory", type=Path)
    bench_parser.add_argument("--index", type=Path, required=True)
    bench_parser.add_argument("--config", type=Path)
    bench_parser.add_argument("--repeats", type=int, default=3)
    bench_parser.add_argument(
        "--itemizer", metavar="MODULE:ATTR", help="an Itemizer, or a function returning one"
    )
    bench_parser.add_argument(
        "--judge", metavar="MODULE:ATTR", help="a Judge, or a function returning one"
    )
    bench_parser.add_argument("--output", type=Path, required=True)


def _add_grade_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``grade`` subcommand."""
    grade_parser = sub.add_parser(
        "grade", add_help=False, help="grade saved evaluation runs without an agent"
    )
    grade_parser.add_argument("cases", type=Path)
    grade_parser.add_argument("results", type=Path)
    grade_parser.add_argument("--min-route-score", type=float, required=True)
    grade_parser.add_argument("--route-judge", metavar="MODULE:ATTR")
    grade_parser.add_argument("--output", type=Path, required=True)


def _add_sweep_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``sweep`` subcommand."""
    sweep_parser = sub.add_parser(
        "sweep", add_help=False, help="recombine previously cached ranking traces"
    )
    sweep_parser.add_argument("results", type=Path)
    sweep_parser.add_argument("configs", nargs="*", type=Path, help="ranking config files")
    sweep_parser.add_argument(
        "--grid",
        type=float,
        metavar="STEP",
        help="also sweep the weight grid with this step (e.g. 0.25); the base config is included",
    )
    sweep_parser.add_argument(
        "--factors",
        nargs="+",
        metavar="FACTOR",
        help="weight factors varied by --grid (default: keyword meaning ui followed)",
    )
    sweep_parser.add_argument(
        "--effects", type=Path, help="also write one-factor accuracy changes at the grid interval"
    )
    sweep_parser.add_argument("--base", type=Path, help="base ranking config for --grid")
    sweep_parser.add_argument("--output", type=Path, required=True)
    sweep_parser.add_argument("--chart", type=Path, help="chart file (needs the 'ci' extra)")


def _add_plot_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``plot`` subcommand."""
    plot_parser = sub.add_parser(
        "plot", add_help=False, help="plot evaluation results or a weight sweep"
    )
    plot_parser.add_argument("results", type=Path, nargs="*")
    plot_parser.add_argument(
        "--tagged", action="append", nargs=2, metavar=("TAG", "REPORT"),
        help="include a saved attempt report under TAG without changing the source (repeatable)",
    )
    plot_parser.add_argument("--case")
    plot_parser.add_argument(
        "--agentic", action="store_true", help="write the agentic HTML dashboard"
    )
    plot_parser.add_argument("--output", type=Path, required=True)


def _add_thresholds_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``thresholds`` subcommand."""
    thresholds_parser = sub.add_parser(
        "thresholds",
        add_help=False,
        help="test ranking settings, models and prompts against labelled requests",
    )
    thresholds_parser.add_argument("test", type=Path, help="YAML test file")
    thresholds_parser.add_argument("--output", type=Path, required=True)
    thresholds_parser.add_argument(
        "--only",
        nargs="+",
        action="extend",
        default=[],
        metavar="PART",
        help="run only these parts: compare, candidates, or the name of a swept setting",
    )
    thresholds_parser.add_argument(
        "--live", action="store_true", help="ask the host's AI for replies that are not saved yet"
    )
    thresholds_parser.add_argument(
        "--max-calls", type=int, default=200, help="most new AI questions with --live"
    )
    thresholds_parser.add_argument(
        "--sessions", type=int, default=8, help="AI sessions open at once with --live"
    )
    thresholds_parser.add_argument("--jobs", type=int, help="scoring processes")


# wanna-split: ignore[WS201]  # already a short linear list of sub-parser builders
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clew", description="clewkit command line tools.", add_help=False
    )
    parser.add_argument("--version", action="version", version=f"clew {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("storage", add_help=False, help="inspect plans or use a storage provider")

    _add_compare_parser(sub)
    _add_lint_parser(sub)
    _add_refine_parser(sub)
    _add_audit_duplicates_parser(sub)
    _add_index_parser(sub)
    _add_evaluate_parser(sub)
    _add_bench_parser(sub)
    _add_grade_parser(sub)
    _add_sweep_parser(sub)
    _add_plot_parser(sub)
    _add_thresholds_parser(sub)

    _add_help_options(parser)

    return parser


def _run_evaluation(args: argparse.Namespace) -> list[Result]:
    """Run the requested cases and save their results."""
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.config import RankingConfig
    from clew.evaluation import (
        Agent,
        GapJudge,
        evaluate,
        load_cases,
        write_json,
    )
    from clew.planning import Planner

    label = _parse_labels(args.label, args.model)

    for key, value in label.items():
        os.environ[f"CLEW_LABEL_{key.upper()}"] = value

    config = RankingConfig.load(args.config) if args.config else None
    planner = Planner.from_paths(args.directory, args.index, config=config)
    agent = cast(Agent, _load_hook(args.agent)) if args.agent else None
    gap_judge = cast(GapJudge, _load_hook(args.gap_judge)) if args.gap_judge else None
    cases = load_cases(args.cases)

    if args.case:
        if unknown := set(args.case).difference(case.name for case in cases):
            raise ValueError(f"unknown evaluation case: {', '.join(sorted(unknown))}")

        cases = [case for case in cases if case.name in args.case]

    report = evaluate(
        cases,
        planner,
        repeats=args.repeats,
        levels=args.levels,
        guidance=args.guidance,
        min_route_score=args.min_route_score,
        agent=agent,
        gap_judge=gap_judge,
        label=label,
        tag=args.tag,
    )
    write_json(args.output, report)

    return report


def _plot_chart(results: Path, chart: Path) -> None:
    """Draw saved results, if the plotting extra is installed."""
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.plotting import try_plot

    try_plot(results, chart)


def _evaluate(args: argparse.Namespace) -> int:
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.evaluation import RouteJudge, review_routes, write_json

    report = _run_evaluation(args)

    if args.route_judge:
        review_routes(report, cast(RouteJudge, _load_hook(args.route_judge)))
        write_json(args.output, report)

    if args.chart:
        _plot_chart(args.output, args.chart)

    return int(any(
        "error" in row or ("grade" in row and not row["grade"]["passed"]) for row in report
    ))


def _grade(args: argparse.Namespace) -> int:

    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.evaluation import RouteJudge, load_cases, review_routes, write_json
    from clew.run_scoring import grade_run
    from clew.turn_scoring import assess, thaw_end

    cases = {case.name: case for case in load_cases(args.cases)}
    rows = _read_results(args.results)

    for row in rows:
        reference = row.get("reference")

        if reference is None:
            case = cases[row["case"]]
            expected, actual, end = case.expected, case.graded_path(row["actual"]), case.end
        else:
            expected = tuple(row["expected"])
            actual = [ref for ref in row["actual"] if not reference["reject"] or ref != "GAP"]
            end = thaw_end(reference["end"]) if reference["end"] else None

        row["grade"] = grade_run(
            expected,
            actual,
            row.get("record"),
            threshold=args.min_route_score,
            expected_end=end,
            allowed_widgets=row.get("allowed_widgets", ()),
        )

        if "record" in row and "reference" in row:
            row["assessment"] = assess(
                row["record"], row["reference"]["steps"], expected,
                actual, end, row.get("allowed_widgets", ()),
            )

    write_json(args.output, rows)

    if args.route_judge:
        review_routes(rows, cast(RouteJudge, _load_hook(args.route_judge)))
        write_json(args.output, rows)

    return int(any("error" in row or not row["grade"]["passed"] for row in rows))


def _label_pairs(pairs: Sequence[str]) -> dict[str, str]:
    """Split each ``--label KEY=VALUE`` at its first ``=``."""
    label: dict[str, str] = {}

    for pair in pairs:
        key, sep, value = pair.partition("=")

        if not sep or not key:
            raise ValueError(f"--label must be KEY=VALUE, got {pair!r}")

        label[key] = value

    return label


def _parse_labels(pairs: Sequence[str], model: str | None) -> dict[str, str]:
    label = _label_pairs(pairs)

    if model:
        label["model"] = model

    return label


def _bench(args: argparse.Namespace) -> int:
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.bench import bench, markdown
    from clew.config import RankingConfig
    from clew.evaluation import load_cases, write_json
    from clew.planning import Planner
    from clew.plugins import Itemizer, Judge

    if not (args.itemizer or args.judge):
        raise ValueError("give --itemizer, --judge, or both")

    config = RankingConfig.load(args.config) if args.config else RankingConfig()

    def make(cfg: RankingConfig, itemizer: Itemizer | None, judge: Judge | None) -> Planner:
        return Planner.from_paths(
            args.directory, args.index, config=cfg, itemizer=itemizer, judge=judge
        )

    def plugin(spec: str) -> object:
        hook = _load_hook(spec)

        if hasattr(hook, "itemize") or hasattr(hook, "judge"):
            return hook

        return cast("Callable[[], object]", hook)()

    report = bench(
        load_cases(args.cases),
        make,
        itemizer=cast("Itemizer", plugin(args.itemizer)) if args.itemizer else None,
        judge=cast("Judge", plugin(args.judge)) if args.judge else None,
        repeats=args.repeats,
        config=config,
    )
    write_json(args.output, report)
    print(markdown(report))

    return 0


def _load_hook(spec: str) -> object:
    module, sep, member = spec.partition(":")

    if not sep:
        raise ValueError(f"hook {spec!r} must be MODULE:ATTR")

    return getattr(importlib.import_module(module), member)


def _check_sweep_options(args: argparse.Namespace) -> None:
    """Reject sweep options that need each other or that select nothing."""
    if not args.configs and args.grid is None:
        raise ValueError("give ranking config files, --grid STEP, or both")

    if args.effects and args.grid is None:
        raise ValueError("--effects requires --grid")

    if args.grid is None and (args.factors or args.base):
        raise ValueError("--factors and --base only apply with --grid")


def _write_sweep(args: argparse.Namespace) -> None:
    """Check the sweep options, then save the sweep and any requested factor effects."""
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.config import RankingConfig, weight_grid
    from clew.evaluation import factor_effects, sweep, write_json

    _check_sweep_options(args)

    report = _read_results(args.results)
    configs = [RankingConfig.load(path) for path in args.configs]

    if args.grid is not None:
        base = RankingConfig.load(args.base) if args.base else RankingConfig()
        configs = list(dict.fromkeys([base, *configs, *weight_grid(base, args.factors, args.grid)]))

        if args.effects:
            write_json(args.effects, factor_effects(report, base, args.factors, args.grid))

    write_json(args.output, sweep(report, configs))


def _sweep(args: argparse.Namespace) -> int:

    _write_sweep(args)

    if args.chart:
        _plot_chart(args.output, args.chart)

    return 0


def _thresholds(args: argparse.Namespace) -> int:
    """0: the limits hold. 1: they do not. 2: the test could not run."""
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.thresholds import ThresholdTest, run_thresholds

    if min(args.max_calls, args.sessions, args.jobs or 1) < 1:
        raise ValueError("--max-calls, --sessions and --jobs must be positive")

    try:
        report = run_thresholds(
            ThresholdTest.load(args.test), args.output, only=args.only, live=args.live,
            max_calls=args.max_calls, sessions=args.sessions, jobs=args.jobs,
        )
    except RuntimeError as error:
        print(f"clew thresholds: {error}", file=sys.stderr)

        return 2

    print((args.output / "thresholds.md").read_text(encoding="utf-8"))

    return int(bool(report.problems))


def _plot(args: argparse.Namespace) -> int:
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.plotting import plot

    paths = args.results
    tagged = args.tagged or []

    if not paths and not tagged:
        raise ValueError("supply at least one report or --tagged TAG REPORT")

    html = args.output.suffix.lower() == ".html"

    if args.agentic and not html:
        raise ValueError("--agentic requires an .html output")

    if not html and len(paths) == 1 and not tagged:
        plot(paths[0], args.output, case=args.case)

        return 0

    rows = [row for path in paths for row in _read_results(path)]

    for tag, path in tagged:
        if not tag.strip():
            raise ValueError("run tag cannot be blank")

        for row in _read_results(Path(path)):
            rows.append({**row, "label": {**row.get("label", {}), "tag": tag}})

    if any(not {"case", "expected", "actual"} <= row.keys() for row in rows):
        raise ValueError("combined reports must contain evaluation attempts")

    selected = [row for row in rows if args.case is None or row["case"] == args.case]

    if not selected:
        raise ValueError("no matching evaluation attempts")

    if args.agentic:
        # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
        from clew.agentic_report import write_agentic_html

        write_agentic_html(args.output, selected)
    elif html:
        # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
        from clew.matrix import write_matrix_html

        write_matrix_html(args.output, selected)
    else:
        plot(selected, args.output)

    return 0


def _index(args: argparse.Namespace) -> int:
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew._nearest import prepare
    from clew.config import RankingConfig
    from clew.index import Embedder, ExampleVectors, IndexFormatError, SearchIndex
    from clew.loader import ScenarioError, load_library
    from clew.visibility import Feature, visible_to

    try:
        config = RankingConfig.load(args.config) if args.config else RankingConfig()
        vocabulary = _load_vocabulary(args.vocabulary) if args.vocabulary else None
        library = visible_to(load_library(args.directory, vocabulary=vocabulary), Feature.SEARCH)
    except ScenarioError as exc:
        print(f"clew index: scenarios don't load, run 'clew lint':\n{exc}", file=sys.stderr)

        return 1
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        print(f"clew index: {exc}", file=sys.stderr)

        return 2

    if not library:
        print(f"clew index: no scenarios visible to search in {args.directory}", file=sys.stderr)

        return 1

    embedder = None

    if args.model and not args.no_embeddings:
        embedder = Embedder(
            args.model, cache_dir=args.model_cache_dir, download=args.download
        )

        if not embedder.available:
            print(
                f"clew index: model {args.model} is unavailable ({embedder.failure}). Leave out "
                "--model for an index that needs no model, or add --download on a computer "
                "with internet access.",
                file=sys.stderr,
            )

            return 2

    examples = None

    if config.example_model:
        examples = ExampleVectors(Embedder(
            config.example_model, cache_dir=args.model_cache_dir or config.model_cache_dir,
            download=args.download,
        ))

        if not prepare(library, config, examples):
            print(
                f"clew index: example_model {config.example_model} is unavailable "
                f"({examples.embedder.failure}). Leave out --config for an index that needs no "
                "model, or add --download on a computer with internet access.",
                file=sys.stderr,
            )

            return 2

    index = SearchIndex.build(library, embedder=embedder, examples=examples)

    try:
        path = index.save(args.output)
    except (OSError, IndexFormatError) as exc:
        print(f"clew index: {exc}", file=sys.stderr)

        return 2

    model = index.model_name or "none (keyword only)"

    if index.model_name:
        print(
            f"clew index: every computer that uses this index needs the files of {model}. "
            "Without them, meaning search is off.",
            file=sys.stderr,
        )

    if config.example_model:
        print(
            f"clew index: Korean requests use {config.example_model} on computers that have its "
            "files. On others, they are matched without a model.",
            file=sys.stderr,
        )

    print(
        f"{len(library)} scenario(s), {len(index.docs)} doc(s), model {model} -> {path}",
        file=sys.stderr,
    )

    return 0


def _load_vocabulary(spec: str) -> Vocabulary:
    module_name, _, attr = spec.partition(":")

    if not module_name or not attr:
        raise ValueError(f"--vocabulary must be MODULE:ATTR, got {spec!r}")

    value = getattr(importlib.import_module(module_name), attr)
    vocab = value() if callable(value) and not isinstance(value, Vocabulary) else value

    if not isinstance(vocab, Vocabulary):
        raise ValueError(f"{spec} is not a Vocabulary")

    return vocab


def _lint_paths(
    args: argparse.Namespace, catalog: Catalog | None, vocabulary: Vocabulary | None
) -> tuple[int, int]:
    """Lint every path, print its findings and return the scenario and error counts."""
    checked = errors = 0

    for path in args.paths:
        report = lint(
            path, catalog, vocabulary=vocabulary, root=args.root,
            import_paths=args.import_path, require_version=not args.allow_legacy,
            strict=args.strict,
        )
        checked += report.scenario_count
        errors += len(report.diagnostics)

        for diagnostic in report.diagnostics:
            print(diagnostic)

        for diagnostic in report.warnings:
            print(diagnostic, file=sys.stderr)

    return checked, errors


def _lint(args: argparse.Namespace) -> int:
    try:
        catalog = Catalog.load(args.catalog) if args.catalog else None
        vocabulary = _load_vocabulary(args.vocabulary) if args.vocabulary else None
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        print(f"clew lint: {exc}", file=sys.stderr)

        return 2

    checked, errors = _lint_paths(args, catalog, vocabulary)

    summary = f"{checked} scenario(s), {errors} error(s)"

    if catalog is None:
        summary += " (widget ids not checked: no --catalog)"

    print(summary, file=sys.stderr)

    return int(errors > 0)


def _compare(args: argparse.Namespace) -> int:
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.comparison import changes
    from clew.loader import ScenarioError, load_library

    vocabulary = _load_vocabulary(args.vocabulary) if args.vocabulary else None

    for directory in (args.before, args.after):
        if not directory.is_dir():
            raise ValueError(f"expected a scenario directory: {directory}")

    try:
        before = load_library(args.before, vocabulary=vocabulary)
        after = load_library(args.after, vocabulary=vocabulary)
    except ScenarioError as exc:
        raise ValueError(str(exc)) from exc

    report = changes(before, after)
    print(json.dumps(report, indent=2, sort_keys=True))

    return int(bool(report))


def _audit_scopes(paths: list[Path]) -> dict[Path, str]:
    """Resolve each path and say what an audit of it covers."""
    scopes: dict[Path, str] = {}

    for raw in paths:
        path = raw.resolve()

        if path.is_dir():
            scopes[path] = "directory, recursive"
        elif path.is_file() and path.name.endswith((".feature", ".layout.yaml")):
            scopes[path] = "scenario"
        else:
            raise ValueError(f"expected a directory, .feature or .layout.yaml file: {raw}")

    return scopes


# wanna-split: ignore[WS208] # one line per scope is part of the prompt
def _print_audit_prompt(scopes: dict[Path, str]) -> None:
    """Print the review instructions, naming each scope to audit."""
    print("Audit ClewKit scenarios for equivalent steps or chunks with different wording.")
    print("\nReview these scopes together. Paths are JSON strings:")

    for path, kind in scopes.items():
        print(f"- {json.dumps(path.as_posix(), ensure_ascii=False)} ({kind})")

    print("""
Read each scenario's .feature and matching .layout.yaml together. Either file
in the scope includes its scenario pair. Read the project's fact vocabulary
where needed to determine what Given and Then lines mean.

Compare requirements, actions, results, look targets, action targets, widget
changes, placement hints, and execution rules. Preserve # repeatable: false,
# repeat-message:, # repeat-confirm: and # repeat-confirm-tip: with their step. Different repeat
policies or consequences require review. Flag unprotected third-party writes,
asynchronous submissions and subprocesses that could duplicate work. A
read-only check or wait is different from the action that starts a job.
Report missing protection without changing policy in this wording audit.
For chunks, also check step order and which steps refer to the same slot.
Different slot names can describe the same role. Preserve their original names,
relationships and Examples values when editing.

Where the only difference is wording, edit the scoped .feature files to reuse
existing wording for equivalent action and look lines. Keep each step's tips.
If a tip reveals a meaningful difference in behavior, leave the case for review.
Keep anchors, step order, slot bindings, parsed facts, chunk
membership and layout files intact. Leave ambiguous or meaningfully different
cases unchanged and report why.

Review the diff, run the project's scenario validation for the affected files,
and report the edited locations and any unresolved cases.""")


def _audit_duplicates(args: argparse.Namespace) -> int:
    scopes = _audit_scopes(args.paths)

    _print_audit_prompt(scopes)

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``clew`` command line and return its exit status."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            # A Windows console may be unable to print the text of a scenario, such as Korean.
            stream.reconfigure(errors="backslashreplace")

    arguments = sys.argv[1:] if argv is None else argv

    if arguments and arguments[0] == "storage":
        # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
        from clew.storage_cli import storage_main

        return storage_main(arguments[1:])

    parser = _build_parser()
    args = parser.parse_args(argv)

    with span(f"clew.cli.{args.command}", clew_cli_command=args.command):
        return _dispatch(parser, args)


def _refine(args: argparse.Namespace) -> int:
    # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
    from clew.refinement import Refinement

    refinement = Refinement.from_config(args.config)

    if args.operation == "tutor":
        report = refinement.tutor()
    elif args.operation == "start":
        report = refinement.start(tag=args.tag)
    elif args.operation == "iterate":
        with span("clew.refinement.read_edits", clew_path=str(args.edits)):
            edits = json.loads(args.edits.read_text(encoding="utf-8"))

            if not isinstance(edits, dict):
                raise ValueError("expected a JSON map of scenario edits")

        report = refinement.iterate(args.parent, edits, tag=args.tag)
    elif args.operation == "report":
        report = refinement.report(args.run_id)
    elif args.operation == "compare":
        selections = [(run, None) for run in args.runs]

        if args.before_tag is not None or args.after_tag is not None:
            if len(selections) != 2 or args.tagged:
                raise ValueError("tag overrides require exactly two positional runs")

            selections = list(zip(args.runs, (args.before_tag, args.after_tag), strict=True))

        selections.extend((run, tag) for tag, run in args.tagged or [])
        report = refinement.compare(selections)
    elif args.operation == "apply":
        report = refinement.apply(args.run_id)
    else:
        report = refinement.run_loop(args.iterations, tag_prefix=args.tag_prefix)

    print(json.dumps(report, ensure_ascii=True, indent=2))

    return int(bool(report.get("diagnostics")))


def _dispatch(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.command == "lint":
        return _lint(args)

    if args.command == "index":
        return _index(args)

    local_commands: dict[str, Callable[[argparse.Namespace], int]] = {
        "audit-duplicates": _audit_duplicates,
        "compare": _compare,
        "evaluate": _evaluate,
        "bench": _bench,
        "grade": _grade,
        "sweep": _sweep,
        "plot": _plot,
        "thresholds": _thresholds,
        "refine": _refine,
    }

    if command := local_commands.get(args.command):
        # NOTE: each subcommand imports only what it runs, which keeps `clew` startup fast.
        from clew.index import IndexFormatError

        try:
            return command(args)
        except (
            OSError, ValueError, ImportError, KeyError, AttributeError, IndexFormatError
        ) as exc:
            print(f"clew {args.command}: {exc}", file=sys.stderr)

            return 2

    parser.print_help()

    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
