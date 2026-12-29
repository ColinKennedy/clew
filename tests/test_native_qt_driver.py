"""Replay a scenario on plain Qt Widgets, with a layout only the host defines."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot



import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDockWidget, QLabel, QListWidget, QMainWindow, QWidget

from clew.loader import load_library
from clew.model import Fact, ObservedState, Step, WidgetChangeKind
from clew.replay import replay

SCENARIOS = Path(__file__).parent / "fixtures" / "text_requests" / "scenarios"
# project -> shot -> versions, newest first, with their statuses
RECORDS = {
    "EMBER": {"sh0010": {"v001": "approved"}},
    "ORBIT": {
        "sh0030": {"v001": "approved"},
        "sh0040": {"v002": "pending_review", "v001": "approved"},
    },
}


class NativeQtDriver:
    """Driver that runs steps on real Qt widgets inside ``window``."""

    def __init__(self, window: QMainWindow) -> None:
        """Create the project, shot, version and status docks in ``window``."""
        self.projects = QComboBox()
        self.projects.setToolTip("Choose a project")
        self.shots = QListWidget()
        self.shots.setToolTip("Choose a shot")
        self.detail = QLabel()
        self.detail.setToolTip("The selected shot")
        self.versions = QListWidget()
        self.versions.setToolTip("Choose a version")
        self.status = QLabel()
        self.status.setToolTip("The review status of the selected version")
        self.docks: dict[str, QDockWidget] = {}
        self._add_docks(window)

        self.projects.addItems(list(RECORDS))
        self.projects.setCurrentIndex(-1)
        self.projects.currentTextChanged.connect(self._show_shots)
        self.shots.currentTextChanged.connect(self._show_versions)
        self.versions.currentTextChanged.connect(self._show_status)

    def _versions(self) -> dict[str, str]:
        shot = self.shots.currentItem()

        return RECORDS[self.projects.currentText()][shot.text()] if shot else {}

    def _show_shots(self, project: str) -> None:
        self.shots.clear()
        self.shots.addItems(list(RECORDS[project]))

    def _show_versions(self, shot: str) -> None:
        self.versions.clear()
        self.detail.setText(shot)
        self.versions.addItems(list(self._versions()))

    def _show_status(self, version: str) -> None:
        self.status.setText(self._versions().get(version, ""))

    def execute(self, step: Step) -> None:
        """Perform the step on the widgets and show its tip."""
        if step.action_target is not None:
            element, _, key = (step.action_target.element or "").rstrip("]").partition("[")

            if (step.action_target.widget, element) == ("project_picker", "item"):
                self.projects.setCurrentText(key)
            elif step.action_target.widget == "shot_list":
                self.shots.setCurrentItem(self.shots.findItems(key, Qt.MatchFlag.MatchExactly)[0])
            elif step.action_target.widget == "version_list" and key == "latest":
                self.versions.setCurrentRow(0)

        for change in step.changes:
            dock = self.docks[change.widget]
            dock.setVisible(change.kind is not WidgetChangeKind.HIDE)

            if control := dock.widget():
                control.setVisible(change.kind is not WidgetChangeKind.COLLAPSE)

        if target := step.look_target:
            dock = self.docks[target.widget]
            dock.raise_()
            dock.setToolTip(step.explanation_tip or step.action_tip or target.widget)

    def _add_docks(self, window: QMainWindow) -> None:
        """Dock every control in ``window``, showing only the project picker."""
        for name, (control, side) in self._dock_layout().items():
            # NOTE: `execute` sets the tooltip from the tip of the step being replayed.
            dock = QDockWidget(name, window)
            dock.setWidget(control)
            window.addDockWidget(side, dock)
            dock.setVisible(name == "project_picker")
            self.docks[name] = dock

    def _dock_layout(self) -> dict[str, tuple[QWidget, Qt.DockWidgetArea]]:
        """Map each dock name to its control and the window side that holds it."""
        area = Qt.DockWidgetArea

        return {
            "project_picker": (self.projects, area.LeftDockWidgetArea),
            "shot_list": (self.shots, area.RightDockWidgetArea),
            "shot_detail": (self.detail, area.LeftDockWidgetArea),
            "version_list": (self.versions, area.BottomDockWidgetArea),
            "version_preview": (self.status, area.TopDockWidgetArea),
        }

    def _selection_facts(self) -> set[Fact]:
        """Report the login and whatever the controls currently have selected."""
        facts = {Fact.of("logged_in")}

        if project := self.projects.currentText():
            facts.add(Fact.of("selected", project=project))

        if shot := self.shots.currentItem():
            facts.add(Fact.of("selected", shot=shot.text()))

        if version := self.versions.currentItem():
            facts.add(Fact.of("selected", version=version.text()))

        return facts

    def observe(self) -> ObservedState:
        """Read the visible docks, collapsed docks and selections from Qt."""
        facts = self._selection_facts()
        visible = {name for name, dock in self.docks.items() if not dock.isHidden()}
        collapsed = {
            name for name in visible
            if (control := self.docks[name].widget()) is not None and control.isHidden()
        }

        return ObservedState(frozenset(visible), frozenset(collapsed), facts=frozenset(facts))


def test_scenario_replays_on_native_qt_controls_without_moving_them(qtbot: QtBot) -> None:
    """Replay a native Qt scenario without repositioning the controls."""
    window = QMainWindow()
    qtbot.addWidget(window)
    driver = NativeQtDriver(window)
    window.show()
    report = replay(load_library(SCENARIOS)["open_shot"], driver, example=0)
    assert report.ok, str(report)
    area = Qt.DockWidgetArea
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert window.dockWidgetArea(driver.docks["shot_list"]) == area.RightDockWidgetArea
    assert window.dockWidgetArea(driver.docks["version_list"]) == area.BottomDockWidgetArea
    assert "sh0040" == driver.shots.currentItem().text()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "v002" == driver.versions.currentItem().text()
    assert driver.status.isVisible() and driver.status.text() == "pending_review"
    assert "pending review" in driver.docks["version_preview"].toolTip()
