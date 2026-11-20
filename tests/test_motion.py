"""`Mover` against a `FakeArm` whose servos travel at the speed they are sent, as the real ones do."""

import threading
import time

import pytest

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Mover, Step
from odd_nexarm.protocol import MoveServo
from odd_nexarm.safety import CAUTIOUS_LIMITS, Refused, SafeArm

MEASURED = [2029, 2078, 2032, 2113, 2047, 2048]
"""The counts the real arm reported on 2026-10-26."""
REST = (2029, 2078, 2032, 2113, 2048, 2048)


def move(servo: int, position: int, *, speed: int = 100, acceleration: int = 20) -> MoveServo:
    return MoveServo(servo=servo, acceleration=acceleration, position=position, speed=speed)


def go(servo: int, position: int, speed: int) -> MoveServo:
    """A move as `Mover` sends it."""
    return move(servo, position, speed=speed, acceleration=50)


def travelling(positions: list[int] = MEASURED, pose_interval_s: float = 0.05) -> tuple[FakeArm, SafeArm, Mover]:
    arm = FakeArm(pose_interval_s=pose_interval_s, speed_scale=1.0)
    arm.positions = list(positions)
    safe = SafeArm(arm, CAUTIOUS_LIMITS)
    return arm, safe, Mover(safe)


def test_a_150_count_move_goes_out_as_one_command_that_takes_the_whole_time() -> None:
    arm, _, mover = travelling()
    started = time.monotonic()
    finished = mover.move((2179, None, None, None, None, None), 0.6)
    took = time.monotonic() - started
    assert (finished, arm.received, arm.positions) == (True, [go(1, 2179, speed=300)], [2179, *MEASURED[1:]])
    assert 0.6 <= took < 1.0


def test_a_move_far_past_100_counts_goes_out_as_one_command() -> None:
    arm, _, mover = travelling()
    assert mover.move((2829, None, None, None, None, None), 1.0)
    assert (arm.received, arm.positions[0]) == ([go(1, 2829, speed=960)], 2829)


def test_a_move_faster_than_the_speed_limit_is_sent_at_the_limit() -> None:
    arm, _, mover = travelling()
    assert mover.move((3529, None, None, None, None, None), 0.5)
    assert arm.received[0] == go(1, 3529, speed=1500)


def test_servos_that_move_different_distances_get_speeds_that_end_them_together() -> None:
    arm, _, mover = travelling()
    assert mover.move((2179, 2078, None, None, 2097, None), 0.6)
    assert arm.received == [go(1, 2179, speed=300), go(5, 2097, speed=100)]


def test_a_move_starts_from_a_sagged_servos_goal_and_where_gives_the_goal_not_the_reading() -> None:
    arm, safe, mover = travelling()
    arm.sag[2] = 17
    safe.hold()
    safe.listen(0.3)
    assert mover.move((None, None, 1932, None, None, None), 0.4)
    assert (arm.received[6:], arm.positions[2], mover.where()) == (
        [go(3, 1932, speed=300)],
        1915,
        (2029, 2078, 1932, 2113, 2047, 2048),
    )


def test_a_lifted_elbow_resting_41_short_of_its_goal_finishes_a_180_count_move_without_waiting() -> None:
    arm, safe, mover = travelling()
    arm.sag[2] = 41
    safe.hold()
    safe.listen(0.5)
    started = time.monotonic()
    finished = mover.move((None, None, 2212, None, None, None), 0.6)
    took = time.monotonic() - started
    assert (finished, arm.received[6:], arm.positions[2], mover.where()) == (
        True,
        [go(3, 2212, speed=360)],
        2171,
        (2029, 2078, 2212, 2113, 2047, 2048),
    )
    assert took < 1.0


def test_where_gives_the_reading_of_a_servo_pushed_100_counts_off_its_goal() -> None:
    arm, safe, mover = travelling()
    safe.hold()
    safe.listen(0.1)
    arm.positions[2] -= 100
    safe.listen(0.1)
    assert mover.where() == (2029, 2078, 1932, 2113, 2047, 2048)


def test_a_target_outside_a_safe_range_is_refused_before_anything_is_sent() -> None:
    arm, _, mover = travelling()
    with pytest.raises(Refused) as raised:
        mover.move((300, None, None, None, None, None), 1.0)
    assert (str(raised.value), arm.received) == ("servo 1 target 300 is outside its safe range 341..3755", [])


def test_stop_from_another_thread_holds_the_arm_partway() -> None:
    arm, _, mover = travelling()
    threading.Timer(0.3, mover.stop).start()
    started = time.monotonic()
    finished = mover.move((2179, None, None, None, None, None), 1.5)
    took = time.monotonic() - started
    time.sleep(0.3)
    arm.read()
    stopped_at = arm.received[1]
    assert isinstance(stopped_at, MoveServo)
    assert (finished, arm.received, arm.positions[0]) == (
        False,
        [
            go(1, 2179, speed=120),
            go(1, stopped_at.position, speed=120),
            move(2, 2078),
            move(3, 2032),
            move(4, 2113),
            move(5, 2047),
            move(6, 2048),
        ],
        stopped_at.position,
    )
    # 0.3 s at 120 counts a second is 36 counts.
    assert 2029 + 30 <= stopped_at.position <= 2029 + 50
    assert took < 0.5


def test_a_stop_during_a_fast_move_stops_ahead_of_the_last_pose_instead_of_turning_back() -> None:
    arm, _, mover = travelling(pose_interval_s=0.2)
    at_stop: list[int] = []

    def stop() -> None:
        arm.read()
        at_stop.append(arm.positions[0])
        mover.stop()

    threading.Timer(0.25, stop).start()
    assert not mover.move((2629, None, None, None, None, None), 0.5)
    stopped_at = arm.received[1]
    time.sleep(0.2)
    arm.read()
    # The newest pose is up to 200 ms old, nearly 300 counts behind at 1440 counts a second. A hold there would turn
    # the base back.
    assert isinstance(stopped_at, MoveServo) and stopped_at.servo == 1
    assert at_stop[0] <= stopped_at.position < 2629
    assert arm.positions[0] == stopped_at.position


class StopWhileStarting:
    """Stands in for the mover's move lock. Right after the lock is taken, another thread calls `stop`."""

    def __init__(self, mover: Mover) -> None:
        self._lock = threading.Lock()
        self._mover = mover

    def acquire(self, blocking: bool = True) -> bool:
        taken = self._lock.acquire(blocking)
        threading.Thread(target=self._mover.stop).start()
        time.sleep(0.05)
        return taken

    def release(self) -> None:
        self._lock.release()


def test_a_stop_that_lands_while_a_move_is_starting_still_stops_it(monkeypatch: pytest.MonkeyPatch) -> None:
    arm, _, mover = travelling()
    monkeypatch.setattr(mover, "_moving", StopWhileStarting(mover))
    finished = mover.move((2179, None, None, None, None, None), 1.5)
    time.sleep(0.3)
    arm.read()
    assert not finished
    assert arm.positions[0] < 2179


def test_a_servo_that_never_gets_close_is_waited_for_one_second_past_the_moves_time() -> None:
    arm, _, mover = travelling()
    arm.sag[0] = 90
    started = time.monotonic()
    finished = mover.move((2179, None, None, None, None, None), 0.6)
    took = time.monotonic() - started
    assert (finished, arm.received, arm.positions[0]) == (True, [go(1, 2179, speed=300)], 2089)
    assert 1.6 <= took < 2.0


def test_a_second_move_while_one_runs_raises_and_sends_nothing() -> None:
    arm, _, mover = travelling()
    first = threading.Thread(target=mover.move, args=((2179, None, None, None, None, None), 1.0))
    first.start()
    time.sleep(0.1)
    with pytest.raises(RuntimeError) as raised:
        mover.move((None, None, None, None, 2097, None), 0.5)
    mover.stop()
    first.join()
    assert str(raised.value) == "another move is running, so this one did not start"
    assert [command.servo for command in arm.received if isinstance(command, MoveServo)] == [1, 1, 2, 3, 4, 5, 6]


def test_play_moves_through_each_step_and_pauses_between() -> None:
    arm, _, mover = travelling(list(REST))
    look_left = (2179, 2078, 2032, 2113, 2048, 2048)
    started = time.monotonic()
    finished = mover.play([Step(look_left, 0.4, pause_s=0.2), Step(REST, 0.4)])
    took = time.monotonic() - started
    assert (finished, arm.received, arm.positions) == (
        True,
        [go(1, 2179, speed=450), go(1, 2029, speed=450)],
        list(REST),
    )
    assert 1.0 <= took < 1.5


def test_a_move_to_where_the_arm_already_is_sends_nothing() -> None:
    arm, _, mover = travelling()
    assert (mover.move((2029, 2078, 2032, 2113, 2047, 2048), 1.0), arm.received) == (True, [])
