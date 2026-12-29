"""Exercise the reusable QML card with a host-independent Qt engine."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from checks import records

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Protocol

    from PySide6.QtCore import QPoint, Qt, SignalInstance
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtWidgets import QWidget
    from pytestqt.qtbot import QtBot

    from clew.model import Step
    from clew.planning import Plan

    class QmlSignalItem(QQuickItem):
        """The QML signals of the plan card that the tests connect to."""

        accepted: SignalInstance
        clicked: SignalInstance
        rejectionRequested: SignalInstance
        recoveryRequested: SignalInstance

    class TypedQtBot(Protocol):
        """The ``QtBot`` input methods that have no usable type stubs."""

        def mouseMove(self, widget: QWidget, *, pos: QPoint) -> None:
            """Move the mouse to ``pos`` on ``widget``."""

        def keyClick(self, widget: QWidget, key: Qt.Key) -> None:
            """Press and release ``key`` on ``widget``."""

        def mousePress(self, widget: QWidget, button: Qt.MouseButton, *, pos: QPoint) -> None:
            """Press a mouse button at ``pos``."""

        def mouseRelease(self, widget: QWidget, button: Qt.MouseButton, *, pos: QPoint) -> None:
            """Release a mouse button at ``pos``."""


import os
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QAccessible
from PySide6.QtQml import QJSValue
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtTest import QTest

from clew.qt import QML_IMPORT_DIR
from test_plan_review import chain_plan
from test_plan_views import Views, setup_plan

if TYPE_CHECKING:
    Card = tuple[QQuickWidget, QQuickItem, list[tuple[str, dict[str, object]]]]


@pytest.fixture
def card(qtbot: QtBot, tmp_path: Path, request: pytest.FixtureRequest) -> Card:
    """Load a plan card, plain or inside a list, and record its signals."""
    source = tmp_path / "Plan.qml"
    scrolling = getattr(request, "param", False)
    body = "PlanCard { expanded: true }"

    if scrolling:
        body = """ListView {
            clip: true
            model: 1
            delegate: PlanCard {
                width: ListView.view.width
                height: implicitHeight
                expanded: true
            }
        }"""

    source.write_text(f"import QtQuick\nimport ClewKit 1.0\n{body}\n", encoding="utf-8")
    # NOTE: This only hosts QML. The controls inside it have their own tooltips.
    view = QQuickWidget()
    qtbot.addWidget(view)
    view.engine().addImportPath(str(QML_IMPORT_DIR))
    view.resize(380, 640)
    view.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(source)))
    assert view.status() == QQuickWidget.Status.Ready, [e.toString() for e in view.errors()]
    root = view.rootObject()
    calls = []

    def record(name: str, args: QJSValue) -> None:
        calls.append((name, args.toVariant() if isinstance(args, QJSValue) else args))

    view.show()
    qtbot.waitExposed(view)

    if scrolling:
        qtbot.waitUntil(lambda: find(root, "planReview") is not None)
        review = _required(root, "planReview")
        assert review is not None
        root = review

    root.toolRequested.connect(record)  # type: ignore[attr-defined]  # QML signal

    return view, root, calls


def _shown_plan(*outcomes: object, current: int | None = None) -> dict[str, object]:
    return {
        "phase": "running",
        "status": "active" if current else "done",
        "request": "Open the latest version",
        "steps": [
            {"number": i, "text": f"Open panel {i}", "progress": outcome}
            for i, outcome in enumerate(outcomes, 1)
        ],
        "current_step": current,
        "supports_previews": True,
        "supports_views": True,
        "explanation_mode": False,
        "viewed_steps": [2],
    }


def find(item: QQuickItem, name: str) -> QQuickItem | None:
    """Find the visible item named ``name`` at or below ``item``."""
    if item.objectName() == name and item.isVisible():
        return item

    for child in item.childItems():
        if result := find(child, name):
            return result

    return None


def _required(item: QQuickItem, name: str) -> QQuickItem:
    control = find(item, name)
    assert control is not None, name

    return control


def click(qtbot: QtBot, view: QQuickWidget, name: str) -> None:
    """Left-click the enabled control named ``name``."""
    # Give Qt a frame to lay out controls after a plan or the selected step changes.
    qtbot.wait(35)
    target = _required(view.quickWindow().contentItem(), name)
    assert target is not None and target.isEnabled(), name
    centre = target.mapToScene(QPointF(target.width() / 2, target.height() / 2)).toPoint()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=centre)


@pytest.mark.parametrize("card", [True], indirect=True)
def test_navigation_stays_visible_when_scrolling_expanded_plan(qtbot: QtBot, card: Card) -> None:
    """Keep navigation reachable while scrolling a long expanded card."""
    view, root, calls = card
    viewport = view.rootObject()
    root.setProperty("plan", _shown_plan(*(["ran"] * 24), current=3))
    qtbot.waitUntil(lambda: viewport.property("contentHeight") > viewport.height() + 300)

    position = _required(root, "stepPosition")
    assert "Open panel 2" == position.property("helpText")
    root.setProperty("expanded", False)
    assert "Open panel 2" == position.property("helpText")
    root.setProperty("expanded", True)
    qtbot.wait(35)
    viewport.setProperty("contentY", viewport.property("contentY") + 300)
    qtbot.waitUntil(lambda: abs(position.mapToItem(viewport, QPointF()).y()) < 25)

    click(qtbot, view, "previousStep")
    assert [("view_plan_step", {"step": 1})] == calls
    assert "Open panel 1" == position.property("helpText")
    click(qtbot, view, "advanceButton")
    assert ("view_plan_step", {"step": 2}) == calls[-1]
    assert "Open panel 2" == position.property("helpText")


def test_auto_continue_tracks_session_preference_and_card_clicks(qtbot: QtBot, card: Card) -> None:
    """Synchronize the automatic continuation control with the session preference."""
    view, root, calls = card
    tools, _, _, _ = setup_plan(None)
    tools.propose_plan("walk")
    root.setProperty("plan", tools.show_plan())
    toggle = _required(root, "autoContinueAfterWait")
    assert "Auto-Continue" == toggle.property("text")
    assert not toggle.property("checked")
    tools.call("configure_auto_continue", {"auto_continue_after_wait": True})
    root.setProperty("plan", tools.show_plan())
    assert toggle.property("checked")
    click(qtbot, view, "autoContinueAfterWait")
    assert [("configure_auto_continue", {"auto_continue_after_wait": False})] == calls
    tools.call(*calls[0])
    tools.approve_plan()
    root.setProperty("plan", tools.show_plan())
    assert not toggle.property("checked")


def test_navigation_executes_each_step_and_completes_on_the_last(qtbot: QtBot, card: Card) -> None:
    """Run each step once through the navigation bar and finish on the last."""
    view, root, calls = card
    tools, _, ran, _ = setup_plan(None)
    tools.propose_plan("walk")
    tools.approve_plan()
    root.setProperty("plan", tools.show_plan())

    def assert_position(number: int) -> None:
        assert f"Step {number} of 4" == _required(root, "stepPosition").property("text")
        assert _required(root, "previousStep").isEnabled() == (number > 1)

        for i in range(1, 5):
            title = _required(root, f"stepTitle_{i}")
            assert title.property("font").bold() == (i == max(1, number))

    assert_position(0)
    qtbot.waitUntil(lambda: _required(root, "advanceButton").property("text") == "Start")
    assert "Current" == _required(root, "progress_1").property("statusText")

    for i, step_id in enumerate(("sa", "sb", "sc", "sd"), 1):
        click(qtbot, view, "advanceButton")
        assert calls == [("advance_plan", {})] * i
        assert_position(i - 1)
        assert len(ran) == i - 1
        tools.advance_plan()
        root.setProperty("plan", tools.show_plan())
        assert_position(i)
        assert ran[-1] == step_id and len(ran) == i
        assert "Ran" == _required(root, f"progress_{i}").property("statusText")

        if i < 4:
            assert "Next" == _required(root, "advanceButton").property("text")
            badge = _required(root, f"progress_{i + 1}")
            assert "Next" == badge.property("statusText")
            assert "Press Next to run this step." == badge.property("helpText")

    assert "Complete" == _required(root, "planStage").property("text")
    assert not _required(root, "advanceButton").isEnabled()


@pytest.mark.parametrize("complete", [False, True])
def test_navigation_restores_backwards_and_views_forwards(
    qtbot: QtBot, card: Card, complete: bool
) -> None:
    """Restore earlier views and preview later ones through card navigation."""
    view, root, calls = card
    views = Views()

    def preview(step: Step) -> None:
        views.current += f"/{step.id}"

    tools, _, ran, _ = setup_plan(views, preview=preview)
    tools.propose_plan("walk")
    tools.approve_plan()
    count = 4 if complete else 3

    for _ in range(count):
        tools.advance_plan()

    initial = tools.show_plan()
    root.setProperty("plan", initial)

    def navigate(button: str, tool: str, number: int, screen: str) -> None:
        click(qtbot, view, button)
        assert (tool, {"step": number}) == calls[-1]
        updated = tools.call(*calls[-1])
        root.setProperty("plan", updated)
        assert root.property("selectedStep") == number
        assert updated["current_step"] == initial["current_step"]
        assert updated["steps"] == initial["steps"]
        assert views.current == screen

    earlier, back, latest = ran[-3:]
    navigate("previousStep", "restore_plan_view", count - 1, back)
    navigate("previousStep", "restore_plan_view", count - 2, earlier)
    assert "Next" == _required(root, "advanceButton").property("text")
    navigate("advanceButton", "view_plan_step", count - 1, f"{earlier}/{back}")
    navigate("advanceButton", "view_plan_step", count, f"{earlier}/{back}/{latest}")

    tools.call("configure_navigation", {"previous_step_action": "view"})
    root.setProperty("plan", tools.show_plan())
    navigate("previousStep", "view_plan_step", count - 1, f"{earlier}/{back}/{latest}/{back}")
    assert len(ran) == count


def test_previous_uses_a_preview_when_the_step_has_no_run_snapshot(
    qtbot: QtBot, card: Card
) -> None:
    """Fall back to a preview when the previous step has no execution snapshot."""
    view, root, calls = card
    root.setProperty("plan", _shown_plan("ran", "ran", "ran", "ran"))
    click(qtbot, view, "previousStep")
    click(qtbot, view, "previousStep")
    assert [("view_plan_step", {"step": 3}), ("restore_step_view", {"step": 2})] == calls


def test_proposal_navigation_is_disabled_and_below_approve(qtbot: QtBot, card: Card) -> None:
    """Keep proposal navigation below approval and inactive before acceptance."""
    _, root, _ = card
    tools, _, _, _ = setup_plan(None, explain=lambda _: None)
    tools.propose_plan("walk")
    root.setProperty("plan", tools.show_plan())

    previous = _required(root, "previousStep")
    advance = _required(root, "advanceButton")
    approve = _required(root, "approveButton")
    explanation = _required(root, "explanationMode")

    for button in (previous, advance):
        assert not button.isEnabled()
        assert "Approve the plan" in button.property("help")

    def top(item: QQuickItem) -> float:
        return item.mapToItem(root, QPointF()).y()

    qtbot.waitUntil(lambda: top(approve) < top(previous) < top(explanation))


def _deferred_shot_plan() -> Plan:
    """Build two independent steps that share one deferred shot value."""
    original = chain_plan()
    first, second, *_ = original.steps
    assert first.step is not None and second.step is not None
    first = replace(first, step=replace(first.step, action='Open shot "<shot>"'))
    second = replace(
        second,
        step=replace(second.step, action='Show "<shot>"', requires=frozenset()),
    )

    return replace(
        original,
        steps=(first, second),
        intents=original.intents[:2],
        deferred_slots=frozenset({"shot"}),
    )


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("retry", ["previousStep", "continue_1"])
def test_retry_reopens_a_skipped_step_for_inline_input(
    qtbot: QtBot, card: Card, retry: str
) -> None:
    """Let the user retry a skipped step by supplying an inline value."""
    view, root, calls = card
    tools, _, ran, _ = setup_plan(None, plan=_deferred_shot_plan())
    tools.propose_plan("walk")
    tools.approve_plan()
    tools.advance_plan()
    root.setProperty("plan", tools.show_plan())
    assert find(root, "slot_shot") is not None
    click(qtbot, view, "answerPlanYes")
    assert ("answer_plan", {"yes": True}) == calls[-1]
    tools.answer_plan(yes=True)
    root.setProperty("plan", tools.show_plan())
    assert "Skipped" == _required(root, "progress_1").property("statusText")
    assert find(root, "slot_shot") is None

    if retry == "previousStep":
        click(qtbot, view, "advanceButton")
        assert ("advance_plan", {}) == calls[-1]
        tools.advance_plan()
        root.setProperty("plan", tools.show_plan())
        click(qtbot, view, "expandPlan")
        assert "Step 2 of 2" == _required(root, "stepPosition").property("text")
    else:
        click(qtbot, view, "stepMenu_1")
        window = view.quickWindow().contentItem()
        qtbot.waitUntil(lambda: find(window, retry) is not None)
        assert "Retry" == _required(window, retry).property("text")

    click(qtbot, view, retry)
    assert ("continue_at_step", {"step": 1}) == calls[-1]
    tools.continue_at_step(step=1)
    root.setProperty("plan", tools.show_plan())
    assert "Step 1 of 2" == _required(root, "stepPosition").property("text")
    field = _required(root, "slot_shot")
    assert field is not None and field.isEnabled()
    field.setProperty("text", "sh0060")
    cast("QmlSignalItem", field).accepted.emit()
    assert ("set_slots", {"values": {"shot": "sh0060"}}) == calls[-1]
    tools.set_slots([("shot", "sh0060")])
    shown = tools.show_plan()
    assert {"shot": "sh0060"} == shown["bindings"]
    assert "ran" == records(shown["steps"])[0]["progress"]
    assert ["sa"] == ran


def _independent_second_step_plan() -> tuple[Plan, Step]:
    """Build the chain plan with a second step that needs no earlier result."""
    plan = chain_plan()
    first, second, *later = plan.steps
    assert second.step
    independent = replace(second, step=replace(second.step, requires=frozenset()))

    return replace(plan, steps=(first, independent, *later)), second.step


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_manual_progress_updates_a_later_badge_without_advancing_the_card(card: Card) -> None:
    """Update a later completion badge without moving the current step."""
    _, root, calls = card
    plan, second = _independent_second_step_plan()
    tools, facts, ran, _ = setup_plan(Views(), plan=plan)
    tools.propose_plan("walk")
    tools.approve_plan()
    root.setProperty("plan", tools.show_plan())
    facts.update(second.results_in)
    tools.external_update()
    shown = tools.show_plan()
    assert [0, 2] == shown["saved_views"]
    root.setProperty("plan", shown)
    assert "Current" == _required(root, "progress_1").property("statusText")
    assert "Verified" == _required(root, "progress_2").property("statusText")
    assert not calls and not ran


def test_an_already_satisfied_step_shows_as_verified(qtbot: QtBot, card: Card) -> None:
    """Show observed completion as verified rather than executed."""
    view, root, _ = card
    original = chain_plan()
    views = Views()
    tools, facts, ran, _ = setup_plan(views)
    assert original.steps[0].step is not None
    facts.update(original.steps[0].step.results_in)
    tools.propose_plan("walk")
    tools.approve_plan()
    views.current = "already complete"
    tools.advance_plan()
    shown = tools.show_plan()
    assert [0, 1] == shown["saved_views"]
    root.setProperty("plan", shown)

    badge = _required(root, "progress_1")
    assert "Verified" == badge.property("statusText")
    view.resize(650, 640)
    qtbot.waitUntil(lambda: badge.property("text") == "✓  Verified")
    assert "already complete" in badge.property("helpText")
    assert not ran


@pytest.mark.parametrize("card", [True], indirect=True)
@pytest.mark.parametrize("dismiss_with", ["outside click", "menu button"])
def test_step_menu_dismisses_on_first_open(qtbot: QtBot, card: Card, dismiss_with: str) -> None:
    """Allow the step menu to be dismissed the first time it opens."""
    view, root, calls = card
    root.setProperty("plan", _shown_plan("pending", current=1))
    window = view.quickWindow().contentItem()

    click(qtbot, view, "stepMenu_1")
    qtbot.waitUntil(lambda: find(window, "view_1") is not None)

    if dismiss_with == "outside click":
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(5, view.height() - 5))
    else:
        click(qtbot, view, "stepMenu_1")

    qtbot.waitUntil(lambda: find(window, "view_1") is None)
    assert not calls

    click(qtbot, view, "stepMenu_1")
    click(qtbot, view, "view_1")
    assert [("view_plan_step", {"step": 1})] == calls
    qtbot.waitUntil(lambda: find(window, "view_1") is None)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_collapsed_plan_hides_explanation_controls_and_step_text(qtbot: QtBot, card: Card) -> None:
    """Hide explanatory details when the user collapses the plan."""
    view, root, calls = card
    plan = _shown_plan("ran", "ran", "pending", current=3)
    records(plan["steps"])[0]["text"] = 'the user picks "ORBIT"'
    root.setProperty("plan", plan)
    click(qtbot, view, "stepMenu_1")
    click(qtbot, view, "view_1")
    assert find(root, "explanationMode") is not None
    assert 'the user picks "ORBIT"' == _required(root, "stepInView").property("text")
    assert 'the user picks "ORBIT"' == _required(root, "stepPosition").property("helpText")
    click(qtbot, view, "expandPlan")
    position = _required(root, "stepPosition")
    assert "Viewing step 1 of 3" == position.property("text")
    assert 'the user picks "ORBIT"' == position.property("helpText")

    for name in ("explanationMode", "stepInView", "step_1"):
        assert find(root, name) is None

    assert [("view_plan_step", {"step": 1})] == calls


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("run_view", [False, True])
def test_view_and_restore_select_the_step_in_the_bar(
    qtbot: QtBot, card: Card, run_view: bool
) -> None:
    """Update the navigation selection after viewing or restoring a step."""
    view, root, calls = card
    plan = _shown_plan("ran", "ran", "ran", "pending", current=4)
    plan["saved_views"] = [0, 1, 2, 3] if run_view else [0, 1]
    root.setProperty("plan", plan)
    click(qtbot, view, "stepMenu_1")
    click(qtbot, view, "view_1")
    assert 1 == root.property("selectedStep")
    click(qtbot, view, "stepMenu_2")
    click(qtbot, view, "restore_2")
    assert 2 == root.property("selectedStep")
    assert 4 == root.property("current")
    assert "Viewing step 2 of 4" == _required(root, "stepPosition").property("text")
    restore = "restore_plan_view" if run_view else "restore_step_view"
    assert [("view_plan_step", {"step": 1}), (restore, {"step": 2})] == calls


def test_restore_uses_the_saved_run_view_when_step_was_never_previewed(
    qtbot: QtBot, card: Card
) -> None:
    """Use the saved execution view when a step has never been previewed."""
    view, root, calls = card
    views = Views()
    tools, _, ran, _ = setup_plan(views)
    tools.propose_plan("walk")
    tools.approve_plan()

    for _ in range(4):
        tools.advance_plan()

    shown = tools.show_plan()
    assert shown["saved_views"] == [0, 1, 2, 3, 4] and not shown["viewed_steps"]
    root.setProperty("plan", shown)

    views.current = "detour"
    click(qtbot, view, "stepMenu_2")
    window = view.quickWindow().contentItem()
    qtbot.waitUntil(lambda: find(window, "restore_2") is not None)
    assert "after this step completed" in _required(window, "restore_2").property("helpText")
    click(qtbot, view, "restore_2")
    assert [("restore_plan_view", {"step": 2})] == calls
    restored = tools.call(*calls[0])
    assert "sb" == views.current
    assert restored["steps"] == shown["steps"]
    assert "Step 2 of 4" == _required(root, "stepPosition").property("text")
    assert ["sa", "sb", "sc", "sd"] == ran


def test_completed_step_can_be_marked_for_revision(qtbot: QtBot, card: Card) -> None:
    """Let the user request a correction to a completed step."""
    view, root, calls = card
    root.setProperty("plan", _shown_plan("ran", "ran"))
    rejected: list[int] = []

    def toggle_rejection(step: int) -> None:
        if step in rejected:
            rejected.remove(step)
        else:
            rejected.append(step)

        root.setProperty("rejected", rejected)

    cast("QmlSignalItem", root).rejectionRequested.connect(toggle_rejection)
    assert _required(root, "reject_1").property("checked")
    assert _required(root, "reject_2").property("checked")
    click(qtbot, view, "reject_1")
    click(qtbot, view, "reject_2")
    assert not _required(root, "reject_1").property("checked")
    assert not _required(root, "reject_2").property("checked")
    assert "Rejected" == _required(root, "rejectionBadge_2").property("statusText")
    assert "Ran" == _required(root, "progress_2").property("statusText")
    click(qtbot, view, "reject_2")
    assert _required(root, "reject_2").property("checked")
    assert find(root, "rejectionBadge_2") is None
    click(qtbot, view, "reject_2")
    click(qtbot, view, "reviseButton")
    assert [("revise_plan", {"rejected_steps": [1, 2], "note": ""})] == calls


def test_step_titles_and_badges_share_a_line_when_resized(qtbot: QtBot, card: Card) -> None:
    """Keep step titles and progress badges aligned as the card resizes."""
    view, root, _ = card
    plan = _shown_plan("ran", "ran")

    for step in records(plan["steps"]):
        step["text"] = 'The user opens shot "sh0060" in the selected project'

    root.setProperty("plan", plan)
    root.setProperty("rejected", [2])
    title = _required(root, "stepTitle_1")
    ran = _required(root, "progress_1")
    rejected = _required(root, "rejectionBadge_2")
    rejected_ran = _required(root, "progress_2")
    # The system font can be wider on a scaled Windows desktop.
    wide_view = max(
        550,
        round(
            title.implicitWidth() + rejected.property("fullWidth") + ran.property("fullWidth") + 130
        ),
    )
    view.resize(wide_view, 640)

    qtbot.waitUntil(lambda: ran.property("text") == "✓  Ran" and not title.property("truncated"))
    assert "\u00d7  Rejected" == rejected.property("text")
    assert "✓  Ran" == rejected_ran.property("text")
    red, green = rejected.property("color"), rejected_ran.property("color")
    assert red.red() > red.green() and green.green() > green.red()
    assert rejected.parentItem() == rejected_ran.parentItem()
    assert rejected.x() + rejected.width() < rejected_ran.x()
    badge_y = ran.mapToItem(title.parentItem(), QPointF(0, ran.height() / 2)).y()
    assert title.y() + title.height() / 2 == pytest.approx(badge_y, abs=1)
    wide_width = title.width()

    view.resize(288, 640)
    qtbot.waitUntil(lambda: ran.property("text") == "✓" and rejected.property("text") == "\u00d7")
    assert "✓" == rejected_ran.property("text")

    view.resize(174, 640)
    qtbot.waitUntil(lambda: title.property("truncated") and ran.property("text") == "✓")
    assert "\u00d7" == rejected.property("text")
    assert 1 == title.property("lineCount")
    assert 0 < title.width() < wide_width
    assert '1. The user opens shot "sh0060" in the selected project' == title.property("text")
    previous = _required(root, "previousStep")
    position = _required(root, "stepPosition")
    next_step = _required(root, "advanceButton")
    assert previous.x() + previous.width() <= position.x()
    assert position.width() > 0 and position.x() + position.width() <= next_step.x()

    view.resize(wide_view, 640)
    qtbot.waitUntil(lambda: ran.property("text") == "✓  Ran" and not title.property("truncated"))
    assert "\u00d7  Rejected" == rejected.property("text")
    assert "✓  Ran" == rejected_ran.property("text")


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_collapsed_proposal_shows_the_request_until_expanded(qtbot: QtBot, card: Card) -> None:
    """Identify a collapsed proposal by the original request."""
    view, root, calls = card
    tools, *_ = setup_plan(None)
    tools.propose_plan("walk to the shot")
    root.setProperty("expanded", False)
    root.setProperty("plan", {**tools.show_plan(), "request": "walk to the shot"})
    assert "walk to the shot" == _required(root, "planTitle").property("text")
    assert find(root, "approveButton") is not None
    assert find(root, "step_1") is None and find(root, "reject_1") is None
    click(qtbot, view, "expandPlan")
    assert find(root, "step_1") is not None and find(root, "reject_1") is not None
    assert not calls


@pytest.mark.parametrize("button_name", ["approveButton", "expandPlan"])
def test_plan_button_help_requires_hover_even_when_focused(
    qtbot: QtBot, card: Card, button_name: str
) -> None:
    """Avoid showing button tooltips merely because keyboard focus moved."""
    view, root, _ = card
    root.setProperty("controlClickRunsPlan", True)
    root.setProperty("plan", {**_shown_plan("pending"), "phase": "proposal"})
    button = _required(root, button_name)
    away = QPoint(5, view.height() - 5)
    cast("TypedQtBot", qtbot).mouseMove(view, pos=away)
    view.setFocus()
    button.forceActiveFocus()
    qtbot.waitUntil(lambda: button.hasActiveFocus())

    centre = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
    cast("TypedQtBot", qtbot).mouseMove(view, pos=centre)
    qtbot.waitUntil(lambda: button.property("helpVisible"))
    cast("TypedQtBot", qtbot).mouseMove(view, pos=away)
    qtbot.waitUntil(lambda: not button.property("helpVisible"))
    assert button.hasActiveFocus()


def test_restore_without_a_saved_view_is_disabled_and_explains_why_on_hover(
    qtbot: QtBot, card: Card
) -> None:
    """Explain why restoration is disabled when no view exists."""
    view, root, calls = card
    root.setProperty("plan", {**_shown_plan("pending", current=1), "viewed_steps": []})
    click(qtbot, view, "stepMenu_1")
    window = view.quickWindow().contentItem()
    qtbot.waitUntil(lambda: find(window, "restore_1") is not None)
    restore = _required(window, "restore_1")
    assert not restore.isEnabled()
    assert "No saved view" in restore.property("helpText")
    centre = restore.mapToScene(QPointF(restore.width() / 2, restore.height() / 2)).toPoint()
    cast("TypedQtBot", qtbot).mouseMove(view, pos=centre)
    qtbot.waitUntil(lambda: restore.property("helpVisible"), timeout=2000)
    assert not calls


def test_step_tips_show_only_in_explanation_mode(qtbot: QtBot, card: Card) -> None:
    """Keep step tips hidden unless explanations are enabled."""
    view, root, calls = card
    plan = _shown_plan("pending", current=1)
    records(plan["steps"])[0].update(action_tip="Click the row.", look_tip="Read the badge.")
    root.setProperty("plan", plan)
    assert find(root, "actionTip_1") is None and find(root, "lookTip_1") is None
    click(qtbot, view, "explanationMode")
    assert [("set_explanation_mode", {"enabled": True})] == calls
    root.setProperty("plan", {**plan, "explanation_mode": True})
    assert "Click the row." == _required(root, "actionTip_1").property("text")
    assert "Read the badge." == _required(root, "lookTip_1").property("text")


def test_correction_is_kept_until_a_revision_is_applied(qtbot: QtBot, card: Card) -> None:
    """Retain the user's correction until the replacement revision succeeds."""
    _, root, calls = card
    plan = {**_shown_plan("pending", "pending"), "phase": "proposal", "revision": 0}
    root.setProperty("plan", plan)
    root.setProperty("rejected", [2])
    note = _required(root, "planNote")
    note.setProperty("text", " Try another way. ")
    assert not _required(root, "approveButton").isEnabled()
    cast("QmlSignalItem", _required(root, "reviseButton")).clicked.emit()
    assert [("revise_plan", {"rejected_steps": [2], "note": "Try another way."})] == calls
    # The host may answer with the same revision when it needs more detail.
    root.setProperty("plan", {**plan, "guidance": "Add more detail."})
    assert " Try another way. " == note.property("text")
    root.setProperty("rejected", [])
    root.setProperty("plan", {**plan, "revision": 1})
    assert "" == note.property("text")
    assert _required(root, "approveButton").isEnabled()


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_version_arrows_switch_the_whole_card(qtbot: QtBot, card: Card) -> None:
    """Switch all displayed plan fields together when browsing revisions."""
    view, root, calls = card
    gaps = [{"step": 1, "slots": ["panel"]}]
    first = {
        **_shown_plan("pending"),
        "phase": "proposal",
        "guidance": "Choose a panel.",
        "gaps": gaps,
        "bindings": {"panel": "First panel"},
    }
    second = {**_shown_plan("ran", "pending", current=2), "question": "Is the panel open?"}
    third = {
        **_shown_plan("ran", "ran", "pending", current=3),
        "auto_continue_after_wait": False,
        "gaps": gaps,
        "bindings": {"panel": "Third panel"},
    }

    root.setProperty("plan", first)
    assert "Plan v1" == _required(root, "planVersion").property("text")
    assert find(root, "previousPlanVersion") is None
    assert find(root, "nextPlanVersion") is None

    root.setProperty("plan", second)
    root.setProperty("earlierVersions", [first])
    assert "Plan v2" == _required(root, "planVersion").property("text")
    click(qtbot, view, "previousPlanVersion")
    assert "Plan v1" == _required(root, "planVersion").property("text")

    root.setProperty("plan", third)
    root.setProperty("earlierVersions", [first, second])
    assert "Plan v3" == _required(root, "planVersion").property("text")
    assert find(root, "stepTitle_3") is not None
    assert find(root, "autoContinueAfterWait") is not None
    assert not _required(root, "nextPlanVersion").isEnabled()
    _required(root, "planNote").setProperty("text", "Keep this correction")
    _required(root, "slot_panel").setProperty("text", "Unsubmitted panel")

    click(qtbot, view, "previousPlanVersion")
    assert "Plan v2" == _required(root, "planVersion").property("text")
    assert find(root, "stepTitle_3") is None
    assert "Ran" == _required(root, "progress_1").property("statusText")
    assert "Is the panel open?" == _required(root, "planQuestion").property("text")
    assert find(root, "answerPlanYes") is None
    assert find(root, "autoContinueAfterWait") is None

    click(qtbot, view, "previousPlanVersion")
    assert "Plan v1" == _required(root, "planVersion").property("text")
    assert not _required(root, "previousPlanVersion").isEnabled()
    assert find(root, "stepTitle_2") is None
    assert "Choose a panel." == _required(root, "planGuidance").property("text")
    assert find(root, "approveButton") is None
    assert not _required(root, "reject_1").isEnabled()
    assert find(root, "planNote") is None
    assert "First panel" == _required(root, "slot_panel").property("text")
    assert not _required(root, "slot_panel").isEnabled()

    click(qtbot, view, "nextPlanVersion")
    click(qtbot, view, "nextPlanVersion")
    assert "Plan v3" == _required(root, "planVersion").property("text")
    assert find(root, "stepTitle_3") is not None
    assert "Keep this correction" == _required(root, "planNote").property("text")
    assert "Unsubmitted panel" == _required(root, "slot_panel").property("text")
    assert _required(root, "advanceButton").isEnabled()

    click(qtbot, view, "previousPlanVersion")
    root.setProperty("plan", {**third, "current_step": 2})
    assert "Plan v2" == _required(root, "planVersion").property("text")
    assert not calls


def _chosen_plan(deferred: frozenset[str] = frozenset()) -> Plan:
    """Two steps that both use ``shot``, after a first step that does not."""
    original = chain_plan()
    first, second, third, _ = original.steps
    assert second.step is not None and third.step is not None
    second = replace(second, step=replace(second.step, action='Open "<shot>"'))
    third = replace(third, step=replace(third.step, action='Show "<shot>"'))

    return replace(
        original,
        steps=(first, second, third),
        intents=original.intents[:3],
        deferred_slots=deferred,
    )


def test_only_the_first_step_that_needs_a_value_has_a_field(qtbot: QtBot, card: Card) -> None:
    """Ask for a missing value only at its first use."""
    _, root, calls = card
    tools, *_ = setup_plan(None, plan=_chosen_plan())
    tools.propose_plan("walk")
    root.setProperty("plan", tools.show_plan())
    assert _required(root, "planGapStatus").property("text").endswith("Needs input")
    assert find(root, "gap_1") is None and find(root, "gap_3") is None
    field = _required(_required(root, "gap_2"), "slot_shot")
    field.setProperty("text", "sh0050")
    cast("QmlSignalItem", field).accepted.emit()
    assert [("set_slots", {"values": {"shot": "sh0050"}})] == calls


def _propose_deferred_shot(root: QQuickItem) -> None:
    """Show `root` a proposal whose shot value is chosen later."""
    tools, *_ = setup_plan(None, plan=_chosen_plan(frozenset({"shot"})))
    tools.propose_plan("walk")
    root.setProperty("plan", tools.show_plan())


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_a_deferred_value_is_announced_without_asking_for_it(qtbot: QtBot, card: Card) -> None:
    """Explain a deferred choice without requesting premature input."""
    _, root, _ = card
    _propose_deferred_shot(root)
    assert "later" in _required(root, "planGapStatus").property("text")
    assert "shot" in _required(root, "deferredGap_2").property("text")
    assert find(root, "gap_3") is None and find(root, "slot_shot") is None


def test_an_open_choice_moves_to_the_next_value_with_an_empty_field(
    qtbot: QtBot, card: Card
) -> None:
    """Clear the previous answer when moving to the next required value."""
    _, root, calls = card

    def asking(slot: str, bindings: dict[str, str]) -> dict[str, object]:
        gap = {"step": 1, "slots": [slot], "awaiting_reply": True}

        return {
            **_shown_plan("pending", "pending", current=1),
            "question": f"Which {slot}?",
            "pending_choice": slot,
            "bindings": bindings,
            "gaps": [gap],
        }

    root.setProperty("plan", asking("project", {}))
    assert find(root, "gap_2") is None and find(root, "answerPlanYes") is None
    field = _required(root, "slot_project")
    field.setProperty("text", "EMBER")
    cast("QmlSignalItem", field).accepted.emit()
    assert [("set_slots", {"values": {"project": "EMBER"}})] == calls
    root.setProperty("plan", asking("shot", {"project": "EMBER"}))
    qtbot.waitUntil(lambda: find(root, "slot_shot") is not None)
    assert find(root, "slot_project") is None and find(root, "gap_2") is None
    assert "" == _required(root, "slot_shot").property("text")


@pytest.mark.parametrize("card", [True], indirect=True)
def test_deny_and_reapprove_fit_in_collapsed_cards(qtbot: QtBot, card: Card) -> None:
    """Keep denial and reapproval accessible on collapsed cards."""
    view, root, calls = card
    root.setProperty("expanded", False)
    approved = _shown_plan("ran", "pending", current=2)
    root.setProperty("plan", approved)

    def check_bottom(name: str) -> None:
        button = _required(root, name)
        assert button is not None
        bottom = button.mapToItem(root, QPointF(0, button.height())).y()
        assert bottom <= root.height()
        click(qtbot, view, name)

    qtbot.wait(35)
    check_bottom("denyApprovedButton")
    root.setProperty("live", False)
    root.setProperty("plan", {**approved, "phase": "denied", "denied_plan": 7})
    qtbot.wait(35)
    check_bottom("reapproveButton")
    assert [("deny_plan", {}), ("reapprove_plan", {"denied_plan": 7})] == calls


def test_revise_sits_beside_its_field_without_starting_view_button(
    qtbot: QtBot, card: Card
) -> None:
    """Keep revision controls beside their input without an unrelated view action."""
    view, root, calls = card
    root.setProperty("plan", {**_shown_plan("ran", "pending", current=2), "saved_views": [0, 1]})
    qtbot.wait(35)
    field = _required(root, "planNote")
    button = _required(root, "reviseButton")
    assert field is not None and button is not None
    assert find(root, "restoreStart") is None
    left = field.mapToItem(root, QPointF())
    right = button.mapToItem(root, QPointF())
    assert right.x() > left.x()
    assert abs(right.y() + button.height() / 2 - left.y() - field.height() / 2) < 2
    field.setProperty("text", "Choose a different version")
    click(qtbot, view, "reviseButton")
    assert [("revise_plan", {"rejected_steps": [], "note": "Choose a different version"})] == calls


def _layout_plan(review: dict[str, object] | None = None) -> dict[str, object]:
    plan = _shown_plan("ran", "ran", "ran", "pending", current=4)
    plan |= {"supports_layouts": True, "layout_review": review}

    return plan


def test_layout_changes_are_reviewed_before_saving(qtbot: QtBot, card: Card) -> None:
    """Require review before persisting a changed layout."""
    view, root, calls = card
    root.setProperty("expanded", False)
    root.setProperty("plan", _layout_plan())
    click(qtbot, view, "preferLayoutButton")
    assert ("review_layout", {}) == calls.pop()

    review = {
        "changes": [
            {"widget": "notes_panel", "change": "show", "next_to": "chat", "step": 3},
            {"widget": "shot_list", "change": "collapse", "next_to": None, "step": 2},
        ],
        "steps": [1, 2, 3],
        "notes": ["The pin on notes_panel is not saved."],
    }
    root.setProperty("plan", _layout_plan(review))
    qtbot.wait(35)
    assert find(root, "preferLayoutButton") is None
    keep_layout = _required(root, "keepLayout_notes_panel")
    assert "Show notes panel next to chat" == keep_layout.property("text")
    start = _required(root, "layoutStart_notes_panel")
    assert "From step 3: Open panel 3" == start.property("currentText")
    start.setProperty("currentIndex", 1)
    click(qtbot, view, "keepLayout_shot_list")
    # The host may publish the same plan again while the user is choosing.
    root.setProperty("plan", _layout_plan(review))
    click(qtbot, view, "saveLayout")
    assert ("prefer_layout", {"changes": [{"widget": "notes_panel", "step": 2}]}) == calls.pop()

    click(qtbot, view, "keepLayout_notes_panel")
    qtbot.wait(35)
    assert not _required(root, "saveLayout").isEnabled()
    click(qtbot, view, "cancelLayout")
    assert ("prefer_layout", {"changes": []}) == calls.pop()

    root.setProperty("plan", _layout_plan({"changes": [], "steps": [1, 2, 3], "notes": []}))
    qtbot.wait(35)
    assert find(root, "saveLayout") is None
    root.setProperty("live", False)
    qtbot.wait(35)
    assert find(root, "layoutReview") is None


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_steps_show_which_ones_use_a_saved_layout(qtbot: QtBot, card: Card) -> None:
    """Identify steps that use saved layout preferences."""
    view, root, calls = card
    view.resize(520, 640)
    plan = _layout_plan()
    records(plan["steps"])[1]["preferred_panels"] = ["notes_panel"]
    records(plan["steps"])[2]["layout_outdated"] = True
    root.setProperty("plan", plan)
    qtbot.wait(35)
    assert find(root, "layoutBadge_1") is None
    assert "Preferred" == _required(root, "layoutBadge_2").property("statusText")
    assert "notes panel" in _required(root, "layoutBadge_2").property("helpText")
    assert "Layout outdated" == _required(root, "layoutBadge_3").property("statusText")
    click(qtbot, view, "stepMenu_2")
    click(qtbot, view, "originalLayout_2")
    assert [("use_original_layout", {"step": 2})] == calls


def test_a_host_without_saved_layouts_shows_no_button(qtbot: QtBot, card: Card) -> None:
    """Hide layout controls when the host lacks layout storage."""
    root = card[1]
    root.setProperty("plan", _shown_plan("ran", "pending", current=2))
    qtbot.wait(35)
    assert find(root, "denyApprovedButton") is not None
    assert find(root, "preferLayoutButton") is None


def _repeat_question(number: int = 2) -> dict[str, object]:
    """Keep the action title separate from the question, as show_plan does."""
    return {
        **_shown_plan(*(["ran"] * (number - 1)), "pending", current=number),
        "status": "asking",
        "question_kind": "confirm_repeat",
        "question_step": number,
        "question_id": "submission-1",
        "question": "You submitted a job for sh0030. Repeating could create a duplicate.",
        "confirm_label": "Submit another job",
        "confirm_tip": "Run another review for sh0030.",
    }


def _repeat_payload(plan: dict[str, object], version: int) -> dict[str, object]:
    """Express the repeat question `plan` in the given response version."""
    if version != 2:
        return plan

    body = dict(plan)
    body["question"] = {
        "kind": body.pop("question_kind"),
        "step": body.pop("question_step"),
        "id": body.pop("question_id"),
        "text": body["question"],
        "confirm_label": body.pop("confirm_label"),
        "confirm_tip": body.pop("confirm_tip"),
        "yes_effect": "repeat_once",
    }

    return {"outcome": "read", "plan": body, "issues": [], "events": [], "result": {}}


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("version", [1, 2])
def test_collapsed_repeat_blocks_next_and_sends_one_answer(
    qtbot: QtBot, card: Card, version: int
) -> None:
    """Prevent forward navigation and duplicate answers on a collapsed repeat."""
    view, root, calls = card
    view.resize(250, 620)
    root.setProperty("expanded", False)
    plan = _repeat_question()
    root.setProperty("plan", _repeat_payload(plan, version))
    qtbot.wait(35)
    assert 2 == root.property("pendingDecisionStep")
    heading = _required(root, "repeatHeading").property("text")
    assert "Step 2" in heading and "already completed" in heading and "Open panel 2" in heading
    assert _required(root, "repeatMessage").property("text") == plan["question"]
    assert not _required(root, "advanceButton").isEnabled()
    assert find(root, "answerPlanYes") is None
    assert find(root, "checkRepeat") is None
    confirm = _required(root, "confirmRepeat")
    assert confirm.mapToScene(QPointF(confirm.width(), 0)).x() <= view.width()
    assert (
        "Submit another job"
    ) == QAccessible.queryAccessibleInterface(confirm).text(QAccessible.Text.Name)
    description = QAccessible.queryAccessibleInterface(confirm).text(QAccessible.Text.Description)
    assert description == plan["confirm_tip"]
    assert not confirm.hasActiveFocus()
    position = confirm.mapToScene(QPointF(5, 5)).toPoint()
    click(qtbot, view, "confirmRepeat")
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=position)
    assert [("answer_plan", {"yes": True, "question_id": "submission-1"})] == calls
    assert not confirm.isEnabled()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("pauseRepeat", "Leave the plan paused"),
        ("reviewRepeat", "Show step 2 without running it"),
        ("checkRepeat", "Check for a result"),
        ("confirmRepeat", "Run another review for sh0030."),
    ],
)
def test_repeat_tooltips(qtbot: QtBot, card: Card, name: str, expected: str) -> None:
    """Explain each repeat decision through its button tooltip."""
    view, root, calls = card
    plan = _repeat_question()

    if name == "checkRepeat":
        plan["question_kind"] = "confirm_retry"

    root.setProperty("plan", plan)
    qtbot.wait(50)
    button = _required(root, name)
    assert expected in button.property("help")
    cast("TypedQtBot", qtbot).mouseMove(view, pos=button.mapToScene(QPointF(5, 5)).toPoint())
    qtbot.waitUntil(lambda: button.property("helpVisible"), timeout=2500)
    assert not calls


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_uncertain_result_rechecks_without_answer_and_late_success_clears_it(
    qtbot: QtBot, card: Card
) -> None:
    """Recheck an uncertain result without granting consent and clear it on success."""
    view, root, calls = card
    root.setProperty("expanded", False)
    plan = {
        **_repeat_question(),
        "question_kind": "confirm_retry",
        "confirm_label": None,
        "question": "The job could not be verified.",
    }
    root.setProperty("plan", plan)
    assert "result unknown" in _required(root, "repeatHeading").property("text")
    assert "Try step 2 again" == _required(root, "confirmRepeat").property("text")
    assert "first attempt" in _required(root, "confirmRepeat").property("help")
    click(qtbot, view, "checkRepeat")
    assert [("recheck_plan", {})] == calls
    root.setProperty("busy", True)
    assert not _required(root, "confirmRepeat").isEnabled()
    root.setProperty("plan", _shown_plan("ran", "verified", "pending", current=3))
    root.setProperty("busy", False)
    assert find(root, "repeatDecision") is None
    click(qtbot, view, "advanceButton")
    assert ("advance_plan", {}) == calls[-1]


@pytest.mark.parametrize("card", [True], indirect=True)
def test_review_repeat_reveals_distant_step_without_a_driver_call(qtbot: QtBot, card: Card) -> None:
    """Reveal a distant repeat step for review without dispatching its action."""
    view, root, calls = card
    root.setProperty("expanded", False)
    root.setProperty("plan", _repeat_question(25))
    click(qtbot, view, "reviewRepeat")
    assert root.property("expanded")
    row = _required(root, "step_25")
    qtbot.waitUntil(lambda: 20 < row.mapToScene(QPointF()).y() < view.height() - 10)
    assert "Needs a response" == _required(root, "progress_25").property("statusText")
    assert not calls


def test_repeat_version_link_and_keyboard_pause(qtbot: QtBot, card: Card) -> None:
    """Support revision navigation and keyboard pause during repeat review."""
    view, root, calls = card
    root.setProperty("expanded", False)
    root.setProperty("plan", _repeat_question())
    root.setProperty("earlierVersions", [_shown_plan("ran")])
    click(qtbot, view, "previousPlanVersion")
    assert find(root, "repeatDecision") is None
    click(qtbot, view, "reviewLatestDecision")
    assert "Plan v2" == _required(root, "planVersion").property("text")
    assert find(root, "planQuestion") is None and find(root, "answerPlanYes") is None
    button = _required(root, "pauseRepeat")
    button.forceActiveFocus()
    cast("TypedQtBot", qtbot).keyClick(view, Qt.Key.Key_Space)
    assert [("answer_plan", {"yes": False, "question_id": "submission-1"})] == calls
    root.setProperty("live", False)
    assert find(root, "confirmRepeat") is None


def test_repeat_question_replaced_while_button_pressed(qtbot: QtBot, card: Card) -> None:
    """Prevent a held button from answering a replacement question."""
    view, root, calls = card
    root.setProperty("expanded", False)
    root.setProperty("plan", _repeat_question())
    qtbot.wait(35)
    button = _required(root, "confirmRepeat")
    position = button.mapToScene(QPointF(5, 5)).toPoint()
    cast("TypedQtBot", qtbot).mousePress(view, Qt.MouseButton.LeftButton, pos=position)
    assert button.property("pressed")
    root.setProperty("plan", {**_repeat_question(), "question_id": "submission-2"})
    cast("TypedQtBot", qtbot).mouseRelease(view, Qt.MouseButton.LeftButton, pos=position)
    assert not calls
    button.forceActiveFocus()
    cast("TypedQtBot", qtbot).keyClick(view, Qt.Key.Key_Space)
    assert [("answer_plan", {"yes": True, "question_id": "submission-2"})] == calls


@pytest.mark.parametrize("subject", ["this plan", "step 4"])
def test_unrecoverable_data(card: Card, qtbot: QtBot, subject: str) -> None:
    """Show damaged data as unavailable and offer a safe retry."""
    view, root, calls = card
    retries = []
    cast("QmlSignalItem", root).recoveryRequested.connect(
        lambda pid, revision: retries.append((pid, revision))
    )
    message = f"We couldn't recover {subject} because its saved data is damaged."
    root.setProperty(
        "plan",
        {
            "outcome": "rejected",
            "issues": [{"guidance": message}],
            "plan": {
                "id": "p",
                "revision": 3,
                "phase": "unavailable",
                "status": "unavailable",
                "steps": [],
            },
        },
    )
    qtbot.waitUntil(lambda: find(root, "recoveryMessage") is not None)
    assert _required(root, "recoveryMessage").property("text") == message
    assert not root.property("canAct")
    click(qtbot, view, "retryRead")
    assert [("p", 3)] == retries
    assert not calls
