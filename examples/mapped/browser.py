"""Local MCP shot browser with observable writes for the driver tutorial."""

from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

app: MCPServer[None] = MCPServer(name="shot-browser", log_level="WARNING")
selected = Path("selected.txt")
pins = Path("pinned")


@app.tool(description="Read the shot browser state.")
def get_ui_state() -> dict[str, object]:
    """Read back the actual selection and any active lock."""
    return {
        "visible": ["shot_list"],
        "collapsed": [],
        "pins": [{"target": "shot_list", "scope": "all"}] if pins.exists() else [],
        "selectedShot": selected.read_text().strip() if selected.exists() else None,
    }


@app.tool(description="Select a shot in the open shot list.")
def select_shot(
    shot_id: Annotated[str, Field(description="Shot ID to select in the browser.")],
) -> dict[str, bool]:
    """Select an existing, unlocked shot.

    Args:
        shot_id: The ID of the shot to select.
    """
    if pins.exists() or shot_id not in ("sh0040", "sh0050"):
        raise ValueError("Pinned list or unknown shot")
    selected.write_text(shot_id)
    return {"accepted": True}


if __name__ == "__main__":
    app.run("stdio")
