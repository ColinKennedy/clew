"""C8: toolkit-independent scenario player (fake host, no real time)."""

from __future__ import annotations

import json

import pytest

from clew.model import Fact, Pin, PinScope, Target
from clew.playback import Player
from fakes_playback import FakeAnimation, FakeAnimator, FakeHost, demo_scenario

SHOT = Fact.of("selected", shot="sh0040")
PROJECT = Fact.of("selected", project="ORBIT")


def _statuses(player: Player) -> list[str]:
    return [step["status"] for step in player.state()["steps"]]


def _started_demo() -> tuple[FakeHost, Player]:
    """Load and start the demo scenario, which runs its first step."""
    host = FakeHost()
    player = Player(host)
    player.load("demo")
    player.start()

    return host, player


def test_stop_before_loading_keeps_the_player_idle() -> None:
    """A stop command can arrive before the host loads a scenario."""
    player = Player(FakeHost())
    before = player.state()
    assert before == player.command({"op": "stop"})


def test_play_forward_to_done() -> None:
    """Advance through all steps and stop at completion."""
    host = FakeHost()
    player = Player(host)
    assert "idle" == player.state()["status"]
    player.load("demo")
    assert "ready" == player.state()["status"]
    player.start()
    assert host.setups == ["demo"] and host.executed == ["pick"]

    for _ in range(3):
        player.next()

    state = player.state()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert state["status"] == "done" and state["index"] == 4
    assert ["pick", "filter", "open", "review"] == host.executed
    assert _statuses(player) == ["done"] * 4


def test_previous_restores_checkpoint_and_plays_forward_again() -> None:
    """Restore the previous checkpoint so playback can continue from it."""
    host = FakeHost()
    player = Player(host)
    player.load("demo")
    player.start()
    player.next()
    player.next()
    assert "shot_detail" in host.driver.state.visible
    player.previous()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 2 == player.state()["index"]
    assert "shot_detail" not in host.driver.state.visible
    assert ["pick", "filter"] == host.executed
    player.next()
    assert ["pick", "filter", "open"] == host.executed
    player.jump(0)
    assert player.state()["status"] == "ready" and host.executed == []
    assert not host.driver.state.facts


def test_forward_jump_runs_every_intervening_step_in_order() -> None:
    """Execute intermediate steps in order when jumping ahead."""
    host = FakeHost()
    player = Player(host)
    player.load("demo")
    player.start()
    player.jump(3)
    assert ["pick", "filter", "open"] == host.executed
    assert 3 == player.state()["index"]
    player.jump(1)
    assert ["pick"] == host.executed
    player.jump(4)
    assert ["pick", "filter", "open", "review"] == host.executed
    assert "done" == player.state()["status"]


def test_detour_skips_what_user_did_and_repairs_what_they_broke() -> None:
    """Respect completed user work while repairing requirements lost on a detour."""
    host, player = _started_demo()
    # User opens the shot themselves.
    host.driver.user(show=["shot_detail"], add=[SHOT])
    player.next()  # filter
    player.next()  # open is already done: skipped, review runs
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["done", "done", "skipped", "done"] == _statuses(player)
    assert ["pick", "filter", "review"] == host.executed
    assert "done" == player.state()["status"]

    # Detour that breaks a requirement: the player re-satisfies it from actual state.
    host, player = _started_demo()
    player.next()
    host.driver.user(remove=[PROJECT])
    player.next()  # re-satisfies the broken requirement with the curated step
    assert host.executed.count("pick") == 2 and SHOT not in host.driver.state.facts
    player.next()
    assert host.driver.state.facts >= {PROJECT, SHOT}


def test_pins_are_respected_and_user_is_asked() -> None:
    """Ask for help instead of changing a locked widget."""
    host = FakeHost()
    player = Player(host)
    player.load("demo")
    player.start()
    player.next()
    host.driver.user(pins=[Pin(Target.parse("shot_detail"), PinScope.LAYOUT)])
    player.next()
    state = player.state()
    assert state["status"] == "asking" and "shot_detail" in str(state["question"])
    assert "shot_detail" not in host.driver.state.visible
    player.next()  # cannot advance while a question is open
    assert "asking" == player.state()["status"]
    host.driver.user(pins=[])
    player.answer(True)
    assert "shot_detail" in host.driver.state.visible
    assert "playing" == player.state()["status"]


def test_answer_no_pauses_and_next_resumes() -> None:
    """Leave a declined action paused until the user explicitly resumes it."""
    host = FakeHost()
    player = Player(host)
    player.load("demo")
    player.start()
    player.next()
    host.driver.user(pins=[Pin(Target.parse("shot_detail"), PinScope.LAYOUT)])
    player.next()
    player.answer(False)
    assert ["pick", "filter"] == host.executed
    host.driver.user(pins=[])
    player.next()
    assert ["pick", "filter", "open"] == host.executed
    assert "playing" == player.state()["status"]


def test_next_mid_animation_completes_once_then_advances() -> None:
    """Finish an in-flight animation once before advancing to the next step."""
    host = FakeHost(animated=True)
    animator = host.animator
    assert isinstance(animator, FakeAnimator)
    player = Player(host)
    player.load("demo")
    player.start()
    state = player.state()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert state["status"] == "animating" and state["index"] == 0
    assert "animating" == _statuses(player)[0]
    assert [] == host.executed  # effect not applied during animation
    player.next()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["pick"] == animator.completed
    assert ["pick"] == host.executed  # exactly once
    assert ["pick", "filter"] == animator.began
    assert "animating" == player.state()["status"]
    player.next()
    assert ["pick", "filter"] == host.executed
    assert ["pick", "filter"] == animator.completed


def test_animation_finished_by_host_applies_effect_once() -> None:
    """Apply an animated action exactly once when the host signals completion."""
    host = FakeHost(animated=True)
    player = Player(host)
    player.load("demo")
    player.start()
    player.tick(0.1)
    assert [] == host.executed
    player.animation_finished()
    player.animation_finished()
    player.tick(0.1)
    assert ["pick"] == host.executed
    assert "playing" == player.state()["status"]


def test_tick_polls_animation_progress() -> None:
    """Poll unfinished animations on each player tick."""
    host = FakeHost(animated=True)
    player = Player(host)
    player.load("demo")
    player.start()
    animation = player._animation
    assert animation is not None
    assert isinstance(animation.handle, FakeAnimation)
    animation.handle.progress = 1.0
    player.tick(0.0)
    assert ["pick"] == host.executed


def test_previous_cancels_animation_without_effect() -> None:
    """Cancel a pending effect when navigating backwards."""
    host = FakeHost(animated=True)
    animator = host.animator
    assert isinstance(animator, FakeAnimator)
    player = Player(host)
    player.load("demo")
    player.start()
    player.next()  # completes pick, animates filter
    player.previous()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["filter"] == animator.cancelled
    assert [] == host.executed
    assert player.state()["status"] == "ready" and player.state()["index"] == 0


def test_unanimated_step_executes_directly() -> None:
    """Execute a step immediately when it has no animation."""
    host = FakeHost(animated=True)
    animator = host.animator
    assert isinstance(animator, FakeAnimator)
    animator.skip = {"pick"}
    player = Player(host)
    player.load("demo")
    player.start()
    assert ["pick"] == host.executed
    assert "playing" == player.state()["status"]


def test_autoplay_ticks_with_speed_and_stops_at_end() -> None:
    """Respect the playback speed and stop automatic ticks at completion."""
    host = FakeHost()
    player = Player(host)
    player.load("demo")
    player.command({"op": "autoplay", "on": True, "speed": 2.0})
    player.tick(0.5)
    assert [] == host.executed
    player.tick(0.5)  # 1.0s elapsed = 2.0s / speed 2
    assert ["pick"] == host.executed

    for _ in range(10):
        player.tick(1.0)

    assert ["pick", "filter", "open", "review"] == host.executed
    state = player.state()
    assert state["status"] == "done" and state["autoplay"] is True  # a setting, not transient


def test_autoplay_waits_for_animation() -> None:
    """Wait for the current animation before autoplay advances."""
    host = FakeHost(animated=True)
    player = Player(host)
    player.load("demo")
    player.autoplay(True)
    player.tick(10.0)
    assert "animating" == player.state()["status"]
    player.tick(10.0)
    assert [] == host.executed
    player.animation_finished()
    assert ["pick"] == host.executed


def test_command_state_round_trip_is_json() -> None:
    """Keep player commands and state portable across JSON transport."""
    host = FakeHost(scenarios=[demo_scenario("a"), demo_scenario("b")])
    player = Player(host)
    seen: list[int] = []
    player.subscribe(lambda: seen.append(1))
    state = player.command({"op": "list"})
    assert state["scenarios"] == ["a", "b"] and state["scenario"] is None

    for cmd in (
        {"op": "load", "name": "b"},
        {"op": "start"},
        {"op": "next"},
        {"op": "jump", "index": 3},
        {"op": "previous"},
        {"op": "autoplay", "on": True, "speed": 1.5},
        {"op": "autoplay", "on": False},
        {"op": "stop"},
    ):
        state = player.command(cmd)
        assert json.loads(json.dumps(state)) == state

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert state["scenario"] == "b" and state["status"] == "ready" and state["index"] == 0
    assert 1.5 == state["speed"]
    assert {
        "scenarios",
        "scenario",
        "steps",
        "index",
        "status",
        "autoplay",
        "speed",
        "question",
        "message",
    } == set(state)
    assert seen


@pytest.mark.parametrize(
    "cmd",
    [
        {"op": "nope"},
        {"op": "load", "name": "missing"},
        {"op": "load"},
        {"op": "jump", "index": "x"},
        {"op": "answer", "yes": True},
        {"op": "autoplay", "on": True, "speed": 0},
    ],
)
def test_bad_commands_set_message_instead_of_raising(cmd: dict[str, object]) -> None:
    """Explain invalid commands without raising through the UI."""
    player = Player(FakeHost())
    assert player.command(cmd)["message"]


def _finished_player(host: FakeHost, name: str) -> Player:
    """Load a scenario by library key and play all of it."""
    player = Player(host)
    player.load("file_stem")
    player.start()

    for _ in range(3):
        player.next()

    return player


def test_reload_uses_library_key_not_scenario_title() -> None:
    """Reload by stable library key even when the displayed title differs."""
    host = FakeHost()
    host.library = {"file_stem": demo_scenario("Nice Title")}
    player = _finished_player(host, "file_stem")

    assert "done" == player.state()["status"]
    player.start()  # restart after done
    state = player.state()
    assert "file_stem" == state["scenario"]
    assert ["Nice Title"] == host.setups  # restart restores the saved start, no second setup
    player.stop()
    assert player.state()["status"] == "ready" and player.state()["index"] == 0
    player.start()
    assert "file_stem" == player.state()["scenario"]


def test_routine_progress_leaves_no_message() -> None:
    """Keep routine progress from obscuring useful messages."""
    player = Player(FakeHost())
    player.command({"op": "load", "name": "demo"})
    state = player.command({"op": "start"})
    assert state["message"] is None  # "ran step ..." is not worth a bar

    for _ in range(4):
        state = player.command({"op": "next"})

    assert "done" == state["status"]
    assert state["message"] is None  # no "plan done (n ran)"


def test_restart_after_done_restores_the_start_and_replays_every_step() -> None:
    """Restore the starting state before replaying a completed scenario."""
    host = FakeHost()
    player = Player(host)
    player.command({"op": "load", "name": "demo"})
    player.command({"op": "start"})

    for _ in range(4):
        player.command({"op": "next"})

    assert "done" == player.state()["status"]
    first_run = list(host.executed)
    state = player.command({"op": "start"})  # the Restart button
    assert state["status"] != "done"
    assert 0 == [s["status"] for s in state["steps"]].count("skipped")

    for _ in range(4):
        state = player.command({"op": "next"})

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "done" == state["status"]
    # The restore puts the host back at its start, then every step runs again in order.
    assert host.executed == first_run
    assert [s["status"] for s in state["steps"]] == ["done"] * 4


def _autoplayed_demo() -> Player:
    """Autoplay the demo scenario for long enough to finish it."""
    player = Player(FakeHost())
    player.command({"op": "load", "name": "demo"})
    player.command({"op": "autoplay", "on": True, "speed": 4.0})

    for _ in range(60):
        player.tick(1.0)

    return player


def test_autoplay_is_a_setting_that_survives_done_restart_and_load() -> None:
    """Retain autoplay preferences across completion, restart and scenario changes."""
    player = _autoplayed_demo()

    assert "done" == player.state()["status"]
    assert player.state()["autoplay"] is True
    state = player.command({"op": "start"})  # Restart
    assert state["autoplay"] is True and state["speed"] == 4.0
    player.command({"op": "load", "name": "demo"})
    assert player.state()["autoplay"] is True
    player.command({"op": "autoplay", "on": False})
    assert player.state()["autoplay"] is False


# ----------------------------------------------------------------------- F4: interrupting a scroll


def _playing() -> tuple[FakeHost, FakeAnimator, Player]:
    host = FakeHost(animated=True)
    animator = host.animator
    assert isinstance(animator, FakeAnimator)
    player = Player(host)
    player.load("demo")
    player.start()

    return host, animator, player


def test_one_next_finishes_the_animation_acts_once_and_starts_the_next_step() -> None:
    """Complete the current action and start the next animation with one press."""
    host, animator, player = _playing()
    player.next()
    assert host.executed == ["pick"] and animator.began == ["pick", "filter"]

    # the original animation reports in late (host timer / tick): nothing runs a second time
    for _ in range(5):
        player.tick(10.0)

    assert ["pick"] == host.executed
    assert 1 == player.state()["index"]


def test_a_late_callback_for_a_finished_animation_is_ignored() -> None:
    """Ignore late callbacks to prevent double execution."""
    host, _, player = _playing()
    first = player._animation
    assert first is not None
    player.next()
    assert isinstance(first.handle, FakeAnimation)
    first.handle.progress = 1.0  # The stale handle completes after Next.
    player.animation_finished()  # applies the *current* (second) animation, once
    assert ["pick", "filter"] == host.executed
    player.animation_finished()
    assert ["pick", "filter"] == host.executed


def test_repeated_next_presses_run_each_step_exactly_once() -> None:
    """Prevent repeated Next presses from executing a step more than once."""
    host, _, player = _playing()

    for _ in range(8):
        player.next()

    assert ["pick", "filter", "open", "review"] == host.executed


def test_stop_cancels_the_scroll_and_the_pending_action() -> None:
    """Cancel pending scrolling and action dispatch when playback stops."""
    host, animator, player = _playing()
    player.command({"op": "stop"})
    assert animator.cancelled == ["pick"] and host.executed == []
    player.tick(10.0)
    player.animation_finished()
    assert [] == host.executed
    assert "ready" == player.state()["status"]


def test_a_forward_jump_during_an_animation_runs_each_step_once_in_order() -> None:
    """Preserve execution order during a jump that interrupts animation."""
    host, animator, player = _playing()
    player.jump(3)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["pick", "filter", "open"] == host.executed[:3]
    assert len(set(host.executed)) == len(host.executed)  # no step ran twice
    assert 1 == animator.completed.count("pick")


def test_a_pin_set_during_the_animation_blocks_the_delayed_action() -> None:
    """Recheck newly applied pins before dispatching a delayed action."""
    host, animator, player = _playing()
    host.driver.user(pins=[Pin(Target("project_picker"), PinScope.ALL)])
    player.next()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [] == host.executed  # the delayed action was rechecked and refused
    assert animator.cancelled == ["pick"] and animator.completed == []
    assert "asking" == player.state()["status"]  # the tracker now asks about the pin
    host.driver.user(pins=[])
    player.answer(True)  # the user lifted it: the step starts again...
    player.next()  # ...and goes through, once
    assert ["pick"] == host.executed
