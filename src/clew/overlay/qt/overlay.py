"""Floating Qt overlay that drives a ``clew.playback.Player`` (qtpy: PySide6, PyQt5/6).

The overlay is a frameless, always-on-top tool window, so it floats above any Qt application
including QML ones. It talks to the player only through ``Player.command`` and
``Player.state`` (the shared schema in ``clew.playback.player``) and re-renders when the
player reports a change. ``Player.tick`` is called from a Qt timer so autoplay and animation
polling work without a host loop (pass ``tick_ms=0`` to drive ``tick`` yourself).

Behaviour:

- the kebab handle (upper left) drags the window; the size grip (lower right) resizes it;
- about ``collapse_delay_ms`` after the pointer leaves it animates down to the handle alone;
- clicking the handle animates it back open at its saved position and size.
"""

from __future__ import annotations

from collections.abc import Callable

from qtpy.QtCore import (
    QEasingCurve,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
)
from qtpy.QtCore import Signal as Signal  # type: ignore[attr-defined]
from qtpy.QtGui import QBrush, QColor, QCursor, QEnterEvent, QMouseEvent, QResizeEvent
from qtpy.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from clew.playback.controller import CUE_COLORS, OverlayController, OverlayView
from clew.playback.player import Player
from clew.telemetry import span, state_change

__all__ = ["CUE_COLORS", "PlayerOverlay"]

_HANDLE_SIZE = 28
_EDGE = 6
"""Pixels from the window border that grab it for resizing."""
_MARKS = {
    "pending": "\u25cb",
    "running": "\u2026",
    "animating": "\u25b6",
    "done": "\u2713",
    "skipped": "\u21b7",
    "adapted": "\u2248",
    "error": "\u2717",
}


class _Handle(QLabel):
    """The kebab: drag to move the overlay, click (no movement) to report ``clicked``."""

    moved = Signal(QPoint)
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("\u22ee", parent)
        self.setFixedSize(_HANDLE_SIZE, _HANDLE_SIZE)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("Drag to move, click to open")
        # Filled and outlined so the collapsed handle stays easy to find on any background.
        self.setStyleSheet(
            "QLabel { background: palette(highlight); color: palette(highlighted-text);"
            " border: 1px solid palette(shadow); border-radius: 4px;"
            " font-size: 16px; font-weight: bold; }"
        )
        self._origin: QPoint | None = None
        self._dragged = False

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: DC04 - Qt override
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.globalPosition().toPoint()
            self._dragged = False

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: DC04 - Qt override
        if self._origin is None:
            return

        here = event.globalPosition().toPoint()
        delta = here - self._origin

        if delta.manhattanLength() > 0:
            self._dragged = True
            self._origin = here
            self.moved.emit(delta)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: DC04 - Qt override
        was_click = self._origin is not None and not self._dragged
        self._origin = None

        if was_click and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class _Grip(QLabel):
    """The lower-right resize corner.

    Resizes by mouse deltas instead of a native system resize, which a frameless tool window
    doesn't reliably support (QSizeGrip did nothing on Windows).
    """

    resized = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("\u25e2", parent)
        self.setFixedSize(16, 16)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.setToolTip("Drag to resize")
        self.setStyleSheet("QLabel { color: palette(dark); }")
        self._origin: QPoint | None = None

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: DC04 - Qt override
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: DC04 - Qt override
        if self._origin is None:
            return

        here = event.globalPosition().toPoint()
        delta = here - self._origin

        if delta.manhattanLength() > 0:
            self._origin = here
            self.resized.emit(delta)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: DC04 - Qt override
        self._origin = None


class PlayerOverlay(QWidget):
    """Searchable scenario picker, Start/Next, Previous, step list, autoplay and questions."""

    state_changed = Signal(dict)
    cues_changed = Signal(bool)
    """Let the host display or hide its corresponding cues when the checkbox changes."""
    closed = Signal()
    """Emitted when the user presses the X: the overlay has hidden itself; show it to reopen."""

    def __init__(
        self,
        player: Player,
        parent: QWidget | None = None,
        *,
        collapse_delay_ms: int = 1000,
        animation_ms: int = 200,
        tick_ms: int = 100,
        show_cues: bool = True,
    ) -> None:
        """``show_cues`` sets the initial visibility of the explanation text in the step list."""
        super().__init__(parent)
        self.show_cues = show_cues
        self.player = player
        # All behaviour lives in the toolkit-independent controller; this widget only draws it.
        self.controller = OverlayController(player)
        self.collapse_delay_ms = collapse_delay_ms
        self.animation_ms = animation_ms
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowTitle("clewkit player")
        self.setObjectName("clewPlayerOverlay")
        self.setStyleSheet(
            "#clewPlayerOverlay { background: palette(window); border: 1px solid palette(shadow); }"
        )
        self.setMinimumSize(260, 220)
        self.resize(320, 420)
        self.collapsed = False
        self.saved_geometry = self.geometry()
        self._syncing = False
        self._inside = False

        self.handle = _Handle(self)
        self.handle.moved.connect(self._drag)
        self.handle.clicked.connect(self.expand)
        self.title = QLabel("Scenario player")

        self.combo = QComboBox()
        self.combo.setToolTip("Type to search, then choose a scenario to load")
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = QCompleter(self.combo.model(), self.combo)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.combo.setCompleter(completer)
        self.combo.activated.connect(self._combo_activated)
        # The popup reports a string or a model index depending on the overload: take both.
        completer.activated[str].connect(self._load_match)  # type: ignore[index]
        completer.activated[QModelIndex].connect(  # type: ignore[index]
            lambda i: self._load_match(str(i.data()))
        )
        line = self.combo.lineEdit()

        if line is not None:
            line.setPlaceholderText("Search scenarios")
            line.returnPressed.connect(lambda: self._combo_activated(-1))

        self.start_button = QPushButton("Start")
        self.start_button.setToolTip("Start the scenario, or run its next step")
        self.start_button.clicked.connect(self.controller.primary)
        self.previous_button = QPushButton("Previous")
        self.previous_button.setToolTip("Go back one step")
        self.previous_button.clicked.connect(self.controller.previous)
        # One row per step; the current step expands to show its action and explanation cues.
        self.steps = QTreeWidget()
        self.steps.setToolTip("Click a step to go to it")
        self.steps.setHeaderHidden(True)
        self.steps.setColumnCount(1)
        self.steps.setIndentation(14)
        self.steps.setWordWrap(True)
        self.steps.itemClicked.connect(self._step_clicked)
        self.autoplay_box = QCheckBox("Autoplay")
        self.autoplay_box.toggled.connect(self._autoplay_changed)
        self.explanations_box = QCheckBox("Show explanations")
        self.explanations_box.setObjectName("scenarioExplanations")
        self.explanations_box.setToolTip("Show the action and explanation tips")
        self.explanations_box.toggled.connect(self._cues_toggled)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.25, 8.0)
        self.speed.setSingleStep(0.25)
        self.speed.setValue(1.0)
        self.speed.setSuffix("x")
        self.speed.valueChanged.connect(self._autoplay_changed)
        # NOTE: The label already shows the whole question.
        self.question = QLabel()
        self.question.setWordWrap(True)
        self.yes_button = QPushButton("Yes")
        self.yes_button.setToolTip("Answer yes to the question above")
        self.yes_button.clicked.connect(lambda: self.controller.answer(True))
        self.no_button = QPushButton("No")
        self.no_button.setToolTip("Answer no to the question above")
        self.no_button.clicked.connect(lambda: self.controller.answer(False))
        self.grip = _Grip(self)
        self.grip.resized.connect(self._resize_by)

        # NOTE: Qt would show this container's tooltip over every child that has none.
        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(6, 0, 6, 4)
        buttons = QHBoxLayout()
        buttons.addWidget(self.previous_button)
        buttons.addWidget(self.start_button)
        auto = QHBoxLayout()
        auto.addWidget(self.autoplay_box)
        auto.addWidget(self.speed)
        answer = QHBoxLayout()
        answer.addWidget(self.yes_button)
        answer.addWidget(self.no_button)
        # NOTE: This only lays out the two answer buttons, which have their own tooltips.
        self.answer_row = QWidget()
        self.answer_row.setLayout(answer)
        answer.setContentsMargins(0, 0, 0, 0)

        for widget in (self.combo,):
            body.addWidget(widget)

        body.addWidget(self.steps, 1)
        body.addLayout(buttons)
        body.addLayout(auto)
        body.addWidget(self.question)
        body.addWidget(self.answer_row)
        body.addWidget(self.explanations_box)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(self.handle)
        header.addWidget(self.title, 1)
        self.close_button = QPushButton("\u2715")
        self.close_button.setFixedSize(_HANDLE_SIZE - 6, _HANDLE_SIZE - 6)
        self.close_button.setFlat(True)
        self.close_button.setToolTip("Close")
        self.close_button.clicked.connect(self._close_clicked)
        header.addWidget(self.close_button)
        header.addStretch(0)  # keeps the kebab at the left when the title is hidden
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        root.addLayout(header)
        root.addWidget(self.body, 1)
        # With the body hidden (collapsed, or mid-animation) this absorbs the spare height, so the
        # header, and the kebab in it, stays pinned to the top-left corner instead of floating to
        # the middle of the growing or shrinking window.
        root.addStretch(0)
        self.grip.raise_()

        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(self._maybe_collapse)
        self._animation = QPropertyAnimation(self, b"geometry", self)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._on_animation_done: Callable[[], None] | None = None
        self._animation.finished.connect(self._animation_finished)
        self._tick_timer: QTimer | None = None

        if tick_ms > 0:
            self._tick_timer = QTimer(self)
            self._tick_timer.timeout.connect(lambda: self.controller.tick(tick_ms / 1000))
            self._tick_timer.start(tick_ms)

        self.controller.subscribe(self.refresh)
        self._edges: Qt.Edge = Qt.Edge(0)
        self._press: QPoint | None = None
        self._press_geometry = QRect()
        self._moving = False
        self._install_pointer_handling()
        self.refresh()

    # ------------------------------------------------------------------ commands

    def _close_clicked(self) -> None:
        self._collapse_timer.stop()
        self.hide()
        self.closed.emit()

    def _combo_activated(self, index: int) -> None:
        if self._syncing:
            return

        self._load_match(self.combo.itemText(index) if index >= 0 else self.combo.currentText())

    def _load_match(self, text: str) -> None:
        """Load the scenario named ``text`` (exact, else the best match)."""
        if self._syncing:
            return

        if not self.controller.load_match(text):
            self.title.setToolTip(f"No scenario matches {text.strip()!r}")

    def _scenario_names(self) -> list[str]:
        return [self.combo.itemText(i) for i in range(self.combo.count())]

    def _step_clicked(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        step = item.parent() or item
        self.controller.jump_to_step(self.steps.indexOfTopLevelItem(step))

    def _autoplay_changed(self, *_: object) -> None:
        if self._syncing:
            return

        self.controller.set_autoplay(self.autoplay_box.isChecked(), self.speed.value())

    def _cues_toggled(self, enabled: bool) -> None:
        if self._syncing or enabled == self.show_cues:
            return

        with span("clew.overlay.set_explanations", clew_enabled=enabled):
            state_change("overlay.explanations", self.show_cues, enabled)
            self.show_cues = enabled
            self.cues_changed.emit(enabled)
            self.refresh()

    # ------------------------------------------------------------------ rendering

    def refresh(self) -> None:
        """Re-render from the controller's view (also called when the player reports a change)."""
        state = self.player.state()
        view = self.controller.view()
        self._syncing = True

        try:
            self._render(view)
        finally:
            self._syncing = False

        self.state_changed.emit(state)

    def _render_steps(self, view: OverlayView) -> None:
        """Rebuild the step tree and keep the current step selected."""
        self.steps.clear()
        current_item: QTreeWidgetItem | None = None

        for row in view.steps:
            item = QTreeWidgetItem([f"{_MARKS.get(row.status, '')} {row.title}"])
            self.steps.addTopLevelItem(item)

            for cue in row.cues if self.show_cues else ():
                text = f"{cue.label}: {cue.text}  ({cue.target})"
                child = QTreeWidgetItem([text])
                child.setForeground(0, QBrush(QColor(cue.color)))
                child.setToolTip(0, text)
                item.addChild(child)

            item.setExpanded(row.expanded)

            if row.current:
                current_item = item

        if current_item:
            self.steps.setCurrentItem(current_item)

    def _render(self, view: OverlayView) -> None:
        names = list(view.scenarios)

        if names != self._scenario_names():
            typed = self.combo.currentText()
            self.combo.clear()
            self.combo.addItems(names)
            self.combo.setCurrentText(typed)

        if view.scenario is not None and self.combo.currentText() != view.scenario:
            self.combo.setCurrentText(view.scenario)

        self.title.setText(view.title)
        self.start_button.setText(view.primary_label)
        self.start_button.setEnabled(view.primary_enabled)
        self.previous_button.setEnabled(view.previous_enabled)

        self._render_steps(view)

        self.autoplay_box.setChecked(view.autoplay)
        self.speed.setValue(view.speed)
        self.explanations_box.setChecked(self.show_cues)

        asking = view.question is not None
        self.question.setVisible(asking)
        self.answer_row.setVisible(asking)
        self.question.setText(view.question or "")
        # No status bar: it was noise. The player's message is still available on hover. Without
        # one, show the full title, which a narrow window cuts off.
        self.title.setToolTip(view.message or view.title)

    # ------------------------------------------------------------------ collapse / expand

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: DC04 - Qt override
        """Note that the pointer is inside and cancel a pending collapse."""
        self._inside = True
        self._collapse_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: DC04 - Qt override
        """Start the collapse timer when the pointer leaves an expanded overlay."""
        self._inside = False

        if not self.collapsed:
            self._collapse_timer.start(self.collapse_delay_ms)

        super().leaveEvent(event)

    def _maybe_collapse(self) -> None:
        if self.collapsed or self._busy():
            return

        self.collapse()

    def _busy(self) -> bool:
        """True while the user is clearly still using it, so it must not fold away."""
        if self._inside or self.geometry().contains(QCursor.pos()):
            return True  # the pointer is over it (a popup window also steals the Leave event)

        completer = self.combo.completer()
        popups = [self.combo.view(), completer.popup() if completer is not None else None]

        if any(popup is not None and popup.isVisible() for popup in popups):
            return True

        line = self.combo.lineEdit()

        return line is not None and line.hasFocus()  # typing in the search box

    def collapse(self) -> None:
        """Animate down to the single handle, remembering position and size."""
        # A repeated request must preserve the original window geometry.
        if self.collapsed:  # colint: ignore[API-001]
            return

        self.collapsed = True
        self.saved_geometry = self.geometry()
        # Hide the content before shrinking: squeezing the live layout into a shrinking native
        # window leaves it drawn overlapped (seen on Windows), and the window stops shrinking.
        self.body.hide()
        self.title.hide()
        self.close_button.hide()
        self.grip.hide()
        self.setMinimumSize(0, 0)
        target = QRect(self.geometry().topLeft(), QSize(_HANDLE_SIZE, _HANDLE_SIZE))
        self._animate(target, self._finish_collapse)

    def _finish_collapse(self) -> None:
        self.update()

    def expand(self) -> None:
        """Animate back open at the saved position and size."""
        # The handle also receives clicks while the overlay is open.
        if not self.collapsed:  # colint: ignore[API-001]
            return

        self.collapsed = False
        # Grow the empty window first, then show the content at its final size.
        self._animate(self.saved_geometry, self._finish_expand)

    def _finish_expand(self) -> None:
        self.body.show()
        self.title.show()
        self.close_button.show()
        self.grip.show()
        self.grip.raise_()
        self.setMinimumSize(260, 220)
        self.grip.move(self.width() - self.grip.width(), self.height() - self.grip.height())

    def _animate(self, target: QRect, done: Callable[[], None]) -> None:
        self._animation.stop()
        self._on_animation_done = done

        if self.animation_ms <= 0:
            self.setGeometry(target)
            self._animation_finished()

            return

        self._animation.setDuration(self.animation_ms)
        self._animation.setStartValue(self.geometry())
        self._animation.setEndValue(target)
        self._animation.start()

    def _animation_finished(self) -> None:
        done, self._on_animation_done = self._on_animation_done, None

        if done is not None:
            done()

    # ------------------------------------------------- resize from any edge, drag from anywhere

    def _install_pointer_handling(self) -> None:
        for widget in [self, *self.findChildren(QWidget)]:
            widget.setMouseTracking(True)
            widget.installEventFilter(self)

    def _edges_at(self, pos: QPoint) -> Qt.Edge:
        """Which window edges ``pos`` (overlay coordinates) is within ``_EDGE`` pixels of."""
        edges = Qt.Edge(0)

        if pos.x() <= _EDGE:
            edges |= Qt.Edge.LeftEdge

        if pos.x() >= self.width() - _EDGE:
            edges |= Qt.Edge.RightEdge

        if pos.y() <= _EDGE:
            edges |= Qt.Edge.TopEdge

        if pos.y() >= self.height() - _EDGE:
            edges |= Qt.Edge.BottomEdge

        return edges

    @staticmethod
    def _edge_cursor(edges: Qt.Edge) -> Qt.CursorShape | None:
        horizontal = bool(edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge))
        vertical = bool(edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge))

        if horizontal and vertical:
            diagonal = bool(edges & Qt.Edge.LeftEdge) == bool(edges & Qt.Edge.TopEdge)

            return Qt.CursorShape.SizeFDiagCursor if diagonal else Qt.CursorShape.SizeBDiagCursor

        if horizontal:
            return Qt.CursorShape.SizeHorCursor

        return Qt.CursorShape.SizeVerCursor if vertical else None

    def _draggable(self, widget: QObject) -> bool:
        """Plain background and labels move the window; controls, lists and the kebab/grip don't."""
        if isinstance(widget, _Handle | _Grip):
            return False

        parent = widget.parentWidget() if isinstance(widget, QWidget) else None

        while parent is not None and parent is not self:  # e.g. a list's viewport
            if isinstance(parent, QAbstractScrollArea | QAbstractSpinBox | QComboBox):
                return False

            parent = parent.parentWidget()

        return type(widget) in (PlayerOverlay, QWidget, QLabel) or isinstance(widget, PlayerOverlay)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: DC04 - Qt override
        """Handle mouse events on the overlay's widgets to drag and resize it."""
        kind = event.type()

        if self.collapsed or not isinstance(event, QMouseEvent) or not isinstance(watched, QWidget):
            return super().eventFilter(watched, event)

        here = event.globalPosition().toPoint()
        local = self.mapFromGlobal(here)

        if kind == QEvent.Type.MouseMove:
            if self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self._pointer_drag(here)

                return True

            shape = self._edge_cursor(self._edges_at(local))

            if shape is not None:
                self.setCursor(shape)
            else:
                self.unsetCursor()
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            edges = self._edges_at(local)

            if edges or self._draggable(watched):
                self._edges, self._press = edges, here
                self._press_geometry = self.geometry()
                self._moving = not edges

                return bool(
                    edges
                )  # edge presses are ours; background presses still reach the child
        elif kind == QEvent.Type.MouseButtonRelease and self._press is not None:
            self._press = None
            self._edges = Qt.Edge(0)

        return super().eventFilter(watched, event)

    def _dragged_geometry(self, delta: QPoint) -> QRect:
        """Move or resize the pressed geometry by ``delta``, keeping the minimum size."""
        geometry = QRect(self._press_geometry)

        if self._moving:
            geometry.translate(delta)
        else:
            minimum = self.minimumSize()

            if self._edges & Qt.Edge.RightEdge:
                geometry.setWidth(max(minimum.width(), geometry.width() + delta.x()))

            if self._edges & Qt.Edge.BottomEdge:
                geometry.setHeight(max(minimum.height(), geometry.height() + delta.y()))

            if self._edges & Qt.Edge.LeftEdge:
                width = max(minimum.width(), geometry.width() - delta.x())
                geometry.setLeft(geometry.right() + 1 - width)

            if self._edges & Qt.Edge.TopEdge:
                height = max(minimum.height(), geometry.height() - delta.y())
                geometry.setTop(geometry.bottom() + 1 - height)

        return geometry

    def _pointer_drag(self, here: QPoint) -> None:
        if self._press is None:
            raise RuntimeError("A pointer drag needs a press to start from.")

        geometry = self._dragged_geometry(here - self._press)

        self.setGeometry(geometry)

    def _drag(self, delta: QPoint) -> None:
        self.move(self.pos() + delta)

        if self.collapsed:
            self.saved_geometry.moveTopLeft(self.pos())

    def _resize_by(self, delta: QPoint) -> None:
        if self.collapsed:
            return

        minimum = self.minimumSize()
        self.resize(
            max(minimum.width(), self.width() + delta.x()),
            max(minimum.height(), self.height() + delta.y()),
        )

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: DC04 - Qt override
        """Keep the resize grip in the lower-right corner."""
        super().resizeEvent(event)
        self.grip.move(self.width() - self.grip.width(), self.height() - self.grip.height())
        self.grip.raise_()
