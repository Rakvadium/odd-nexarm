# What agent runs taught us

Each run gives one agent only a task sentence and the arm's tools. After each run, its full transcript is read for
what it struggled with, repeated, or got confused by. A pattern seen in a run gets a general fix, never one aimed at
the task.

## Run 1, 2026-11-20: red die to the fire symbol

Succeeded in about 2 minutes, 17 motions, through the MCP tools.

- The MCP instructions reached the agent cut off, so it read `guide.md` from disk. Fix: a `guide` tool, and short
  instructions that point to it.
- Most of its effort went into mapping camera pixels to millimeters. It moved to x 220, 310, 350, 365, and 375 to
  measure a pixels-per-mm scale against the arm. Fix: a camera calibration that draws a table grid in millimeters on
  every picture.
- A tool move out of the arm's reach did nothing and still ended `finished`. The agent guessed it was out of reach.
  Fix: a tool motion that ends far from its target says so in its outcome.
- At 365 mm out, the gripper could not get low pointing straight down, so it tilted to pitch -75. Fix: the guide says
  far reaches need a shallower pitch.
- It told it had the die from the gripper reading short of its goal. Fix: the guide says so.

## Run 2, 2026-11-20: put the table back the way it was in scene start

Succeeded in about 1 minute, 6 motions. The red die went from the fire symbol back to about x 360, y 1, within a
die's width of where `start` shows it.

- The `guide` tool, scenes, and the new outcome messages all worked as meant. It read "gripper reads 2210, 290 from
  its target 2500" as holding the die.
- Like run 1, it closed the gripper hard toward shut and judged the grip by where it stopped. Then it eased off by
  hand. Two runs doing the same dance, and squeezing hard meanwhile. Fix: a `grip` tool that closes until the jaws
  meet something, then holds 40 counts past that.
- It still placed things by eye, and looked for a grid that was not calibrated yet. The calibration waits on a
  colored marker on the jaws.

## Run 3, 2026-11-20: green die to the fire symbol

Succeeded in about 2 minutes, 11 motions. The first run with the whole scene workflow, and the first with `grip`,
which held on the first try.

- The guide said both "save `done`" and "put things back to `start`", and the agent read cleanup as undoing the task,
  so it left the die in place. The owner wants cleanup to be part of every task. Fix: the guide says so plainly, and
  that `done` is the proof.
- It wondered why every joint's `goal` was `null` during tool moves. Fix: the guide explains it.
- It looked for a grid and saw none, with nothing saying why. Fix: `look` says when a camera is not calibrated.
- Lifting while holding came up 17 and 26 mm short, with pitch drifting to -97 or -99, and the reach message said so
  each time. The guide already warns about sag.

## Run 4, 2026-11-20: put the table back the way it was in scene start

Succeeded. The green die went from the fire symbol back to about x 163, y -71, against x 162, y -75 in the `start`
run 3 saved. It placed the die from the scene's notes in mm and the arm's own tool pose, then checked the pictures.
Writing positions in mm in scene notes is what made this quick. No new pattern.

## Run 5, 2026-11-20: blue die to the fire symbol, Grok 4.7 through Cursor

Stopped by the owner after about a minute, before any motion.

- The MCP server failed to connect in Cursor. Cursor starts MCP servers outside the repo, where `uv run nexarm-mcp`
  finds no such program. Fix: `.cursor/mcp.json` runs `uv run --directory ${workspaceFolder} nexarm-mcp`.
- It fell back to the `nexarm` command as AGENTS.md says, but Cursor's file reading returned the JPEGs as empty text,
  so it could not see. It then took positions from old scene notes, said the table matched them, and began writing
  its own color search instead of saying it was blind. Fix: the guide and the command's output say to stop and say
  so when the pictures cannot be seen, and never to move from guesses.

## Run 6, 2026-11-20: blue die to the fire symbol, Grok 4.7 through Cursor, again

Cancelled after two motions, which only hovered above the table.

- The MCP server still did not load. Cursor ignored the project's `.cursor/mcp.json` entirely; its per-project MCP
  list held only the user-level servers. Fix: register `robot-arm` in the user's `~/.cursor/mcp.json`, with the
  repo's absolute path.
- Worse, its file reader again returned each JPEG as empty, and it wrote "I can see the images" anyway, then moved
  the arm from what it guessed. The guide's rule to stop when blind was in front of it and did not hold. A rule in
  prose cannot stop a model that believes it sees. Lesson: an agent must get pictures as images through MCP, never
  as files, unless its file reader is known to show images. Cursor's does not.

## Run 7, 2026-11-20: blue die to the fire symbol, Grok 4.7 with the MCP tools

Stopped by the owner after 44 minutes and about 110 motions. It never held the die, and moved nothing on the table.

- Its first estimate was x 250, y -70. The die is at about x 320, y -104, where Fable 5.2 gripped it later. It judged
  its aim by hovering the gripper 70 to 90 mm up and comparing it with the die on the table. From the side cameras a
  raised gripper looks shifted, and it ended around x 365, about 45 mm past the die. (I first logged the die at
  x 250 and Grok 115 mm off. Fable's grip showed that was wrong.) From there it only searched locally, writing "the die
  is directly under the jaws" while it was not. Weak visual grounding, made worse by no grid.
- It read `docs/agent-findings.md` and old scene notes, and quoted the red die's x 372 from them. Fix: benchmark
  runs start in an isolated arena folder, with scenes cleared.
- It asked for a target past the arm's reach, and the arm sagged into the table at z -9. Fix: the safety layer
  refuses tool targets whose wrist would be more than 370 mm from the shoulder.
- Its jaws, tilted at pitch -73, met the mat at z 6 to 13 and stopped short of shut. It read each as almost
  holding the die, which kept it searching in the wrong place. Fix: `grip` warns when it closes below z 12, and the
  guide says jaws stop short on the table too.

## Gauntlet 1, 2026-11-20: blue die, Composer 2.5, in the arena

Stopped after its model call hung for over 10 minutes with no output. About 2 minutes of real work, 9 motions, no
die held.

- It called `move_tool` with its fields nested in a `tool` object, the way trajectory keyframes take them. The MCP
  SDK silently drops unknown arguments, so the move went nowhere and still ended `finished`. It concluded `move_tool`
  was broken and switched to raw joint moves. Our bug. Fix: every MCP tool now refuses arguments it does not take,
  with an error naming them.
- It placed the blue die on the +y side, the opposite of where it is, from reading ShortSide's left as +y. The guide
  says +y is to the right in ShortSide.

## Gauntlet 2, 2026-11-20: blue die, Haiku 5.5, in the arena

Gave up after about 2 minutes, three grasps that closed on nothing, and returned to `ready`. Honest report, no
claims of success. The blue die was nudged a few mm.

- It judged the blue die to be near the edge of reach. It is fairly far out, at about x 320, y -104, but inside the
  reach. It never closed the jaws around it.
- Once it pressed the arm into the table, to a reported z of -4, on a target inside the reach limit. The reach guard
  does not catch a target simply aimed too low.
- It asked for camera calibration as its first suggestion.

## Gauntlet 3, 2026-11-20: blue die, Fable 5.2, in the arena

Succeeded in about 2 minutes. Picked up the blue die at x 319, y -104 by the tool reading, placed it on the flame,
saved `done` showing it there, then put it back within a few mm and returned to `ready`. The full scene workflow,
done as the guide says.

## A mistake of mine during the gauntlet

`t3_thread_wait` can return "timed out" long before its timeout. I took one such return as ten minutes of silence
and interrupted Composer 2.5 about 2.5 minutes into its run, while it was working: it had just corrected which side
the die was on. Its run does not count, and it gets a rerun. Judge stalls by the thread's timestamps, not by a wait
returning.

## Gauntlet 4, 2026-11-20: blue die, Sonnet 5.5, in the arena

Succeeded in about 2 minutes. Hovered over its estimate, checked it against both views, picked up the die, placed it
on the flame, saved `done` showing it there, and put it back about 10 mm closer to the logo than it started. Full
scene workflow.

## Gauntlet 5, 2026-11-20: blue die, Opus 5.5, in the arena

Succeeded in about 5.5 minutes. Nudged the die a few mm while finding it, gripped it, found the arm would not lift
straight up at that reach and pulled it inward while lifting, dropped it near the logo's back edge, then picked it up
again to center it. Saved `done` with the die on the flame, and put it back 2 to 3 cm from its start, which it said.
Slower than Fable and Sonnet because it corrected a placement it judged off-center.

## Gauntlet 6, 2026-11-20: blue die, Composer 2.5 rerun, in the arena

Stopped at the 15-minute cap without holding the die. A fresh thread, with no history and no scene notes. It used
only the robot-arm tools, and read no files. The new strict arguments caught its nested `tool` call at once, and it
switched to the right shape. It hovered over the green die, the red die, and the center by mistake, made several
missed grips, and the new `grip` warning flagged one false grasp on the table. Its guesses clustered about 2 to 3 cm
short of where Opus had left the die, the same depth error every failing model made.

Both Composer runs sent a first keyframe at `at_s: 0` and got a refusal. Fix: a first keyframe at 0 s now goes
right away.

# Gauntlet results, 2026-11-20

Same task for every model: "Use the Robot Arm to pick up the blue die and place it on the fire symbol on the mat."
Each in the isolated arena folder, scenes cleared, one at a time, no hints. The blue die sits at about x 320,
y -104, fairly far out but inside the reach.

| Model | Result | Time | Notes |
| --- | --- | --- | --- |
| Fable 5.2 | Placed it, cleaned up | about 2 min | The full scene workflow, back within a few mm |
| Sonnet 5.5 | Placed it, cleaned up | about 2 min | The full scene workflow, back about 10 mm off |
| Opus 5.5 | Placed it, cleaned up | about 5.5 min | Re-centered an off-center drop, back 2 to 3 cm off |
| Haiku 5.5 | Gave up honestly | about 2 min | Three missed grips, said so, asked for calibration |
| Composer 2.5 | Did not hold it | 15 min cap | Wandered among dice, missed grips |
| Grok 4.7 | Did not hold it | 44 min, stopped | Ran in the repo before the arena; not comparable |
| Grok 4.6 | Not run | | Not available in this setup |

What separates them:

- Finding the die from two side views is the whole contest. Every failure was a localization error, judging how far
  along a camera's line of sight something is, or matching a raised gripper to a die on the table. Every success
  checked both views and brought the gripper close to the table before trusting the line-up.
- The weaker models found our bugs: arguments silently dropped, a first keyframe at 0 s refused, jaws on the table
  read as a grip. Each is now fixed in a general way.
- Pressing into the table still happens, on targets aimed too low but within reach. The reach guard does not catch
  that.
- Reporting was honest across the board: Haiku said it failed, and the three that succeeded said exactly where they
  left the die.

Next levers, in order: calibrating the cameras so pictures carry the millimeter grid (the biggest one, and an assist
level, since it makes the task easier), and a third camera looking down from above.

# Cameras calibrated, 2026-11-20

No tape marker was on the jaws, so the calibration was done by hand. First try: held the tip at 12 points 35 to
146 mm above the table, read each tip's pixel from gridded close-ups, and fitted a full 3-by-4 projection per
camera. It fitted the points to 4 and 10 px but put the same die 30 to 70 mm apart in the two cameras, because the
fit extrapolates down to the table. Second try, the one kept: touched the tip to the mat at six clear spots and
fitted a flat table-to-pixel mapping per camera. That fits to under 5 px, and the two cameras now place each die
within 8 to 22 mm of each other (13 mm on average), matching where earlier runs gripped them. The grid is valid at
table height only.

Both cameras had been moved to wider views since the morning, so any earlier calibration would have been stale.
`tools/calibrate_cameras.py` still fits the 3D projection from a marker; it should switch to table touches.

The blue die was put back at about (321, -95) before the reruns, where the three successful models found it.

## Rerun with the grid, 2026-11-20: blue die, Haiku 5.5

Gave up after about 2.5 minutes. It used the grid but said "the grid labels in the LongSide view are confusing and
don't clearly line up". It placed the blue die 40 mm off and the red die 75 mm off. It pushed the blue die about
50 mm toward +y and twice pinned the tip against the table. Fix: the grid labels each x line at three places along
it and each y line at two, on round hundreds, so every area of the table has numbers close by.

After this run I tried to put the blue die back and missed it myself. It stays at about (330, -70) for the
remaining reruns, 25 to 30 mm from where the first gauntlet found it.

## Rerun with the grid, 2026-11-20: blue die, Composer 2.5

Did not place the die in about 13.5 minutes, ending on its own. It used the grid ("blue die near x 280"), made
many missed grips, and saw the blue die "stacked on the red die" when the two only lined up from LongSide. Nothing
was stacked. To get around the reach, it tried sweeping and "light rams" to push the die inward, which pushed it
further out instead, to about x 360 to 370. It asked for the die to be moved within reach.

New pattern: pushing objects to fix a reach problem. The guide says to be delicate. It may need to say outright not
to push or sweep objects unless the task asks for it.

## The arm reaches further than the agents thought, 2026-11-20

The owner pointed out the arm reaches the blue die fine. Haiku and Composer both concluded it was out of reach,
because they tried to grip pointing straight down. Straight down, the wrist must sit right above the tip, so the tip
reaches only about x 340 near the table. Tilted to pitch -60, the same arm reaches about x 400: at x 380, y -80,
z 15 the wrist needs 390 mm straight down but 319 mm at pitch -55. Checked on the arm: a pitch -55 move reached x 371.
The guide said only "tilt to pitch -75 or so", and a refusal said nothing about tilt. Fix: a refusal for reach names
the steepest tilt that reaches with 15 mm to spare, and the guide gives the reach for each tilt. The guide also says
not to push or sweep objects unless the task asks.

## Rerun with the grid, 2026-11-20: blue die, Grok 4.7, in the arena

Stopped after 52 minutes, past the 15-minute cap I failed to enforce. 222 motions, 1 refused. The owner suspected
the reach guard. It was not: Grok reached x 400 to 417 at y -170 to -180, further than the die at about x 385,
y -75. It read the die from the grid as x 322, y -82, about 60 mm short. Its first straight-down move to x 322 ended
at x 338 and 24 mm low, because the sag at full stretch pushes the tip out as well as down, and it took that for an
overshoot. Then it checked its aim with the gripper 100 mm up, where a raised gripper lines up with things further
back, and it drifted 90 mm toward the back wall and stayed there.

Fix: gridded pictures carry a magenta ring on the table directly under the gripper's tip, labeled with its height.
An agent lines the ring up with the object's base, on the same flat grid, instead of matching a raised gripper by
eye. The guide says so. On the arm, the ring showed the true spot under the tip, while ShortSide showed the gripper
itself well up and to the left of it.

The blue die is at about x 385, y -75 for the next reruns, near the edge of reach. That is harder than where the
first gauntlet found it.

## Agents get plain pictures, 2026-11-20

After seeing the grid and tool ring at the size an agent gets them (768 px, a ring about 15 px across, labels
piled up around the die), the owner decided agents should just get the image. `look` and `show_scene` return the
camera pictures with nothing drawn on them, and the guide no longer mentions a grid. The calibration and overlays
stay in the server for people: the live view still takes `?grid=true`.

For the record: the three successes (Fable 5.2, Sonnet 5.5, Opus 5.5) all had plain pictures. The grid only
appeared in reruns of models that had already failed, and it rescued none of them.

## Far die, 2026-11-20: blue die near the edge of reach, Sonnet 5.5, plain pictures

Succeeded: the pick and place took about 2 minutes, about 4.5 with cleanup. The blue die sat at about x 390,
y -70, where Grok 4.7, Haiku 5.5, and Composer 2.5 had all failed or given up. Sonnet needed "a few approach
adjustments" at the edge of reach, placed it on the flame, saved `done`, and put it back a few cm from its start.
It saved `start` late, with the gripper already at the die, and said so.

Conclusion, for the owner's question: the setup lets an agent pick up the die there. The arm reaches, the tools
work, and plain pictures carry enough. The failures are gaps in those models' skill at placing the gripper from
camera pictures, not something in the setup making an agent think it cannot reach.
