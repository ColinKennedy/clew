"""Exercise the same picker functions directly or as local MCP tools."""

from __future__ import annotations

import sys
from collections.abc import Callable
from importlib import import_module
from pathlib import Path

from mcp.server import MCPServer

Read = Callable[[], dict[str, object]]
Select = Callable[[str], dict[str, bool]]


def project_picker(host: Path) -> tuple[Read, Select]:
    """Use the optional host's actual project list and selection checks, offscreen."""
    sys.path.insert(0, str(host / "src"))
    qt = import_module("PySide6.QtWidgets")
    app = qt.QApplication([])
    registry = import_module("qmltest.widgets.catalog").widget_registry()
    shell = import_module("qmltest.shell").Shell(registry=registry)
    data = import_module("qmltest.data").DataService()
    clock = import_module("qmltest.data.clock").FakeClock()
    ui = import_module("qmltest.widgets.controller").UiController(shell, data, clock)
    shell.show()

    def read() -> dict[str, object]:
        app.processEvents()
        state = ui.observe()
        return {
            "visible": state["visible"],
            "collapsed": state["collapsed"],
            "pins": state["pins"],
            "selectedProject": state["selection"].get("project"),
        }

    def select(key: str) -> dict[str, bool]:
        ui.action(f"project_picker/item[{key}]")
        return {"accepted": True}

    return read, select


if __name__ == "__main__":
    # Async handlers run on the main thread, as required by Qt.
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_QUICK_BACKEND"] = "software"
    read, select = project_picker(Path(sys.argv[1]))
    server: MCPServer[None] = MCPServer(name="projects", log_level="WARNING")

    @server.tool()
    async def get_ui_state() -> dict[str, object]:
        """Read the selected project and panel locks."""
        return read()

    @server.tool()
    async def select_project(project_id: str) -> dict[str, bool]:
        """Select an existing project by ID."""
        return select(project_id)

    server.run("stdio")
