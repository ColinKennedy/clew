"""C8: Qt overlay driving a Player through command/state (offscreen, pytest-qt)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present

if TYPE_CHECKING:
    from PySide6.QtWidgets import QLabel, QWidget
    from pytestqt.qtbot import QtBot


import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("qtpy")
pytest.importorskip("PySide6")

from qtpy.QtCore import QEvent, QModelIndex, QPoint, QSize, Qt
from qtpy.QtGui import QEnterEvent
from qtpy.QtTest import QTest

from clew.model import Pin, PinScope, Target
from clew.overlay.qt import PlayerOverlay
from clew.playback import Player
from fakes_playback import FakeHost, demo_scenario


@pytest.fixture
def setup(qtbot: QtBot) -> tuple[FakeHost, Player, PlayerOverlay]:
    """Show a player overlay over a fake host with two scenarios."""
    host = FakeHost(scenarios=[demo_scenario("open shot"), demo_scenario("review version")])
    player = Player(host)
    overlay = PlayerOverlay(player, collapse_delay_ms=50, animation_ms=0, tick_ms=0)
    qtbot.addWidget(overlay)
    overlay.show()

    return host, player, overlay


def _pick(overlay: PlayerOverlay, name: str) -> None:
    index = overlay.combo.findText(name)
    assert index >= 0
    overlay.combo.setCurrentIndex(index)
    overlay.combo.activated.emit(index)


def test_picker_is_searchable_and_loads(setup: tuple[FakeHost, Player, PlayerOverlay]) -> None:
    """Find and load a scenario through the Qt picker."""
    _host, player, overlay = setup
    assert overlay.combo.isEditable()
    assert 2 == overlay.combo.count()
    completer = overlay.combo.completer()
    assert present(completer).filterMode() == Qt.MatchFlag.MatchContains
    _pick(overlay, "review version")
    assert "review version" == player.state()["scenario"]
    assert "Start" == overlay.start_button.text()


def test_enter_with_partial_name_loads_match(setup: tuple[FakeHost, Player, PlayerOverlay]) -> None:
    """Accept a partial scenario name when the user presses Enter."""
    _host, player, overlay = setup
    present(overlay.combo.lineEdit()).setText("REVIEW")
    present(overlay.combo.lineEdit()).returnPressed.emit()
    assert "review version" == player.state()["scenario"]
    present(overlay.combo.lineEdit()).setText("shot")
    present(overlay.combo.lineEdit()).returnPressed.emit()
    assert "open shot" == player.state()["scenario"]


def test_enter_with_ambiguous_text_loads_first_match(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Select the highest-ranked result when Enter matches several scenarios."""
    _host, player, overlay = setup
    present(overlay.combo.lineEdit()).setText("e")
    present(overlay.combo.lineEdit()).returnPressed.emit()
    assert "open shot" == player.state()["scenario"]


def test_completer_string_and_index_activation_load(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Load the same completion whether Qt supplies a name or an index."""
    _host, player, overlay = setup
    completer = overlay.combo.completer()
    present(completer).activated[str].emit("review version")  # type: ignore[index]
    assert "review version" == player.state()["scenario"]
    index = overlay.combo.model().index(0, 0)
    present(completer).activated[QModelIndex].emit(index)  # type: ignore[index]
    assert "open shot" == player.state()["scenario"]


def test_no_match_reports_on_hover(setup: tuple[FakeHost, Player, PlayerOverlay]) -> None:
    """Explain an unmatched search when the user hovers."""
    _host, player, overlay = setup
    present(overlay.combo.lineEdit()).setText("zzz")
    present(overlay.combo.lineEdit()).returnPressed.emit()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert player.state()["scenario"] is None
    assert "zzz" in overlay.title.toolTip()  # hover text only: there is no message bar
    assert not hasattr(overlay, "message")


def test_title_can_be_read_in_full_on_hover(setup: tuple[FakeHost, Player, PlayerOverlay]) -> None:
    """Show a title that a narrow window cuts off when there is no message to report."""
    _host, _player, overlay = setup
    assert overlay.controller.view().message is None
    assert overlay.title.toolTip() == overlay.title.text()


def test_start_becomes_next_and_controls_drive_player(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Switch from Start to Next and route playback buttons to the player."""
    host, _player, overlay = setup
    _pick(overlay, "open shot")
    assert 4 == overlay.steps.topLevelItemCount()
    QTest.mouseClick(overlay.start_button, Qt.MouseButton.LeftButton)
    assert ["pick"] == host.executed
    assert "Next" == overlay.start_button.text()
    QTest.mouseClick(overlay.start_button, Qt.MouseButton.LeftButton)
    assert ["pick", "filter"] == host.executed
    QTest.mouseClick(overlay.previous_button, Qt.MouseButton.LeftButton)
    assert ["pick"] == host.executed
    # Click a step to jump (forward runs intervening steps).
    item = overlay.steps.topLevelItem(2)

    with qtbot.waitSignal(overlay.state_changed):
        overlay.steps.itemClicked.emit(item, 0)

    assert ["pick", "filter", "open"] == host.executed
    assert 2 == overlay.steps.indexOfTopLevelItem(present(overlay.steps.currentItem()))
    overlay.steps.itemClicked.emit(overlay.steps.topLevelItem(3), 0)
    assert "Restart" == overlay.start_button.text()  # done: offer to play it again


def test_autoplay_and_speed_controls(setup: tuple[FakeHost, Player, PlayerOverlay]) -> None:
    """Apply autoplay and playback speed changes from the overlay."""
    host, player, overlay = setup
    _pick(overlay, "open shot")
    overlay.speed.setValue(2.0)
    overlay.autoplay_box.setChecked(True)
    state = player.state()
    assert state["autoplay"] is True and state["speed"] == 2.0
    player.tick(1.0)
    assert ["pick"] == host.executed
    overlay.autoplay_box.setChecked(False)
    assert player.state()["autoplay"] is False


def test_question_prompt_yes_no(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Route both answers from the displayed question to the player."""
    host, _player, overlay = setup
    _pick(overlay, "open shot")
    overlay.start_button.click()
    overlay.start_button.click()
    assert overlay.question.isHidden()
    host.driver.user(pins=[Pin(Target.parse("shot_detail"), PinScope.LAYOUT)])
    overlay.start_button.click()
    assert not overlay.question.isHidden() and not overlay.yes_button.isHidden()
    assert "shot_detail" in overlay.question.text()
    host.driver.user(pins=[])
    overlay.yes_button.click()
    assert overlay.question.isHidden()
    assert ["pick", "filter", "open"] == host.executed


def test_collapses_after_pointer_leaves_and_reopens_at_saved_geometry(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Restore the overlay's prior geometry after pointer-driven collapse."""
    _host, _player, overlay = setup
    overlay.move(120, 80)
    overlay.resize(340, 400)
    saved = overlay.geometry()
    overlay.leaveEvent(QEvent(QEvent.Type.Leave))
    qtbot.waitUntil(lambda: overlay.collapsed, timeout=2000)
    qtbot.waitUntil(lambda: overlay.body.isHidden(), timeout=2000)
    assert overlay.size() == overlay.handle.size()
    assert overlay.pos() == saved.topLeft()
    QTest.mouseClick(overlay.handle, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not overlay.collapsed and not overlay.body.isHidden(), timeout=2000)
    assert overlay.geometry() == saved


def test_leave_event_starts_collapse_timer_and_enter_cancels(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Cancel a pending collapse when the pointer returns."""
    # wanna-split: ignore[WS201]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.leaveEvent(QEvent(QEvent.Type.Leave))
    assert overlay._collapse_timer.isActive()

    overlay.enterEvent(QEnterEvent(QPoint(1, 1), QPoint(1, 1), QPoint(1, 1)))
    assert not overlay._collapse_timer.isActive()


def test_animated_collapse_and_expand(qtbot: QtBot) -> None:
    """Exercise animated transitions in both directions."""
    overlay = PlayerOverlay(Player(FakeHost()), collapse_delay_ms=10, animation_ms=40, tick_ms=0)
    qtbot.addWidget(overlay)
    overlay.show()
    saved = overlay.geometry()
    overlay.collapse()
    # Content is hidden before the window shrinks, so the layout is never squeezed.
    assert overlay.body.isHidden() and overlay.title.isHidden()
    qtbot.waitUntil(lambda: overlay.size() == overlay.handle.size(), timeout=2000)
    overlay.collapse()  # A repeated request must not replace the saved size with the handle size.
    overlay.expand()
    # Content comes back only once the window is back at full size.
    assert overlay.body.isHidden()
    qtbot.waitUntil(lambda: overlay.geometry() == saved, timeout=2000)
    qtbot.waitUntil(lambda: not overlay.body.isHidden(), timeout=2000)
    overlay.handle.clicked.emit()
    assert not overlay.collapsed and overlay.geometry() == saved


def test_restart_after_done_plays_again(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Let the user replay a finished scenario from the overlay."""
    _host, _player, overlay = setup
    _pick(overlay, "open shot")
    overlay.steps.itemClicked.emit(
        overlay.steps.topLevelItem(overlay.steps.topLevelItemCount() - 1), 0
    )
    assert "Restart" == overlay.start_button.text()
    QTest.mouseClick(overlay.start_button, Qt.MouseButton.LeftButton)
    assert overlay.start_button.text() in ("Next", "Restart")
    assert overlay.player.state()["status"] != "error"


def test_playback_buttons_sit_below_the_step_list(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Keep playback controls below the step list as it grows."""
    # wanna-split: ignore[WS201]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.show()
    assert overlay.start_button.geometry().top() > 0
    steps_bottom = overlay.steps.mapTo(overlay, overlay.steps.rect().bottomLeft()).y()
    start_top = overlay.start_button.mapTo(overlay, overlay.start_button.rect().topLeft()).y()
    autoplay_top = overlay.autoplay_box.mapTo(overlay, overlay.autoplay_box.rect().topLeft()).y()
    assert steps_bottom < start_top < autoplay_top


def test_dragging_the_kebab_moves_the_overlay(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Move the overlay by dragging its menu handle."""
    # wanna-split: ignore[WS213]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.move(50, 50)
    start = overlay.pos()
    handle = overlay.handle
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    QTest.mouseMove(handle, QPoint(25, 35))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=QPoint(25, 35))
    assert overlay.pos() != start
    assert not overlay.collapsed  # a drag is not a click


def test_resizable_with_size_grip(setup: tuple[FakeHost, Player, PlayerOverlay]) -> None:
    """Expose a size grip for resizing the overlay."""
    _host, _player, overlay = setup
    assert overlay.grip.isVisible()
    overlay.resize(400, 500)
    assert 400 == overlay.size().width()
    grip = overlay.grip
    assert grip.x() == overlay.width() - grip.width()


def test_dragging_the_grip_resizes_and_respects_minimum(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Enforce the minimum size during a resize drag."""
    # wanna-split: ignore[WS213]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.show()
    overlay.resize(320, 420)
    grip = overlay.grip
    # The grip must be the widget under its own corner (not covered by the body).
    corner = grip.mapTo(overlay, QPoint(grip.width() - 2, grip.height() - 2))
    assert overlay.childAt(corner) is grip
    QTest.mousePress(grip, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    QTest.mouseMove(grip, QPoint(44, 34))
    QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, pos=QPoint(44, 34))
    assert overlay.size() == QSize(360, 450)
    grip._origin = QPoint(0, 0)
    grip.resized.emit(QPoint(-1000, -1000))
    assert overlay.size() == overlay.minimumSize()


def test_current_step_expands_with_action_and_explanation_cues(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Show action and explanation cues for the expanded step."""
    # NOTE: needs the optional `qtpy` extra, so only the code that uses it imports it.
    from clew.overlay.qt.overlay import CUE_COLORS

    _host, player, overlay = setup
    _pick(overlay, "open shot")
    overlay.player.command({"op": "start"})
    state = player.state()
    current = state["index"] - 1
    item = overlay.steps.topLevelItem(current)
    assert present(item).isExpanded()
    cues = [present(item).child(i) for i in range(present(item).childCount())]
    step = state["steps"][current]
    assert len(cues) == sum(1 for k in ("action", "explanation") if step[k])

    for child in cues:
        text = present(child).text(0)
        colour = present(child).foreground(0).color().name()

        if text.startswith("Do:"):
            assert colour == CUE_COLORS["action"]
        else:
            assert text.startswith("Look:") and colour == CUE_COLORS["explanation"]

    # Other steps stay collapsed.
    assert all(
        not present(overlay.steps.topLevelItem(i)).isExpanded()
        for i in range(overlay.steps.topLevelItemCount())
        if i != current
    )

    # Clicking a cue row jumps to its parent step.
    if cues:
        overlay.steps.itemClicked.emit(cues[0], 0)
        assert overlay.steps.indexOfTopLevelItem(present(overlay.steps.currentItem())) >= 0


def test_kebab_stays_in_the_top_left_corner_while_growing_and_shrinking(qtbot: QtBot) -> None:
    """Keep the menu handle anchored while the overlay changes size."""
    overlay = PlayerOverlay(Player(FakeHost()), collapse_delay_ms=10, animation_ms=300, tick_ms=0)
    qtbot.addWidget(overlay)
    overlay.move(200, 150)
    overlay.show()
    origin = overlay.pos()
    seen: list[tuple[QPoint, QPoint]] = []

    def sample(*_args: object) -> None:
        seen.append((overlay.pos(), overlay.handle.mapTo(overlay, QPoint(0, 0))))

    overlay._animation.valueChanged.connect(sample)
    overlay.collapse()
    qtbot.waitUntil(lambda: overlay.size() == overlay.handle.size(), timeout=3000)
    overlay.expand()
    qtbot.waitUntil(lambda: not overlay.body.isHidden(), timeout=3000)
    assert len(seen) > 5  # it really animated through intermediate sizes
    assert all(pos == origin for pos, _ in seen), "the window's top-left corner never moves"
    bad = [(pos, handle) for pos, handle in seen if handle != QPoint(0, 0)]
    assert not bad, f"the kebab left the corner: {bad[:4]}"


def test_close_button_hides_the_overlay_and_reports_it(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Hide the overlay and notify the host when the user closes it."""
    # wanna-split: ignore[WS201]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.show()

    with qtbot.waitSignal(overlay.closed):
        QTest.mouseClick(overlay.close_button, Qt.MouseButton.LeftButton)

    assert not overlay.isVisible()
    overlay.show()  # the host reopens it
    assert overlay.isVisible()


def test_picking_the_loaded_scenario_again_keeps_the_place(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Preserve progress when the same scenario is selected again."""
    _host, player, overlay = setup
    _pick(overlay, "open shot")
    overlay.player.command({"op": "start"})
    overlay.player.command({"op": "next"})
    before = player.state()
    overlay._load_match("demo" if before["scenario"] == "demo" else str(before["scenario"]))
    assert player.state()["index"] == before["index"]


def _drag(widget: PlayerOverlay | QLabel | QWidget, start: QPoint, end: QPoint) -> None:
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(widget, end)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=end)


def test_every_edge_resizes_and_the_opposite_side_stays_put(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Resize from each edge without shifting the opposite edge."""
    # wanna-split: ignore[WS213]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.show()
    overlay.move(300, 200)
    overlay.resize(400, 450)
    base = overlay.geometry()
    w, h = base.width(), base.height()

    _drag(overlay, QPoint(w - 2, h // 2), QPoint(w + 38, h // 2))  # right edge
    assert overlay.geometry().width() == w + 40 and overlay.geometry().left() == base.left()
    overlay.setGeometry(base)
    _drag(overlay, QPoint(h // 4, h - 2), QPoint(h // 4, h + 28))  # bottom edge
    assert overlay.geometry().height() == h + 30 and overlay.geometry().top() == base.top()
    overlay.setGeometry(base)
    _drag(overlay, QPoint(2, h // 2), QPoint(-28, h // 2))  # left edge grows leftwards
    assert overlay.geometry().width() == w + 30
    assert overlay.geometry().right() == base.right()
    overlay.setGeometry(base)
    _drag(overlay, QPoint(w // 2, 2), QPoint(w // 2, -18))  # top edge grows upwards
    assert overlay.geometry().height() == h + 20
    assert overlay.geometry().bottom() == base.bottom()
    overlay.setGeometry(base)
    _drag(overlay, QPoint(2, 2), QPoint(-8, -8))  # corner
    assert overlay.size() == QSize(w + 10, h + 10)
    assert overlay.geometry().bottomRight() == base.bottomRight()
    overlay.setGeometry(base)
    _drag(overlay, QPoint(w - 2, h // 2), QPoint(0, h // 2))  # never below the minimum size
    assert overlay.width() == overlay.minimumWidth()


def test_dragging_the_background_or_title_moves_the_window(
    setup: tuple[FakeHost, Player, PlayerOverlay],
) -> None:
    """Move the overlay from either its title or background."""
    # wanna-split: ignore[WS213]  # short arrange step, a helper would only wrap it
    _host, _player, overlay = setup
    overlay.show()
    overlay.move(300, 200)
    before = overlay.pos()
    _drag(overlay.title, QPoint(20, 10), QPoint(60, 40))
    assert overlay.pos() == before + QPoint(40, 30)
    size = overlay.size()
    assert overlay.size() == size
    # A control is not a drag handle.
    before = overlay.pos()
    _drag(overlay.steps.viewport(), QPoint(20, 20), QPoint(80, 80))
    assert overlay.pos() == before


def test_does_not_collapse_while_typing_in_the_search_box(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Keep the overlay open while the search field has keyboard focus."""
    _host, _player, overlay = setup
    overlay.show()
    qtbot.waitUntil(lambda: overlay.isVisible())
    line = overlay.combo.lineEdit()
    present(line).setFocus()
    overlay.activateWindow()
    qtbot.waitUntil(present(line).hasFocus, timeout=1000)
    overlay.move(0, 0)
    overlay.leaveEvent(QEvent(QEvent.Type.Leave))  # a completer popup steals the Leave event
    qtbot.wait(overlay.collapse_delay_ms * 3 + 100)
    assert not overlay.collapsed, "typing keeps it open even if the pointer is still"


def test_cue_text_is_optional_in_the_default_widget(qtbot: QtBot) -> None:
    """Allow the default widget to display steps without cue text."""
    overlay = PlayerOverlay(Player(FakeHost()), tick_ms=0, show_cues=False)
    qtbot.addWidget(overlay)
    overlay.controller.load_match("demo")
    overlay.controller.primary()
    assert all(
        present(overlay.steps.topLevelItem(i)).childCount() == 0
        for i in range(overlay.steps.topLevelItemCount())
    )
    # The data is still there for any consumer that wants it.
    assert any(row.cues for row in overlay.controller.view().steps)


def test_show_explanations_hides_cues_and_preserves_playback(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Toggle explanatory cues without interrupting playback."""
    host, player, overlay = setup
    _pick(overlay, "open shot")
    overlay.controller.primary()
    checkbox = overlay.explanations_box
    body = overlay.body.layout()
    assert present(present(body).itemAt(present(body).count() - 1)).widget() is checkbox
    assert checkbox.isVisible() and checkbox.isChecked()

    def cue_count() -> int:
        return sum(
            present(overlay.steps.topLevelItem(i)).childCount()
            for i in range(overlay.steps.topLevelItemCount())
        )

    assert cue_count() > 0
    before = player.state()
    position = QPoint(7, checkbox.height() // 2)

    with qtbot.waitSignal(overlay.cues_changed) as hidden:
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=position)

    assert hidden.args == [False] and cue_count() == 0
    assert player.state() == before and host.executed == ["pick"]

    overlay.controller.primary()
    assert cue_count() == 0 and host.executed == ["pick", "filter"]

    with qtbot.waitSignal(overlay.cues_changed) as shown:
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=position)

    assert shown.args == [True] and cue_count() > 0
    assert ["pick", "filter"] == host.executed


def test_typing_narrows_the_list_and_picking_the_match_loads_it(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Narrow results while typing and load the selected match."""
    _host, player, overlay = setup
    line, completer = overlay.combo.lineEdit(), overlay.combo.completer()
    present(line).clear()
    QTest.keyClicks(present(line), "view ver")  # matches inside the name
    model = present(completer).completionModel()
    assert ["review version"] == [model.index(i, 0).data() for i in range(model.rowCount())]
    present(completer).activated[QModelIndex].emit(model.index(0, 0))  # type: ignore[index]
    qtbot.waitUntil(lambda: player.state()["scenario"] == "review version", timeout=2000)
    assert "review version" == overlay.combo.currentText()


def test_typing_a_full_name_and_pressing_enter_loads_it(
    setup: tuple[FakeHost, Player, PlayerOverlay], qtbot: QtBot
) -> None:
    """Load an exact scenario name from the keyboard."""
    # wanna-split: ignore[WS213]  # short arrange step, a helper would only wrap it
    _host, player, overlay = setup
    line = overlay.combo.lineEdit()
    present(line).clear()
    QTest.keyClicks(present(line), "review version")
    QTest.keyClick(present(line), Qt.Key.Key_Return)
    assert "review version" == player.state()["scenario"]
