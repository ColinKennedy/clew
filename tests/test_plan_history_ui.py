"""Drive a real virtualized history list. No plan execution hooks are connected."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QUrl
from PySide6.QtQuickWidgets import QQuickWidget

from clew.qt import QML_IMPORT_DIR
from test_qml_plan_card import click, find


@pytest.fixture
def history(tmp_path, qtbot):
    path = tmp_path / "History.qml"
    path.write_text("import QtQuick\nimport ClewKit 1.0\nPlanHistory {}\n", encoding="utf8")
    widget = QQuickWidget()
    qtbot.addWidget(widget)
    widget.engine().addImportPath(str(QML_IMPORT_DIR))
    widget.resize(400, 460)
    widget.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
    widget.setSource(QUrl.fromLocalFile(str(path)))
    assert widget.status() == QQuickWidget.Status.Ready, [e.toString() for e in widget.errors()]
    widget.show()
    qtbot.waitExposed(widget)
    return widget, widget.rootObject()


def summaries(start, count):
    return [
        dict(id=str(i), request=f"Open shot {i}", revision=3, position=4, status="done",
             step_count=30, completed_count=30)
        for i in range(start, start + count)
    ]


def test_scroll_and_expand_without_loading_every_plan(history, qtbot):
    """Bound card reads while scrolling and fetch step pages only on expansion."""
    widget, root = history
    pages = []
    details = []

    def page(ticket, start, count):
        pages.append((start, count))
        root.receive(ticket, summaries(start, count))

    def steps(ticket, pid, position, offset, limit):
        details.append((pid, position, offset, limit))
        root.receive(ticket, [
            dict(number=i + 1, title=f"Open {i}", progress="ran")
            for i in range(offset, min(30, offset + limit))
        ])

    root.summariesRequested.connect(page)
    root.stepsRequested.connect(steps)
    root.setProperty("total", 1000)
    qtbot.waitUntil(lambda: bool(pages))
    for index in (999, 0, 999, 0):
        before = len(pages)
        root.showRow(index)
        qtbot.waitUntil(lambda before=before: len(pages) > before)
        assert len(root.property("cards").toVariant()) <= 40
        shown = find(root, f"historyRow{index}")
        assert shown and shown.isEnabled()
        assert shown.property("card")["id"] == str(index)
    assert not details
    assert all(count <= 40 for _, count in pages)
    assert sum(start == 0 for start, _ in pages) >= 3
    click(qtbot, widget, "historyRow0")
    assert details == [("0", 4, 0, 25)]
    click(qtbot, widget, "nextHistorySteps")
    assert details[-1] == ("0", 4, 25, 25)
    qtbot.waitUntil(lambda: find(root, "historyStep26") is not None)
    click(qtbot, widget, "backToHistory")
    assert find(root, "historyRow0").isEnabled()


def test_ignore_old_chat_response_and_retry(history, qtbot):
    """Discard late replies from the previous chat and retry a failed read."""
    widget, root = history
    pending = []
    root.summariesRequested.connect(lambda *args: pending.append(args))
    root.setProperty("total", 5)
    qtbot.waitUntil(lambda: len(pending) == 1)
    root.setProperty("scopeKey", "other")
    qtbot.waitUntil(lambda: len(pending) == 2)
    root.receive(pending[0][0], summaries(0, 5))
    assert root.property("loading")
    root.receive(pending[1][0], None)
    assert root.property("failed")
    click(qtbot, widget, "retryHistory")
    qtbot.waitUntil(lambda: len(pending) == 3)
    root.receive(pending[2][0], summaries(100, 5))
    assert not root.property("failed")
    assert find(root, "historyRow0").property("card")["id"] == "100"


def test_sqlite_history_reads_only_visible_summaries(history, qtbot, tmp_path, monkeypatch):
    """Read two saved states from SQLite without loading a complete plan."""
    from clew.persistence import SQLitePlanStore
    from test_durable_plans import CHAT, FakeDriver, durable_book

    widget, root = history
    driver = FakeDriver()
    store = SQLitePlanStore(tmp_path / "history.db")
    source = durable_book(store, driver)
    pid = source.propose("open project")["plan"]["id"]
    linked = source.link(pid, "submitted")
    source.open(pid).continue_at_step(1)
    # The transcript can contain multiple references to each saved checkpoint.
    messages = [(pid, linked["position"]), (pid, None)] * 500
    reader = durable_book(SQLitePlanStore(store.path), driver)
    monkeypatch.setattr(reader.store, "load", lambda *_: pytest.fail("Loaded a whole plan"))
    before = store.versions(CHAT)
    requests = []

    def summaries_page(ticket, start, limit):
        ids, positions = zip(*messages[start:start + limit], strict=True)
        rows = reader.summaries(slots=ids, positions=positions, limit=limit)
        requests.append(("summaries", start, limit))
        root.receive(ticket, rows)

    def steps_page(ticket, plan_id, position, start, limit):
        requests.append(("steps", position, limit))
        root.receive(ticket, reader.history(plan_id, "steps", position, start, limit))

    root.summariesRequested.connect(summaries_page)
    root.stepsRequested.connect(steps_page)
    root.setProperty("total", len(messages))
    qtbot.waitUntil(lambda: bool(requests))
    assert not find(root, "historyRow0").property("card")["has_question"]
    assert find(root, "historyRow1").property("card")["has_question"]
    root.showRow(999)
    qtbot.waitUntil(lambda: requests[-1][1] > 950)
    assert all(kind == "summaries" and limit <= 40 for kind, _, limit in requests)
    click(qtbot, widget, "historyRow998")
    qtbot.waitUntil(lambda: find(root, "historyStep1") is not None)
    assert requests[-1] == ("steps", linked["position"], 25)
    assert store.versions(CHAT) == before
    assert len(driver.executed) == 1
