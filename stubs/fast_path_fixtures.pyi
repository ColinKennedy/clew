"""Types for the fixture adapter supplied by the optional host checkout."""

from pathlib import Path
from typing import TypedDict

from latency import UI, A2UIHost, ChatRuntime, Shell
from PySide6.QtWidgets import QApplication

from clew.evaluation import Case
from clew.plugins import Driver
from clew.ranking import Library
from clew.run_scoring import RunState

HERE: Path
SCENARIOS: Path

class _Job(TypedDict):
    target: str
    will_pass: bool

class Snapshot(TypedDict):
    state: RunState
    playing: bool
    notes: list[str]
    jobs: list[_Job]

def study_library() -> Library: ...
def study_cases(path: Path) -> list[Case]: ...
def make_screen(app: QApplication, case: Case) -> tuple[Shell, A2UIHost, ChatRuntime]: ...
def snapshot(ui: UI, driver: Driver) -> Snapshot: ...
