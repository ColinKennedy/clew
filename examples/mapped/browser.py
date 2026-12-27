"""Local MCP file picker with observable writes for the driver tutorial."""

from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

app: MCPServer[None] = MCPServer(name="file-browser", log_level="WARNING")
selected = Path("selected.txt")
pins = Path("pinned")


@app.tool(description="Read the file picker state.")
def get_ui_state() -> dict[str, object]:
    """Read back the actual selection and any active lock."""
    return {
        "visible": ["file_list"],
        "collapsed": [],
        "pins": [{"target": "file_list", "scope": "all"}] if pins.exists() else [],
        "selectedFile": selected.read_text().strip() if selected.exists() else None,
    }


@app.tool(description="Select a file in the open file list.")
def select_file(
    file_id: Annotated[str, Field(description="File ID to select in the browser.")],
) -> dict[str, bool]:
    """Select an existing, unlocked file.

    Args:
        file_id: The ID of the file to select.
    """
    if pins.exists() or file_id not in ("doc040", "doc050"):
        raise ValueError("Pinned list or unknown file")
    selected.write_text(file_id)
    return {"accepted": True}


if __name__ == "__main__":
    app.run("stdio")
