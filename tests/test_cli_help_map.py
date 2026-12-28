import argparse

import pytest

from clew.cli import _add_help_options, main


def test_root_help_map_lists_all_commands(capsys: pytest.CaptureFixture[str]) -> None:  # colint: ignore[API-002]  # noqa: E501 - pytest supplies fixtures by name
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


def test_help_map_shows_only_the_selected_subtree(capsys: pytest.CaptureFixture[str]) -> None:  # colint: ignore[API-002]  # noqa: E501 - pytest supplies fixtures by name
    """Restrict nested help to the selected command tree."""
    parser = argparse.ArgumentParser(prog="clew", add_help=False)
    commands = parser.add_subparsers()
    group = commands.add_parser("group", help="group commands", add_help=False)
    commands.add_parser("sibling", add_help=False)
    children = group.add_subparsers(required=True)
    child = children.add_parser("child", help="a child command", add_help=False)
    child.add_argument("path")
    _add_help_options(parser)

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
def test_short_flags_are_rejected(  # colint: ignore[API-002] - pytest supplies fixtures by name
    args: list[str], flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject unsupported short options instead of guessing their meaning."""
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert 2 == exc.value.code
    assert f"unrecognized arguments: {flag}" in capsys.readouterr().err


@pytest.mark.parametrize("command", [[], ["index"]])
def test_long_help_flag(command: list[str], capsys: pytest.CaptureFixture[str]) -> None:  # colint: ignore[API-002]  # noqa: E501 - pytest supplies fixtures by name
    """Expose command help through the long option."""
    with pytest.raises(SystemExit) as exc:
        main([*command, "--help"])
    assert 0 == exc.value.code
    assert "--help-map" in capsys.readouterr().out
