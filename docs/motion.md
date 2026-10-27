# Motion

The motion layer, `odd_nexarm.motion`, moves the arm's joints to target counts over a time you choose, plays sequences of such moves, and stops when asked. It reaches the arm only through `SafeArm`, so every command it sends passes the safety checks.

## A joint move

`Mover.move(target, duration_s)` takes six counts, servo 1 first. `None` leaves that servo alone. For example, this turns the base 150 counts, about 13 degrees, over 2 seconds:

```python
mover = Mover(SafeArm(transport))
mover.move((2179, None, None, None, None, None), 2.0)
```

The safety layer refuses any move more than 100 counts from where a servo rests. See [Goals, not readings](#goals-not-readings). So the motion layer cuts a longer move into chunks of at most 60 counts per servo. Every moving servo gets a move in every chunk, so they all end each chunk together.

Each servo's speed is its distance over the move's time, at least 10 and at most the safety limit of 400. Hiwonder's app works out speeds the same way, in `ServoTab._calc_time_based_speed`. See [How command 5 gets its speeds](protocol.md#how-command-5-gets-its-speeds). The app adds 20% so a servo arrives early. The motion layer leaves that out, so a servo is still moving when its next chunk goes out.

Before each chunk after the first, it waits for the chunk's time to pass and for every moving servo to read within 60 counts of its goal. The safety layer measures the next chunk from that goal, so each chunk is a step of at most 60, under the limit of 100. A servo resting short of its goal may still travel up to 60 plus 60, 120 counts, from what it reads in one chunk. In general one command may move a servo up to the step limit plus 60 from its reading. If a servo is still more than 60 counts away 1 second after the chunk's time, the next chunk goes out anyway. The safety layer then measures it from the reading and refuses it if the step is over 100. A refusal ends the move and reaches the caller as `Refused`.

A target outside a servo's safe range is refused before anything is sent.

## Goals, not readings

A loaded joint rests short of its goal, and that gap holds its weight. The real elbow rests 8 to 18 counts short after lowering and 36 to 41 counts short after lifting. See [What the hold check measured](protocol.md#what-the-hold-check-measured) and [What the web server run measured](protocol.md#what-the-web-server-run-measured). So the motion layer tells apart two kinds of count:

- A target is a count we sent. `SafeArm.goals` keeps the last one sent to each servo.
- A reading is a count the arm reports in its pose.

A servo rests at its last goal when it reads within 60 counts of it, `SETTLED_COUNTS` in `odd_nexarm.safety`. Otherwise it is wherever it reads. `settled_goal` there is the one rule, and four things use it. A move starts from it, `Mover.where()` returns it, a hold re-sends it, and the safety layer measures each step from it. So record a pose with `Mover.where()`. A pose recorded from readings would play back with the elbow up to 41 counts lower, and lower again each time.

## Stop

`Mover.stop()` makes the running move send a hold and return `False`. It may be called from any thread, such as a web server's. It only raises a flag. The thread running the move sees it within about 20 ms, sends the hold, and returns.

One `Mover` runs one move at a time. Starting a second move while one runs raises `RuntimeError`. Only the thread running the move touches `SafeArm`.

The hold re-sends a servo's goal when it reads within 60 counts of it, so a servo near the end of its chunk finishes that chunk. A stop can land up to about 60 counts past where the servo was.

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
