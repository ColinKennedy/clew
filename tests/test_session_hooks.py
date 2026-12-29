"""A host keeps its chat lineage and references outside the workflow store."""

from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from clew import PlanTools, PlanTracker
from clew.persistence import Conversation, SQLitePlanStore
from clew.session import Session
from clew.workflows import PlanBook, SessionHooks
from fakes import FakeDriver, FakeGapFiller
from test_short_plan_auto_run import CONFIRM, OPEN, setup


class Chats:
    """Minimal host with an immutable copy of the source references for each new chat."""

    def __init__(self, path: Path) -> None:
        """Set up hooks over a SQLite store, with fake access and card publishing."""
        self.store = SQLitePlanStore(path)
        self.driver = FakeDriver()
        self.allowed = True
        self.copied: list[tuple[str, str]] = []
        self.cards: dict[str, str] | None = None
        self.opens = 0
        self.hooks = SessionHooks(self.book, self.references, self.publish)

    def book(self, chat: str) -> PlanBook:
        """Open the plan book for ``chat``, counting the sessions it creates."""
        key = Conversation("artist", chat)

        def create(slot: str) -> PlanTools:
            self.opens += 1
            session = Session(
                setup((OPEN, CONFIRM))[0].session.planner,
                PlanTracker(self.driver, stepwise=True),
                FakeGapFiller(self.driver),
                store=self.store,
                conversation=replace(key, slot=slot),
            )
            tools = PlanTools(session)

            if session.state is None and session.proposal is None:
                tools.configure_auto_run(0)

            return tools

        return PlanBook(create, store=self.store, conversation=key, authorize=lambda: self.allowed)

    def references(self, source: str, child: str) -> Iterable[tuple[str, str]]:
        """Return the cards copied into the child branch."""
        if (source, child) != ("parent", "child"):
            raise PermissionError("Unknown branch.")

        return self.copied

    def publish(self, child: str, mapping: Mapping[str, str]) -> None:
        """Record the card mapping published to the child."""
        assert "child" == child
        self.cards = dict(mapping)

    def propose(self) -> str:
        """Propose a plan in the parent chat and return its id."""
        plan = self.book("parent").propose("open project")["plan"]
        assert isinstance(plan, dict) and isinstance(plan["id"], str)

        return plan["id"]


def test_branch_uses_last_copied_message_per_plan(tmp_path: Path) -> None:
    """Ignore later work and preserve independent progress for every copied plan."""
    host = Chats(tmp_path / "plans.db")
    one, two, later = host.propose(), host.propose(), host.propose()
    hooks = host.hooks
    links = hooks.on_message("parent", "a", [one, two, one])
    assert hooks.on_message("parent", "a", [one, two]) == links
    host.book("parent").open(one).approve_plan()
    host.book("parent").open(one).deny_plan()
    hooks.on_message("parent", "b", [one])
    host.book("parent").open(two).approve_plan()
    host.book("parent").open(two).deny_plan()
    host.copied = [(one, "a"), (two, "a"), (one, "b")]
    executions = list(host.driver.executed)
    before = host.opens
    mapping = hooks.on_fork("parent", "child")
    assert host.cards == mapping and set(mapping) == {one, two}
    assert set(mapping.values()).isdisjoint({one, two, later})
    assert [] == hooks.on_resume("child", [])
    assert [mapping[two]] == [row["id"] for row in hooks.on_resume("child", [mapping[two]] * 2)]
    assert host.opens == before

    for pid, phase in [(one, "denied"), (two, "proposal")]:
        plan = host.book("child").open(mapping[pid]).show_plan()["plan"]
        assert isinstance(plan, dict) and plan["phase"] == phase

    assert host.driver.executed == executions
    [card] = hooks.on_resume("child", [mapping[one]])
    assert card["phase"] == "denied" and card["step_count"] == 1
    restored = host.book("child").open(mapping[one]).reapprove_plan(1)["plan"]
    assert isinstance(restored, dict) and restored["id"] == mapping[one]
    [original] = hooks.on_resume("parent", [one])
    assert "denied" == original["phase"]


def test_retry_after_host_write_failure_in_another_process(tmp_path: Path) -> None:
    """Reopen the database and recover identical plan IDs after losing the chat write."""
    path = tmp_path / "plans.db"
    host = Chats(path)
    pid = host.propose()
    host.hooks.on_message("parent", "a", [pid])
    host.copied = [(pid, "a")]

    def offline(child: str, mapping: Mapping[str, str]) -> None:
        raise ConnectionError("Chat service offline")

    with pytest.raises(ConnectionError):
        SessionHooks(host.book, host.references, offline).on_fork("parent", "child")

    restored = Chats(path)
    restored.copied = host.copied
    [saved] = restored.book("child").versions()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert {pid: saved} == restored.hooks.on_fork("parent", "child")
    assert {pid: saved} == restored.cards
    assert not restored.driver.executed and restored.opens == 0


def test_invalid_fork_never_publishes_partial_cards(tmp_path: Path) -> None:
    """Reject a missing checkpoint, unrelated destination or revoked source before publication."""
    host = Chats(tmp_path / "plans.db")
    one, two = host.propose(), host.propose()
    host.hooks.on_message("parent", "a", [one])
    host.copied = [(one, "a"), (two, "missing")]

    with pytest.raises(ValueError, match="checkpoint"):
        host.hooks.on_fork("parent", "child")

    assert not host.book("child").versions()

    with pytest.raises(PermissionError):
        host.hooks.on_fork("parent", "unrelated")

    with pytest.raises(ValueError):
        host.hooks.on_fork("parent", "parent")

    with pytest.raises(ValueError):
        SessionHooks(lambda _: host.book("parent"), host.references, host.publish).on_fork(
            "parent", "child"
        )

    host.allowed = False

    with pytest.raises(PermissionError):
        host.hooks.on_fork("parent", "child")

    assert host.cards is None and not host.driver.executed


def test_empty_branch_does_not_copy_unrelated_plans(tmp_path: Path) -> None:
    """Confirm an empty selection even when the parent has plans beyond the fork point."""
    host = Chats(tmp_path / "plans.db")
    host.propose()
    assert {} == host.hooks.on_fork("parent", "child")
    assert host.cards == {} and not host.book("child").versions()
