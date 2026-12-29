"""Exercise the external-save reference host over its loopback HTTP API."""

import http.client
import importlib.util
import json
import re
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from checks import record

HOST_PATH = Path(__file__).resolve().parents[1] / "examples" / "external_save" / "host.py"
HOST_SPEC = importlib.util.spec_from_file_location("external_save_demo_host", HOST_PATH)
assert HOST_SPEC is not None and HOST_SPEC.loader is not None
HOST = importlib.util.module_from_spec(HOST_SPEC)
HOST_SPEC.loader.exec_module(HOST)
Workflow, make_server = HOST.Workflow, HOST.make_server


class ExternalSaveHostTest(TestCase):
    """Test the external save example's workflow and web server."""

    def test_two_workflows_share_readiness_and_execution_ownership(self) -> None:
        """Share external readiness while reserving execution for the focused workflow."""
        with TemporaryDirectory() as temporary:
            chair = Workflow(Path(temporary), {})
            table = Workflow(Path(temporary), {}, chair.waits)
            chair.start("chair")
            chair.save_fake("model")
            table.start("table")
            table.save_fake("model")
            table.refresh(peers=(chair,))
            self.assertEqual(chair.status()["phase"], "offered")
            self.assertEqual(table.status()["phase"], "offered")
            self.assertFalse(chair.status()["can_continue"])
            self.assertTrue(table.status()["can_continue"])
            self.assertIsNotNone(chair.readiness)
            chair.continue_plan(chair.readiness)
            self.assertEqual(chair.actions, ["navigate", "blender"])
            self.assertIsNotNone(table.readiness)
            table.continue_plan(table.readiness)
            self.assertEqual(table.actions, ["navigate", "blender", "photoshop"])
            chair.waits.focus("chair")
            chair.refresh(auto=True, peers=(table,))
            self.assertEqual(chair.actions, ["navigate", "blender", "photoshop"])

    def test_http_workflow(self) -> None:
        """Deliver save notifications over HTTP by button, polling and streaming."""
        for mode in ("button", "poll", "sse"):
            with self.subTest(mode=mode), TemporaryDirectory() as temporary:
                workflow = Workflow(Path(temporary), {})

                with make_server(workflow) as server:
                    thread = threading.Thread(target=server.serve_forever)
                    thread.start()

                    try:
                        self.check_workflow(server.server_port, mode)
                    finally:
                        server.shutdown()
                        thread.join()

                with closing(sqlite3.connect(workflow.root / "assets.sqlite3")) as db:
                    rows = db.execute("SELECT asset, model, texture FROM versions").fetchall()

                expected = ("chair", str(workflow.path("model")), str(workflow.path("texture")))
                self.assertEqual(rows, [expected])

    def check_workflow(self, port: int, mode: str) -> None:
        """Drive the example's HTTP API through one workflow in ``mode``."""
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as client:
            client.request("GET", "/")
            page = client.getresponse().read().decode()
            token = re.search(r'"X-Workflow-Token": "([^"]+)"', page)
            self.assertIsNotNone(token)
            assert token is not None

            def post(path: str) -> dict[str, object]:
                client.request("POST", path, headers={"X-Workflow-Token": token[1]})
                response = client.getresponse()
                body = response.read()
                self.assertEqual(response.status, 200, body)

                return record(json.loads(body))

            self.assertEqual(post("/refresh")["phase"], "idle")
            self.assertEqual(post("/continue")["phase"], "idle")
            started = post("/start?asset=chair")
            self.assertEqual(started["actions"], ["navigate", "blender"])
            self.assertEqual(started["phase"], "waiting")
            path = Path(str(started["model"]))
            old = path.parent.parent / "older-edit" / path.name
            old.parent.mkdir()
            old.write_text("old model", encoding="utf-8")
            self.assertEqual(post("/refresh?auto=true")["phase"], "waiting")

            if mode == "button":
                self.assertTrue(started["can_skip_wait"])
                skipped = post("/skip")
                self.assertEqual(skipped["phase"], "waiting")
                self.assertFalse(skipped["can_skip_wait"])
                self.assertEqual(skipped["actions"], started["actions"])

            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as events:
                if mode == "sse":
                    events.request("GET", "/events")
                    stream = events.getresponse()
                    self.assertEqual(stream.getheader("Content-Type"), "text/event-stream")
                    self.assertEqual(stream.readline(), b"event: save\n")
                    self.assertEqual(stream.readline(), b"data: refresh\n")
                    self.assertEqual(stream.readline(), b"\n")

                for kind in ("model", "texture"):
                    saved = post(f"/save?kind={kind}")
                    self.assertEqual(saved["phase"], "waiting")

                    if mode == "sse":
                        self.assertEqual(stream.readline(), b"event: save\n")
                        self.assertEqual(stream.readline(), b"data: refresh\n")
                        self.assertEqual(stream.readline(), b"\n")

                    refreshed = post(f"/refresh?auto={str(mode != 'button').lower()}")

                    if mode == "button":
                        self.assertEqual(refreshed["phase"], "offered")

                        if kind == "model":
                            path.unlink()
                            self.assertEqual(post("/continue")["phase"], "waiting")
                            post("/save?kind=model")
                            refreshed = post("/continue")
                        else:
                            path.unlink()
                            blocked = post("/continue")
                            self.assertEqual(blocked["phase"], "waiting")
                            actions = blocked["actions"]
                            assert isinstance(actions, list)
                            self.assertNotIn("register", actions)
                            post("/save?kind=model")
                            refreshed = post("/continue")

                self.assertEqual(refreshed["phase"], "done")
                self.assertEqual(
                    refreshed["actions"], ["navigate", "blender", "photoshop", "register"]
                )
                self.assertEqual(post("/refresh?auto=true"), refreshed)
