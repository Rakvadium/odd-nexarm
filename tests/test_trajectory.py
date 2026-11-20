"""`Player` turning a `Trajectory` into commands, stepped by hand with made-up times. No arm, no clock."""

import pytest

from odd_nexarm.motion.trajectory import (
    ACCELERATION,
    JointKey,
    Player,
    ToolKey,
    Trajectory,
    settled_tool,
)
from odd_nexarm.protocol import MoveServo, MoveTo, Pose
from odd_nexarm.safety import DEFAULT_LIMITS

REST = (2029, 2078, 2032, 2113, 2048, 2048)
POSE = Pose(x=200, y=0, z=180, pitch=-60.0, roll=0, claw=0, positions=REST)


def joints(**counts: int) -> tuple[int | None, int | None, int | None, int | None, int | None, int | None]:
    names = ["base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper"]
    one, two, three, four, five, six = (counts.get(name) for name in names)
    return (one, two, three, four, five, six)


def play(
    player: Player, until_s: float, reading: tuple[int, ...] = REST, step_s: float = 0.02
) -> list[MoveServo | MoveTo]:
    """Step `player` every `step_s` from 0 to `until_s` with a fixed reading, and return everything it sent."""
    sent: list[MoveServo | MoveTo] = []
    pose = Pose(x=200, y=0, z=180, pitch=-60.0, roll=0, claw=0, positions=reading)  # pyright: ignore[reportArgumentType]
    t = 0.0
    while t <= until_s + 1e-9:
        sent += player.step(t, REST, pose)
        t += step_s
    return sent


def test_one_keyframe_glides_the_servo_there_and_ends_with_its_exact_target() -> None:
    sent = play(Player(Trajectory((JointKey(1.0, joints(base=2329)),)), 0.0, DEFAULT_LIMITS), 1.0)
    positions = [m.position for m in sent if isinstance(m, MoveServo)]
    assert positions == sorted(positions)
    assert positions[-1] == 2329 and len(positions) >= 15
    assert all(isinstance(m, MoveServo) and m.servo == 1 and m.acceleration == ACCELERATION for m in sent)


def test_goals_go_out_at_most_every_50_ms_for_each_servo() -> None:
    sent = play(Player(Trajectory((JointKey(1.0, joints(base=3000)),)), 0.0, DEFAULT_LIMITS), 0.98, step_s=0.01)
    assert len(sent) <= 21


def test_the_player_is_done_once_the_servos_read_their_targets() -> None:
    player = Player(Trajectory((JointKey(0.5, joints(gripper=1600)),)), 0.0, DEFAULT_LIMITS)
    play(player, 0.6)
    assert not player.done
    play(player, 0.7, reading=(*REST[:5], 1610))
    assert player.done


def test_it_gives_up_waiting_a_second_after_the_end() -> None:
    player = Player(Trajectory((JointKey(0.5, joints(gripper=1600)),)), 0.0, DEFAULT_LIMITS)
    play(player, 1.6)
    assert player.done


def test_relative_keyframes_add_to_where_each_servo_rests() -> None:
    sent = play(Player(Trajectory((JointKey(0.5, joints(elbow=-100)),), relative=True), 0.0, DEFAULT_LIMITS), 0.6)
    last = sent[-1]
    assert isinstance(last, MoveServo) and (last.servo, last.position) == (3, 1932)


def test_a_keyframe_outside_a_safe_range_is_refused_before_anything_is_sent() -> None:
    with pytest.raises(ValueError, match="servo 1 target 5000 is outside its safe range 0..4095"):
        Player(Trajectory((JointKey(1.0, joints(base=5000)),)), 0.0, DEFAULT_LIMITS)


def test_a_replacement_carries_on_from_the_old_curve_at_its_speed() -> None:
    old = Player(Trajectory((JointKey(1.0, joints(base=3029)),)), 0.0, DEFAULT_LIMITS)
    play(old, 0.5)
    position, velocity = old.carry(0.5)[1]
    assert position == pytest.approx(2529) and velocity > 1000
    new = Player(Trajectory((JointKey(1.0, joints(base=2600)),)), 0.5, DEFAULT_LIMITS, old.carry(0.5))
    first = new.step(0.52, REST, POSE)
    assert isinstance(first[0], MoveServo) and first[0].position > 2529


def test_tool_keyframes_go_out_as_move_to_along_the_curve() -> None:
    sent = play(Player(Trajectory((ToolKey(0.5, (None, None, 100, None, None, None)),)), 0.0, DEFAULT_LIMITS), 0.6)
    zs = [m.z for m in sent if isinstance(m, MoveTo)]
    assert zs == sorted(zs, reverse=True) and zs[-1] == 100
    assert all(isinstance(m, MoveTo) and (m.x, m.y, m.pitch) == (200, 0, -60.0) for m in sent)


def test_a_joint_keyframe_after_a_tool_keyframe_starts_from_where_the_arm_got_to() -> None:
    plan = Trajectory((ToolKey(0.3, (None, None, 100, None, None, None)), JointKey(0.6, joints(gripper=1600))))
    sent = play(Player(plan, 0.0, DEFAULT_LIMITS), 0.7)
    kinds = [type(m).__name__ for m in sent]
    assert kinds.index("MoveServo") > kinds.index("MoveTo")
    last = sent[-1]
    assert isinstance(last, MoveServo) and last.position == 1600


def test_a_tool_reading_near_the_last_pose_sent_starts_from_the_pose_sent() -> None:
    sent = MoveTo(pitch=-60.0, x=200, y=0, z=200, roll=0, claw=0, time_ms=100)
    far = MoveTo(pitch=-60.0, x=200, y=0, z=300, roll=0, claw=0, time_ms=100)
    assert settled_tool(POSE, sent) == [200, 0, 200, -60.0, 0, 0]
    assert settled_tool(POSE, far) == [200, 0, 180, -60.0, 0, 0]
    assert settled_tool(POSE, None) == [200, 0, 180, -60.0, 0, 0]


@pytest.mark.parametrize("times", [[], [0.0], [1.0, 1.0], [2.0, 1.0], [601.0]])
def test_keyframe_times_must_be_over_0_and_go_up(times: list[float]) -> None:
    with pytest.raises(ValueError):
        Trajectory(tuple(JointKey(t, joints(base=2048)) for t in times))


def test_a_tool_motion_that_ends_far_from_its_target_says_so() -> None:
    player = Player(Trajectory((ToolKey(0.3, (None, None, 100, None, None, None)),)), 0.0, DEFAULT_LIMITS)
    play(player, 0.4)
    assert player.miss(POSE).startswith("the tool ended 80 mm from its target, at x 200, y 0, z 180")
    assert player.miss(Pose(x=200, y=0, z=95, pitch=-60.0, roll=0, claw=0, positions=REST)) == ""


def test_a_joint_motion_with_a_servo_held_back_says_so() -> None:
    player = Player(Trajectory((JointKey(0.3, joints(elbow=2400)),)), 0.0, DEFAULT_LIMITS)
    play(player, 0.4)
    assert (
        player.miss(POSE)
        == "elbow reads 2032, 368 from its target 2400. Something may be in the way or holding it back."
    )
