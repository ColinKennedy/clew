"""Drive a real virtualized history list. No plan execution hooks are connected."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from checks import present, record

if TYPE_CHECKING:
    from pathlib import Path

    from PySide6.QtCore import SignalInstance
    from PySide6.QtQuick import QQuickItem
    from pytestqt.qtbot import QtBot

    class HistoryRoot(QQuickItem):
        """The QML signals and methods of ``PlanHistory`` that the tests use."""

        summariesRequested: SignalInstance
        stepsRequested: SignalInstance

        def receive(self, ticket: int, value: object) -> None:
            """Answer the request identified by ``ticket`` with ``value``."""

        def showRow(self, index: int) -> None:
            """Expand the history row at ``index``."""


import os
from functools import partial

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QUrl
from PySide6.QtQuickWidgets import QQuickWidget

from clew.persistence import SQLitePlanStore
from clew.qt import QML_IMPORT_DIR
from fakes import FakeDriver
from test_durable_plans import CHAT, durable_book
from test_qml_plan_card import click, find


@pytest.fixture
def history(tmp_path: Path, qtbot: QtBot) -> tuple[QQuickWidget, HistoryRoot]:
    """Load the ``PlanHistory`` QML component in a widget."""
    path = tmp_path / "History.qml"
    path.write_text("import QtQuick\nimport ClewKit 1.0\nPlanHistory {}\n", encoding="utf8")
    # NOTE: This only hosts QML. The controls inside it have their own tooltips.
    widget = QQuickWidget()
    qtbot.addWidget(widget)
    widget.engine().addImportPath(str(QML_IMPORT_DIR))
    widget.resize(400, 460)
    widget.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
    widget.setSource(QUrl.fromLocalFile(str(path)))
    assert widget.status() == QQuickWidget.Status.Ready, [e.toString() for e in widget.errors()]
    widget.show()
    qtbot.waitExposed(widget)

    return widget, cast("HistoryRoot", widget.rootObject())


def _summaries(start: int, count: int) -> list[dict[str, str | int]]:
    return [
        dict(
            id=str(i),
            request=f"Open shot {i}",
            revision=3,
            position=4,
            status="done",
            step_count=30,
            completed_count=30,
        )
        for i in range(start, start + count)
    ]


def test_scroll_and_expand_without_loading_every_plan(
    history: tuple[QQuickWidget, HistoryRoot], qtbot: QtBot
) -> None:
    """Bound card reads while scrolling and fetch step pages only on expansion."""
    widget, root = history
    pages = []
    details = []

    def page(ticket: int, start: int, count: int) -> None:
        pages.append((start, count))
        root.receive(ticket, _summaries(start, count))

    def steps(ticket: int, pid: str, position: int, offset: int, limit: int) -> None:
        details.append((pid, position, offset, limit))
        root.receive(
            ticket,
            [
                dict(number=i + 1, title=f"Open {i}", progress="ran")
                for i in range(offset, min(30, offset + limit))
            ],
        )

    root.summariesRequested.connect(page)
    root.stepsRequested.connect(steps)
    root.setProperty("total", 1000)
    qtbot.waitUntil(lambda: bool(pages))

    def has_more_pages(previous: int) -> bool:
        return len(pages) > previous

    for index in (999, 0, 999, 0):
        before = len(pages)
        root.showRow(index)
        qtbot.waitUntil(partial(has_more_pages, before))
        assert len(root.property("cards").toVariant()) <= 40
        shown = find(root, f"historyRow{index}")
        assert shown and shown.isEnabled()
        assert shown.property("card")["id"] == str(index)

    assert not details
    assert all(count <= 40 for _, count in pages)
    assert sum(start == 0 for start, _ in pages) >= 3
    click(qtbot, widget, "historyRow0")
    assert [("0", 4, 0, 25)] == details
    click(qtbot, widget, "nextHistorySteps")
    assert ("0", 4, 25, 25) == details[-1]
    qtbot.waitUntil(lambda: find(root, "historyStep26") is not None)
    click(qtbot, widget, "backToHistory")
    assert present(find(root, "historyRow0")).isEnabled()


def test_ignore_old_chat_response_and_retry(
    history: tuple[QQuickWidget, HistoryRoot], qtbot: QtBot
) -> None:
    """Discard late replies from the previous chat and retry a failed read."""
    widget, root = history
    pending: list[tuple[int, int, int]] = []

    def pending_page(ticket: int, start: int, count: int) -> None:
        pending.append((ticket, start, count))

    root.summariesRequested.connect(pending_page)
    root.setProperty("total", 5)
    qtbot.waitUntil(lambda: len(pending) == 1)
    root.setProperty("scopeKey", "other")
    qtbot.waitUntil(lambda: len(pending) == 2)
    root.receive(pending[0][0], _summaries(0, 5))
    assert root.property("loading")
    root.receive(pending[1][0], None)
    assert root.property("failed")
    click(qtbot, widget, "retryHistory")
    qtbot.waitUntil(lambda: len(pending) == 3)
    root.receive(pending[2][0], _summaries(100, 5))
    assert not root.property("failed")
    assert "100" == present(find(root, "historyRow0")).property("card")["id"]


def test_sqlite_history_reads_only_visible_summaries(
    history: tuple[QQuickWidget, HistoryRoot],
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read two saved states from SQLite without loading a complete plan."""
    widget, root = history
    driver = FakeDriver()
    store = SQLitePlanStore(tmp_path / "history.db")
    source = durable_book(store, driver)
    pid = record(source.propose("open project")["plan"])["id"]
    linked = source.link(pid, "submitted")
    source.open(pid).continue_at_step(1)
    # The transcript can contain multiple references to each saved checkpoint.
    messages = [(pid, linked["position"]), (pid, None)] * 500
    reader = durable_book(SQLitePlanStore(store.path), driver)
    monkeypatch.setattr(reader.store, "load", lambda *_: pytest.fail("Loaded a whole plan"))
    before = store.versions(CHAT)
    requests = []

    def summaries_page(ticket: int, start: int, limit: int) -> None:
        ids, positions = zip(*messages[start : start + limit], strict=True)
        rows = reader.summaries(slots=ids, positions=positions, limit=limit)
        requests.append(("summaries", start, limit))
        root.receive(ticket, rows)

    def steps_page(ticket: int, plan_id: str, position: int, start: int, limit: int) -> None:
        requests.append(("steps", position, limit))
        root.receive(ticket, reader.history(plan_id, "steps", position, start, limit))

    root.summariesRequested.connect(summaries_page)
    root.stepsRequested.connect(steps_page)
    root.setProperty("total", len(messages))
    qtbot.waitUntil(lambda: bool(requests))
    assert not present(find(root, "historyRow0")).property("card")["has_question"]
    assert present(find(root, "historyRow1")).property("card")["has_question"]
    root.showRow(999)
    qtbot.waitUntil(lambda: requests[-1][1] > 950)
    assert all(kind == "summaries" and limit <= 40 for kind, _, limit in requests)
    click(qtbot, widget, "historyRow998")
    qtbot.waitUntil(lambda: find(root, "historyStep1") is not None)
    assert ("steps", linked["position"], 25) == requests[-1]
    assert store.versions(CHAT) == before
    assert 1 == len(driver.executed)
