import argparse

import pytest

from clew.cli import _add_help_options, main


# API-002: pytest passes the fixture.
def test_root_help_map_lists_all_commands(  # colint: ignore[API-002]
    capsys: pytest.CaptureFixture[str]
) -> None:
    """Include every command in the top-level help map."""
    with pytest.raises(SystemExit) as exc:
        main(["--help-map"])

    assert 0 == exc.value.code
    root, *children = capsys.readouterr().out.splitlines()
    assert "- clew [--version]  {clewkit command line tools.}" == root
    assert all(line.startswith(("    - ", "        - ")) for line in children)
    assert [
        "audit-duplicates",
        "bench",
        "compare",
        "evaluate",
        "grade",
        "index",
        "lint",
        "plot",
        "refine",
        "storage",
        "sweep",
        "thresholds",
    ] == [line.split()[1] for line in children if not line.startswith("        ")]
    assert [
        "apply", "compare", "iterate", "report", "run", "start", "tutor",
    ] == [line.split()[1] for line in children if line.startswith("        ")]


def _nested_command_parser() -> argparse.ArgumentParser:
    """Build a parser with a grouped child command beside an unrelated sibling."""
    parser = argparse.ArgumentParser(prog="clew", add_help=False)
    # wanna-split: ignore[WS201]  # this helper is already one setup step
    commands = parser.add_subparsers()
    group = commands.add_parser("group", help="group commands", add_help=False)
    commands.add_parser("sibling", add_help=False)
    children = group.add_subparsers(required=True)
    child = children.add_parser("child", help="a child command", add_help=False)
    child.add_argument("path")
    _add_help_options(parser)

    return parser


# API-002: pytest passes the fixture.
def test_help_map_shows_only_the_selected_subtree(  # colint: ignore[API-002]
    capsys: pytest.CaptureFixture[str]
) -> None:
    """Restrict nested help to the selected command tree."""
    parser = _nested_command_parser()

    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["group", "--help-map"])

    assert 0 == exc.value.code
    assert [
        "- clew group  {group commands}",
        "    - child path  {a child command}",
    ] == capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(
    ("args", "flag"),
    [
        (["-h"], "-h"),
        (["lint", "scenarios", "-h"], "-h"),
        (["index", "scenarios", "--output", "index", "-o", "other"], "-o"),
    ],
)
def test_short_flags_are_rejected(  # colint: ignore[API-002] - pytest passes the fixture
    args: list[str], flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject unsupported short options instead of guessing their meaning."""
    with pytest.raises(SystemExit) as exc:
        main(args)

    assert 2 == exc.value.code
    assert f"unrecognized arguments: {flag}" in capsys.readouterr().err


# API-002: pytest passes the fixture.
@pytest.mark.parametrize("command", [[], ["index"]])
def test_long_help_flag(  # colint: ignore[API-002]
    command: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Expose command help through the long option."""
    with pytest.raises(SystemExit) as exc:
        main([*command, "--help"])

    assert 0 == exc.value.code
    assert "--help-map" in capsys.readouterr().out
