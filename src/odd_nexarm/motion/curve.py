"""A smooth path through timed points, in any number of dimensions. Pure math, with no I/O or clocks.

A trajectory gives a few keyframes, and the arm should glide through them, not stop at each one. `Curve` joins the
points with cubic pieces, so position and velocity change smoothly. The velocity at each inner point comes from the
slopes on either side of it. Where the path turns back, or holds still on one side, that velocity is 0, so the curve
never swings past a point it was given. A gripper told to close to 1500 never closes further than 1500 on the way.
"""

from dataclasses import dataclass
from itertools import pairwise


@dataclass(frozen=True)
class Curve:
    """Passes through `points[i]` at `times[i]` seconds. `times` start at 0 and go up.

    `start_velocity` is the velocity at time 0, one number per dimension, so a path can carry on from a moving one.
    The velocity at the last point is 0, so the path comes to rest there.
    """

    times: tuple[float, ...]
    points: tuple[tuple[float, ...], ...]
    start_velocity: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.times) != len(self.points) or len(self.times) < 2:
            raise ValueError("a curve needs a time for each point, and at least two points")
        if self.times[0] != 0 or any(b <= a for a, b in pairwise(self.times)):
            raise ValueError(f"times must start at 0 and go up, not {list(self.times)}")

    @property
    def end_s(self) -> float:
        return self.times[-1]

    def at(self, t: float) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """The position and velocity at `t` seconds. Before 0 it is the first point, after the end the last, both
        at rest."""
        if t <= 0:
            return self.points[0], self.start_velocity
        if t >= self.end_s:
            return self.points[-1], tuple(0.0 for _ in self.points[-1])
        i = next(i for i in range(len(self.times) - 1) if t < self.times[i + 1])
        t0, t1 = self.times[i], self.times[i + 1]
        h = t1 - t0
        s = (t - t0) / h
        positions: list[float] = []
        velocities: list[float] = []
        for d in range(len(self.points[0])):
            p0, p1 = self.points[i][d], self.points[i + 1][d]
            m0, m1 = self._velocity(i, d), self._velocity(i + 1, d)
            # Cubic Hermite basis functions and their derivatives.
            positions.append(
                (2 * s**3 - 3 * s**2 + 1) * p0
                + (s**3 - 2 * s**2 + s) * h * m0
                + (-2 * s**3 + 3 * s**2) * p1
                + (s**3 - s**2) * h * m1
            )
            velocities.append(
                ((6 * s**2 - 6 * s) * p0 + (3 * s**2 - 4 * s + 1) * h * m0 + (-6 * s**2 + 6 * s) * p1) / h
                + (3 * s**2 - 2 * s) * m1
            )
        return tuple(positions), tuple(velocities)

    def _velocity(self, i: int, d: int) -> float:
        """The velocity the curve passes point `i` with, in dimension `d`."""
        if i == 0:
            return self.start_velocity[d]
        if i == len(self.times) - 1:
            return 0.0
        before = (self.points[i][d] - self.points[i - 1][d]) / (self.times[i] - self.times[i - 1])
        after = (self.points[i + 1][d] - self.points[i][d]) / (self.times[i + 1] - self.times[i])
        if before * after <= 0:
            return 0.0
        # The harmonic mean of the two slopes. It leans to the smaller one, which keeps the curve from overshooting.
        return 2 / (1 / before + 1 / after)
