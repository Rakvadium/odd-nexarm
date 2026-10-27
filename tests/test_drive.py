"""The pure drive step: how far a driven goal may run ahead of a servo that can't keep up."""

from odd_nexarm.motion.drive import MAX_VELOCITY, TICK_S, drive_step
from odd_nexarm.safety import DEFAULT_LIMITS, settled_goal

REST = (2029.0, 2078.0, 2032.0, 2113.0, 2048.0, 2048.0)


def test_a_goal_driven_ahead_of_a_stuck_servo_stays_close_enough_for_the_hold_to_keep_it() -> None:
    reading = (2029, 2078, 1983, 2113, 2048, 2048)
    goals = REST
    for _ in range(40):
        goals, _moves = drive_step(goals, reading, (0, 0, MAX_VELOCITY, 0, 0, 0), TICK_S, DEFAULT_LIMITS)
    elbow = round(goals[2])
    assert elbow > 2032
    assert settled_goal(elbow, reading[2]) == elbow
