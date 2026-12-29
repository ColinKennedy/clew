"""Local reference host for a workflow spanning Blender and Photoshop."""
from __future__ import annotations

import argparse
import json
import secrets
import sqlite3
import subprocess
import threading
import time
from collections.abc import Collection
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from clew import Fact, ObservedState, Pin, Planner, SearchIndex, Step, Vocabulary, load_scenario
from clew.external_waits import ExternalWaits, WaitReadiness
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.plugins import GapFillResult
from clew.session import Session
from clew.telemetry import span
from clew.tracking import PlanStatus, PlanTracker, TrackingConfig

HERE = Path(__file__).resolve().parent


class Workflow:
    """Run the asset save workflow as its own driver and gap filler."""

    def __init__(
        self, root: Path, commands: dict[str, Path], waits: ExternalWaits | None = None
    ) -> None:
        """Load the workflow scenario from ``root``'s sibling files and build its session."""
        self.root = root
        self.commands = commands
        self.asset = ""
        self.edit = ""
        self.actions: list[str] = []
        self.facts: frozenset[Fact] = frozenset()
        self.waits = waits if waits is not None else ExternalWaits()
        self.readiness: WaitReadiness | None = None
        self.revision = 0
        vocabulary = Vocabulary()
        vocabulary.define(
            'the {kind} for asset "{asset}" and edit "{edit}" is saved',
            "saved(kind={kind}, asset={asset}, edit={edit})",
        )
        scenario = load_scenario(HERE / "workflow.feature", vocabulary=vocabulary)
        library = {"workflow": scenario}
        self.plan = Plan((), tuple(
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (), "workflow", step)
            for step in scenario.steps
        ), 0)
        self.session = Session(
            Planner(library, SearchIndex.build(library)),
            PlanTracker(self, config=TrackingConfig(async_facts=("saved",))),
            self,
        )

    def start(self, asset: str) -> None:
        """Begin a new edit of the chair or table asset."""
        if self.session.state and self.session.state.status is not PlanStatus.DONE:
            raise ValueError("Finish the current edit before starting another.")

        if asset not in {"chair", "table"}:
            raise ValueError("Choose chair or table.")

        self.asset, self.edit = asset, secrets.token_hex(8)
        self.actions.clear()
        self.facts = frozenset()
        self.readiness = None
        self.revision += 1

        with span("clew.example.create_edit", clew_asset=asset):
            self.directory.mkdir(parents=True)

        self.session.start_plan(self.plan, {"asset": self.asset, "edit": self.edit})
        self.waits.register(self.asset, self.revision, self.session)
        self.waits.focus(self.asset)

    @property
    def directory(self) -> Path:
        """Get the folder that holds the current edit's saves."""
        return self.root / self.asset / self.edit

    def path(self, kind: str) -> Path:
        """Get the save file path for the ``model`` or ``texture`` kind."""
        return self.directory / {"model": "model.blend", "texture": "texture.psd"}[kind]

    def execute(self, step: Step) -> None:
        """Run one step, launching its editor command if one is configured."""
        with span("clew.example.execute", clew_step=step.id):
            if command := self.commands.get(step.id):
                subprocess.Popen([str(command)], cwd=self.directory)

            if step.id == "register":
                with closing(sqlite3.connect(self.root / "assets.sqlite3")) as db, db:
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS versions "
                        "(edit TEXT PRIMARY KEY, asset TEXT, model TEXT, texture TEXT)"
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO versions VALUES (?, ?, ?, ?)",
                        (self.edit, self.asset, str(self.path("model")), str(self.path("texture"))),
                    )

            self.actions.append(step.id)

    def observe(self) -> ObservedState:
        """Report the asset panel and the saved facts found by the last scan."""
        return ObservedState(visible=frozenset({"assets"}), facts=self.facts)

    def fill(
        self, required: Collection[Fact], intent: str, pins: Collection[Pin]
    ) -> GapFillResult:
        """Refuse the gap, because only saving in an editor can supply the data."""
        return GapFillResult(False, detail="Supply the missing asset data and try again.")

    def signature(self) -> tuple[bool, bool]:
        """Check which of the model and texture save files exist."""
        with span("clew.example.scan_saves", clew_asset=self.asset, clew_edit=self.edit):
            return self.path("model").is_file(), self.path("texture").is_file()

    def scan_facts(self) -> None:
        """Update the saved facts from the files on disk."""
        self.facts = frozenset(
            Fact.of("saved", kind=kind, asset=self.asset, edit=self.edit)
            for kind, ready in zip(("model", "texture"), self.signature(), strict=True)
            if ready
        )

    def refresh(self, auto: bool = False, peers: tuple[Workflow, ...] = ()) -> None:
        """Rescan this plan and its peers and publish which waits are ready."""
        self.waits.set_auto_continue(self.asset, auto)
        ticket = self.waits.refresh_ticket()
        active = (self, *peers)

        for workflow in active:
            workflow.scan_facts()

        observed = ObservedState(facts=frozenset().union(*(item.facts for item in active)))
        readiness = self.waits.refresh(ticket, observed)

        for workflow in active:
            workflow.publish_readiness(readiness)

    def publish_readiness(self, readiness: tuple[WaitReadiness, ...]) -> None:
        """Keep the ready wait that belongs to this plan, if any."""
        state = self.session.state
        self.readiness = next(
            (
                item for item in readiness
                if state and item.ready and item.plan_id == self.asset
                and item.facts == state.waiting_for
            ),
            None,
        )

    def continue_plan(self, readiness: WaitReadiness) -> None:
        """Resume the plan whose wait became ready."""
        self.waits.continue_plan(readiness)
        self.readiness = None

    def skip_wait(self) -> None:
        """Move past the current wait, when skipping is allowed."""
        state = self.session.state

        if state and self.can_skip_wait():
            if state.current is None:
                raise RuntimeError("A wait can be skipped only while a step is current.")

            self.session.jump_to(state.current + 1)
            self.readiness = None

    def can_skip_wait(self) -> bool:
        """Check whether the current step is a wait with a step after it."""
        state = self.session.state

        if state is None or state.current is None:
            return False

        step = state.steps[state.current].planned.step

        return bool(
            state.status in (PlanStatus.WAITING, PlanStatus.OFFERED)
            and step and step.wait_for_result and state.current + 1 < len(state.steps)
        )

    def save_fake(self, kind: str) -> None:
        """Write a placeholder save, standing in for an editor that was not configured."""
        launch = {"model": "blender", "texture": "photoshop"}[kind]

        if launch not in self.actions or launch in self.commands:
            raise ValueError("This fake editor has not been launched.")

        with span("clew.example.save_fake", clew_kind=kind, clew_edit=self.edit):
            temporary = self.path(kind).with_suffix(".tmp")
            temporary.write_text(f"Example {kind} for {self.asset}\n", encoding="utf-8")
            temporary.replace(self.path(kind))

    def status(self) -> dict[str, object]:
        """Summarize the plan and its saves for the web page."""
        state = self.session.state
        phase = state.status.value if state else "idle"
        message = state.question.text if state and state.question else ""

        if self.readiness is not None:
            phase = "offered"
            message = "The save is ready. Continue the workflow?"

        return {
            "asset": self.asset,
            "phase": phase,
            "actions": self.actions,
            "model": str(self.path("model")) if self.edit else "",
            "texture": str(self.path("texture")) if self.edit else "",
            "question": message,
            "can_continue": bool(self.readiness and self.readiness.owns_surface),
            "can_skip_wait": self.can_skip_wait(),
            "fake_model": "blender" not in self.commands and "blender" in self.actions,
            "fake_texture": "photoshop" not in self.commands and "photoshop" in self.actions,
        }


def make_server(workflow: Workflow, port: int = 0) -> ThreadingHTTPServer:
    """Build a local HTTP server that serves the workflow page and its actions."""
    lock = threading.Lock()
    token = secrets.token_urlsafe()
    plans: dict[str, Workflow] = {}

    def peers() -> tuple[Workflow, ...]:
        return tuple(plan for plan in plans.values() if plan is not workflow)

    class Handler(BaseHTTPRequestHandler):
        def send(self, kind: str, payload: bytes, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self.path == "/":
                with span("clew.example.read_page"):
                    page = (HERE / "index.html").read_text(encoding="utf-8")

                self.send("text/html; charset=utf-8", page.replace("__TOKEN__", token).encode())
            elif self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                previous = None

                try:
                    for _ in range(120):
                        with lock:
                            current = tuple(
                                (plan.edit, plan.signature()) for plan in plans.values()
                            )

                        if previous != current:
                            self.wfile.write(b"event: save\ndata: refresh\n\n")
                            self.wfile.flush()
                            previous = current

                        time.sleep(0.25)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            nonlocal workflow

            if self.headers.get("X-Workflow-Token") != token:
                self.send_error(403)

                return

            route = urlsplit(self.path)
            query = parse_qs(route.query)

            try:
                with lock, span("clew.example.request", clew_path=route.path):
                    if route.path == "/start":
                        asset = query.get("asset", [""])[0]
                        candidate = plans.get(asset)

                        if candidate is None:
                            candidate = workflow if not plans else Workflow(
                                workflow.root, workflow.commands, workflow.waits,
                            )

                        candidate.start(asset)
                        plans[asset] = workflow = candidate
                    elif route.path == "/focus":
                        workflow = plans[query.get("asset", [""])[0]]
                        workflow.waits.focus(workflow.asset)
                        workflow.refresh(peers=peers())
                    elif route.path in {"/refresh", "/continue"}:
                        if workflow.edit:
                            workflow.refresh(
                                auto=route.path == "/refresh" and query.get("auto") == ["true"],
                                peers=peers(),
                            )

                        if route.path == "/continue" and workflow.readiness is not None:
                            workflow.continue_plan(workflow.readiness)
                    elif route.path == "/skip":
                        workflow.skip_wait()
                    elif route.path == "/save":
                        workflow.save_fake(query.get("kind", [""])[0])
                    else:
                        self.send_error(404)

                        return

                    payload = json.dumps({
                        **workflow.status(),
                        "plans": {asset: p.status()["phase"] for asset, p in plans.items()},
                    }).encode()

                self.send("application/json", payload)
            except (KeyError, ValueError, OSError) as error:
                self.send("text/plain; charset=utf-8", str(error).encode(), 400)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--blender", type=Path)
    parser.add_argument("--photoshop", type=Path)
    args = parser.parse_args()
    commands = {
        name: path.resolve()
        for name in ("blender", "photoshop")
        if (path := getattr(args, name)) is not None
    }

    with make_server(Workflow(args.workspace.resolve(), commands), args.port) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
