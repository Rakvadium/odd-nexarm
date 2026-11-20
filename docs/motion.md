# Motion

The motion layer, `odd_nexarm.motion`, moves the arm's joints to target counts over a time you choose, plays sequences of such moves, and stops when asked. It reaches the arm only through `SafeArm`, so every command it sends passes the safety checks.

## A joint move

`Mover.move(target, duration_s)` takes six counts, servo 1 first. `None` leaves that servo alone. For example, this turns the base 150 counts, about 13 degrees, over 2 seconds:

```python
mover = Mover(SafeArm(transport))
mover.move((2179, None, None, None, None, None), 2.0)
```

Each moving servo gets one command, straight to its target, as Hiwonder's app does. The servo speeds up, travels, and slows down by itself, so the move is one smooth motion.

Each servo's speed is its distance over the move's time, plus 20%, at least 10 and at most the safety limit, 3400 by default. Hiwonder's app works out speeds the same way, in `ServoTab._calc_time_based_speed`, and adds the same 20% so a servo still arrives on time after speeding up and slowing down. See [How command 5 gets its speeds](protocol.md#how-command-5-gets-its-speeds). Each servo's speed fits its own distance, so they all end together. Every move goes out at acceleration 50. The app sends 100.

Then it waits for the move's time to pass and for every moving servo to read within 80 counts of its target, or 1 second past the move's time, whichever comes first.

Until 2026-10-27 the safety layer refused any step over 100 counts, so the motion layer sent a long move as 60-count chunks and waited for each to land. Each chunk sped up and stopped, and the arm only reports where it is every 200 ms, so a long move went move, stop, move, stop. The step limit is gone. Since 2026-11-20 the safety layer only guards the hardware, so how gentle a move is depends on its time.

A target outside a servo's safe range is refused before anything is sent. By default the safe range is every count a servo takes, 0 to 4095.

## Trajectories

Agents move the arm with trajectories, keyframes the arm glides through in one smooth motion, by joint counts or by tool pose. A new one replaces a running one mid-motion. See [Trajectories](web.md#trajectories) and `odd_nexarm.motion.trajectory`.

## Goals, not readings

A loaded joint rests short of its goal, and that gap holds its weight. The real elbow rests 8 to 18 counts short after lowering and 36 to 41 counts short after lifting. See [What the hold check measured](protocol.md#what-the-hold-check-measured) and [What the web server run measured](protocol.md#what-the-web-server-run-measured). So the motion layer tells apart two kinds of count:

- A target is a count we sent. `SafeArm.goals` keeps the last one sent to each servo.
- A reading is a count the arm reports in its pose.

A servo rests at its last goal when it reads within 80 counts of it, `SETTLED_COUNTS` in `odd_nexarm.safety`. Otherwise it is wherever it reads. `settled_goal` there is the one rule, and four things use it. A move starts from it, `Mover.where()` returns it, a hold re-sends it, and a live drive starts from it. So record a pose with `Mover.where()`. A pose recorded from readings would play back with the elbow up to 49 counts lower, and lower again each time.

## Stop

`Mover.stop()` makes the running move send a hold and return `False`. It may be called from any thread, such as a web server's. It only raises a flag. The thread running the move sees it within about 20 ms, sends the hold, and returns.

One `Mover` runs one move at a time. Starting a second move while one runs raises `RuntimeError`. Only the thread running the move touches `SafeArm`.

A servo that was moving stops where it should be by now: its start plus its speed times the time since its command went out, but no further than its target. That ignores speeding up, so it is a little ahead of the servo. It goes no further than the newest reading carried on at the servo's speed since that pose came, plus 0.3 s at that speed to slow down in, `BRAKE_S` in `odd_nexarm.motion.plan`, so a servo held back by a load stops near where it is, and never back past where it started, so a loaded servo that barely moved does not sag. A hold to the newest pose would turn it back, because that pose can be 200 ms old, nearly 300 counts behind a servo moving at 1440 counts a second. Its stop keeps the speed and acceleration of its move, so it brakes as hard as it was told to. The hold's speed 100 and acceleration 20 would carry it past its stop, and it would turn back. Every other servo gets the usual hold, which re-sends its goal when it reads within 80 counts of it.

A live drive does not stop this way. See [Drive live](web.md#drive-live).

## Poses and sequences

`Library` reads and writes JSON files in `moves/` at the repo root.

- `moves/poses/<name>.json` holds six counts, such as `[2029, 2078, 2032, 2113, 2048, 2048]`. `null` leaves that servo alone.
- `moves/sequences/<name>.json` holds a list of steps. Each step has `pose`, a pose name, or `counts`, six counts, plus `duration_s` and an optional `pause_s`.

A name is lowercase words joined by hyphens, such as `look-left`. Every file is checked against the safety ranges when it is read and before it is written.

The examples are `rest`, the arm's measured rest pose on 2026-10-26, and `look-left`, the base turned 150 counts from it, and the sequence `look-around`, which goes to `look-left` and back. Counts going up turn the base to the arm's own left, which is the viewer's right when facing the arm (checked on the arm on 2026-10-26), so `look-left` means the arm's left.

`Mover.play(library.sequence("look-around"))` plays a sequence.

## Next

Coordinate moves, command 8 `MoveTo`, are not here. The safety layer has no rule for them, so it refuses every one. A rule needs a check that the pose is reachable and that the arm's path to it stays in a safe space. Then the motion layer can add moves by tool position.

The fake arm turns a servo at one count per second for each unit of speed. That rate comes from the app's speed formula and is a guess until the motion check times a real move.
