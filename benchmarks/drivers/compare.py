"""Compare local driver calls with the YAML driver on identical approved steps."""

from __future__ import annotations

import argparse
import json
import os
import runpy
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import yaml
from benchmarks.drivers.pickers import Read, Select, project_picker

from clew import Fact, ObservedState, SearchIndex, Step, load_library, replay
from clew.mcp_driver import mapped_session
from clew.plugins import Driver

HERE = Path(__file__).resolve().parent
DEMO = HERE.parents[1] / "examples" / "mapped"


class Direct:
    """Use the same picker and check the current selection immediately before writing."""

    def __init__(self, read: Read, select: Select, kind: str) -> None:
        self.read = read
        self.select = select
        self.kind = kind

    def observe(self) -> ObservedState:
        state = self.read()
        if state["pins"] or state["collapsed"]:
            raise ValueError("This benchmark requires an unlocked, expanded list")
        key = state["selected" + self.kind.title()]
        visible = state["visible"]
        assert isinstance(visible, list)
        assert key is None or isinstance(key, str)
        selection = {self.kind: key} if key else {}
        return ObservedState(
            visible=frozenset(visible),
            selection=selection,
            facts=frozenset({Fact.of("selected", **selection)}) if key else frozenset(),
        )

    def execute(self, step: Step) -> None:
        target = step.action_target
        assert target and target.element_address[1]
        state = self.observe()
        assert target.widget in state.visible
        if state.missing(step.results_in):
            self.select(target.element_address[1])


def prepare(host: Path | None) -> None:
    """Work on a private copy. For the host use its actual project IDs and controls."""
    shutil.copytree(DEMO / "scenarios", "scenarios")
    shutil.copyfile(DEMO / "browser.py", "browser.py")
    config = yaml.safe_load((DEMO / "driver.yaml").read_text())
    if host:
        for path in Path("scenarios").iterdir():
            text = path.read_text().replace("file", "project").replace("File", "Project")
            text = text.replace("project_list/row", "project_picker/item")
            text = text.replace("project_list", "project_picker").replace(
                "open_project.feature", "open_file.feature"
            )
            path.write_text(text.replace("doc040", "ORBIT").replace("doc050", "HALCYON"))
        config["args"] = [str(HERE / "pickers.py"), str(host)]
        config["observe"]["selection"] = {"project": "selectedProject"}
        config["actions"] = {"project_picker/item": {"tool": "select_project", "key": "project_id"}}
    Path("driver.yaml").write_text(yaml.safe_dump(config))


@contextmanager
def connect(route: str, host: Path | None) -> Iterator[Driver]:
    """Include library indexing and the first read on both sides."""
    if route == "yaml":
        with mapped_session(Path("driver.yaml")) as tools:
            yield tools.session.tracker.driver
        return
    SearchIndex.build(load_library(Path("scenarios")))
    if host:
        read, select = project_picker(host)
        driver = Direct(read, select, "project")
    else:
        app = runpy.run_path("browser.py")
        driver = Direct(app["get_ui_state"], app["select_file"], "file")
    driver.observe()
    yield driver


def measure(route: str, host: Path | None, count: int) -> None:
    """Time replay through its final state check, excluding startup and warmup."""
    prepare(host)
    scenario = load_library(Path("scenarios"))["open_file"]
    start = perf_counter_ns()
    with connect(route, host) as driver:
        setup = perf_counter_ns() - start
        times = []
        for i in range(count + 4):
            start = perf_counter_ns()
            report = replay(scenario, driver, example=i % 2)
            elapsed = perf_counter_ns() - start
            if not report.ok:
                raise RuntimeError(str(report))
            outcome = report.outcomes[0]
            assert outcome.before and outcome.after
            assert outcome.before.selection != outcome.after.selection
            if i >= 4:
                times.append(elapsed)
        print(
            json.dumps(
                dict(
                    app="projects" if host else "files",
                    route=route,
                    setup_ns=setup,
                    verified_ns=times,
                )
            ),
            flush=True,
        )


def main() -> None:
    """Alternate driver order, using a fresh interpreter per session."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path)
    parser.add_argument("--sessions", type=int, default=4)
    parser.add_argument("--count", type=int, default=25)
    parser.add_argument("--worker", choices=["yaml", "python"])
    args = parser.parse_args()
    if args.worker:
        measure(args.worker, args.host, args.count)
        return
    hosts = [None, args.host.resolve()] if args.host else [None]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
    env["PYTHONPATH"] = os.pathsep.join([str(HERE.parents[1]), str(HERE.parents[1] / "src")])
    for i in range(args.sessions):
        for host in hosts:
            for route in ["yaml", "python"] if i % 2 else ["python", "yaml"]:
                cmd = [
                    sys.executable,
                    "-m",
                    "benchmarks.drivers.compare",
                    "--worker",
                    route,
                    "--count",
                    str(args.count),
                ]
                if host:
                    cmd.extend(["--host", str(host)])
                with TemporaryDirectory() as folder:
                    run = subprocess.run(
                        cmd,
                        cwd=folder,
                        env=env,
                        check=True,
                        stdout=subprocess.PIPE,
                        text=True,
                    )
                    print(run.stdout.strip(), flush=True)


if __name__ == "__main__":
    main()
