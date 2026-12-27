"""The optional host benchmark surface used by the ClewKit experiments."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypedDict

from PySide6.QtWidgets import QApplication as QApplication

from clew.evaluation import Case
from clew.model import Step
from clew.session import Session

class Project:
    id: str
    code: str
    name: str

class Shot:
    code: str
    id: str
    project_id: str

@dataclass(frozen=True)
class Task:
    shot_id: str
    id: str
    status: str

class Version:
    id: str
    number: int
    status: str

class Note:
    id: str
    version_id: str
    body: str

class DataSnapshot:
    tasks: dict[str, Task]
    versions: dict[str, Version]
    notes: dict[str, Note]

class DataService:
    def snapshot(self) -> DataSnapshot: ...
    def projects(self) -> list[Project]: ...
    def shot(self, shot_id: str) -> Shot: ...
    def shots(self, project_id: str | None = ..., sequence_id: str | None = ...) -> list[Shot]: ...
    def task(self, task_id: str) -> Task: ...
    def tasks(self, shot_id: str | None = ..., assignee_id: str | None = ...) -> list[Task]: ...
    def version(self, version_id: str) -> Version: ...
    def versions(self, task_id: str | None = ..., shot_id: str | None = ...) -> list[Version]: ...
    def latest_shot_version(self, shot_id: str) -> Version | None: ...
    def notes(self, version_id: str) -> list[Note]: ...

class JobStatus(str):
    @property
    def finished(self) -> bool: ...

class Job:
    id: str
    target_id: str
    will_pass: bool
    status: JobStatus

class Jobs:
    def job(self, job_id: str) -> Job: ...
    def jobs(self) -> list[Job]: ...
    def finish_running(self) -> list[Job]: ...

class Reveal(Protocol):
    def __call__(self, target: str, animate: bool = ...) -> object: ...

class UiObservation(TypedDict):
    visible: list[str]
    collapsed: list[str]
    selection: dict[str, str]
    kept_open: list[str]

class UI:
    def observe(self) -> UiObservation: ...
    selection: dict[str, str]
    data: DataService
    jobs: Jobs
    playing: bool
    reveal: Reveal
    def rows(self, widget: str) -> list[dict[str, str]]: ...
    def submit_job(self, will_pass: bool) -> None: ...

class _Signal:
    def connect(self, callback: Callable[[str], object]) -> None: ...

class _Chat:
    turnFinished: _Signal
    def send(self, text: str) -> None: ...

class _Reasoner:
    ask: Callable[[str], object]
    judge: Callable[[str, Sequence[Sequence[Step]]], list[int]]
    itemize: Callable[[str], list[str]]

class _Hybrid:
    delegate: Callable[[str], str] | None
    session: Session

class ChatRuntime:
    ui: UI
    chat: _Chat
    invoker: object
    hybrid: _Hybrid
    reasoner: _Reasoner
    def enable_clew(
        self, argv: list[str], scenarios: Path, index: Path, driver_kind: str
    ) -> None: ...

class Shell: ...

class A2UIHost:
    data: DataService

def configure_qt() -> None: ...
def _pump(app: QApplication, done: Callable[[], bool], timeout: float) -> bool: ...
def _end_problems(case: Case, observer: object, host: A2UIHost) -> list[str]: ...
def _wrap_timing(owner: object, name: str, sink: list[float]) -> None: ...
def _make(
    app: QApplication,
    case: Case,
    argv: list[str] | None,
    model: str | None,
    prompt: str | None = ...,
) -> tuple[Shell, A2UIHost, ChatRuntime]: ...
def _close(app: QApplication, shell: Shell, runtime: ChatRuntime) -> None: ...
