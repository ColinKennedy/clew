"""A file picker shared by the ACP and MCP tests."""

from pathlib import Path

from clew import ObservedState, Planner, PlanTools, PlanTracker, SearchIndex, load_library
from clew.session import Session
from fakes import FakeDriver, FakeGapFiller

SCENARIOS = Path(__file__).parent / "fixtures" / "file_picker"
REQUEST = "open file in the file list"


def file_tools() -> PlanTools:
    """Start a file picker that waits for approval before selecting a file."""
    library = load_library(SCENARIOS)
    planner = Planner(library, SearchIndex.build(library))
    driver = FakeDriver(ObservedState(visible=frozenset({"file_list"})))
    tracker = PlanTracker(driver, library=planner.lib, stepwise=True)
    tools = PlanTools(Session(planner, tracker, FakeGapFiller(driver)))
    tools.configure_auto_run(0)

    return tools
