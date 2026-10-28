"""The pure drive step: one move per pushed servo, topped up before it gets there, and a stop when let go."""

from odd_nexarm.motion.drive import NO_TRIPS, drive_step
from odd_nexarm.motion.plan import Trip
from odd_nexarm.protocol import MoveServo
from odd_nexarm.safety import DEFAULT_LIMITS

REST = (2029, 2078, 2032, 2113, 2048, 2048)


def go(servo: int, position: int, speed: int) -> MoveServo:
    return MoveServo(servo=servo, acceleration=50, position=position, speed=speed)


def test_a_push_sends_one_move_half_a_second_ahead_at_the_pushed_speed() -> None:
    trips, moves = drive_step(NO_TRIPS, REST, REST, 0.0, (400, 0, 0, 0, 0, -100), 0.0, DEFAULT_LIMITS)
    assert moves == [go(1, 2229, 400), go(6, 1998, 100)]
    assert trips[0] == Trip(2029, go(1, 2229, 400), 0.0)
    assert trips[1:5] == (None, None, None, None)


def test_a_steady_push_sends_nothing_more_until_the_servo_is_halfway_to_its_goal() -> None:
    trips, _ = drive_step(NO_TRIPS, REST, REST, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    # 0.2 s in, the base should be 80 counts along, 120 from its goal, more than half the 200 lead.
    trips, moves = drive_step(trips, REST, (2109, *REST[1:]), 0.2, (400, 0, 0, 0, 0, 0), 0.2, DEFAULT_LIMITS)
    assert moves == []
    # 0.3 s in, 120 along, 80 from its goal. It gets a new goal 200 ahead of where it should be.
    trips, moves = drive_step(trips, REST, (2149, *REST[1:]), 0.3, (400, 0, 0, 0, 0, 0), 0.3, DEFAULT_LIMITS)
    assert moves == [go(1, 2349, 400)]
    assert trips[0] == Trip(2149, go(1, 2349, 400), 0.3)


def test_a_new_speed_gets_a_new_move_and_a_small_wobble_does_not() -> None:
    trips, _ = drive_step(NO_TRIPS, REST, REST, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    trips, wobble = drive_step(trips, REST, REST, 0.0, (420, 0, 0, 0, 0, 0), 0.05, DEFAULT_LIMITS)
    _, faster = drive_step(trips, REST, (2049, *REST[1:]), 0.05, (800, 0, 0, 0, 0, 0), 0.05, DEFAULT_LIMITS)
    assert (wobble, faster) == ([], [go(1, 2449, 800)])


def test_letting_go_stops_a_servo_where_it_should_be_by_now_so_it_slows_into_it() -> None:
    trips, _ = drive_step(NO_TRIPS, REST, REST, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    # The newest pose is 0.1 s old and reads 40 along. Carried on at 400, it should be 80 along now.
    trips, moves = drive_step(trips, REST, (2069, *REST[1:]), 0.1, (0, 0, 0, 0, 0, 0), 0.2, DEFAULT_LIMITS)
    assert (trips, moves) == (NO_TRIPS, [go(1, 2109, 400)])


def test_a_servo_held_back_by_a_load_stops_near_where_it_reads() -> None:
    trips, _ = drive_step(NO_TRIPS, REST, REST, 0.0, (0, 0, 400, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    # 1 s in it should be at its goal, 200 along, but it reads only 10 along in a fresh pose. It stops 0.3 s at 400,
    # 120 counts, past its reading, the room a moving servo needs to slow down.
    trips, moves = drive_step(
        trips, REST, (2029, 2078, 2042, 2113, 2048, 2048), 1.0, (0, 0, 0, 0, 0, 0), 1.0, DEFAULT_LIMITS
    )
    assert moves == [go(3, 2162, 400)]


def test_a_loaded_servo_that_reads_below_its_start_stops_at_its_start_and_does_not_sag() -> None:
    trips, _ = drive_step(NO_TRIPS, REST, REST, 0.0, (0, 0, 400, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    _, moves = drive_step(
        trips, REST, (2029, 2078, 1900, 2113, 2048, 2048), 0.05, (0, 0, 0, 0, 0, 0), 0.05, DEFAULT_LIMITS
    )
    assert moves == [go(3, 2032, 400)]


def test_a_goal_stops_short_of_the_safe_range_edge_and_is_not_resent_there() -> None:
    near_edge = (3700, *REST[1:])
    trips, moves = drive_step(NO_TRIPS, near_edge, near_edge, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    assert moves == [go(1, 3735, 400)]
    _, moves = drive_step(trips, near_edge, (3735, *REST[1:]), 0.2, (400, 0, 0, 0, 0, 0), 0.2, DEFAULT_LIMITS)
    assert moves == []


def test_a_servo_already_past_the_edge_margin_is_not_pulled_back() -> None:
    past = (3745, *REST[1:])
    trips, moves = drive_step(NO_TRIPS, past, past, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    assert (trips, moves) == (NO_TRIPS, [])


def test_reversing_sends_a_move_the_other_way_from_where_it_should_be() -> None:
    trips, _ = drive_step(NO_TRIPS, REST, REST, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    _, moves = drive_step(trips, REST, (2069, *REST[1:]), 0.1, (-400, 0, 0, 0, 0, 0), 0.1, DEFAULT_LIMITS)
    assert moves == [go(1, 1869, 400)]
