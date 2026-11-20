"""`Curve`, the smooth path a trajectory follows through its keyframes."""

import pytest

from odd_nexarm.motion.curve import Curve


def line(times: list[float], values: list[float], start_velocity: float = 0.0) -> Curve:
    return Curve(tuple(times), tuple((v,) for v in values), (start_velocity,))


def test_the_curve_passes_through_every_point_and_rests_at_the_end() -> None:
    curve = line([0, 1, 2], [0, 100, 300])
    assert [curve.at(t)[0][0] for t in (0, 1, 2, 5)] == pytest.approx([0, 100, 300, 300])
    assert curve.at(2)[1] == (0.0,)


def test_one_segment_eases_in_and_out_and_is_fastest_halfway() -> None:
    curve = line([0, 1], [0, 100])
    speeds = [curve.at(t)[1][0] for t in (0.0, 0.25, 0.5, 0.75, 1.0)]
    assert speeds[0] == speeds[-1] == 0
    assert speeds[2] == pytest.approx(150) and speeds[1] == pytest.approx(speeds[3])


def test_an_inner_point_is_passed_moving_not_stopped() -> None:
    curve = line([0, 1, 2], [0, 100, 200])
    assert curve.at(1)[1][0] == pytest.approx(100)


def test_a_turn_back_or_a_hold_stops_at_the_point_without_overshooting_it() -> None:
    turn = line([0, 1, 2], [0, 100, 0])
    hold = line([0, 1, 2], [0, 100, 100])
    samples = [t / 100 for t in range(201)]
    assert max(turn.at(t)[0][0] for t in samples) == pytest.approx(100)
    assert max(hold.at(t)[0][0] for t in samples) == pytest.approx(100)


def test_a_start_velocity_carries_on_from_a_moving_curve() -> None:
    curve = line([0, 1], [0, 100], start_velocity=300)
    assert curve.at(0)[1][0] == 300
    assert curve.at(0.1)[0][0] > line([0, 1], [0, 100]).at(0.1)[0][0]


@pytest.mark.parametrize(("times", "values"), [([0], [1]), ([1, 2], [0, 1]), ([0, 1, 1], [0, 1, 2])])
def test_times_must_start_at_0_and_go_up(times: list[float], values: list[float]) -> None:
    with pytest.raises(ValueError):
        line(times, values)
