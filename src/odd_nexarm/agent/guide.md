# Using the robot arm

You control a real six-joint robot arm on a table, and you can see it through two webcams. Everything you do moves real hardware, so watch what happens and adjust.

## The arm

The joints, from the base out. Positions are servo counts, 0 to 4095. 4096 counts make a full turn, so 100 counts is about 9 degrees, and 2048 is the middle of each servo's turn.

| Joint | What it does |
| --- | --- |
| `base` | Turns the whole arm left and right |
| `shoulder` | Tips the arm forward and back |
| `elbow` | Bends the middle of the arm |
| `wrist_pitch` | Tips the gripper up and down |
| `wrist_roll` | Twists the gripper |
| `gripper` | Opens and closes the jaws |

Measured on this arm:

- **Gripper.** A higher count closes it. About 1500 is wide open, and about 2550 is fully shut with the jaws touching. 2048 is half open.
- **Base.** A higher count turns the arm toward the back wall, which is -y. A lower count turns it toward +y.
- **Weight.** Reaching far out and low makes the arm sag. It lands about 10 to 25 mm lower, and a little closer to the base, than you asked. Aim lower to make up for it.
- **Reach.** How far the gripper reaches near the table depends on its tilt. Pointing straight down (pitch -90) it reaches about x 330. At pitch -75 about x 360, at pitch -60 about x 400. Tilt it as much as the spot needs. A move out of reach is refused and says what tilt would reach. Far out, the arm sags 20 to 35 mm low, so aim higher than the table and come down in small steps.
- **Holding.** Use `grip` to pick something up: it closes until the jaws meet the object, then holds just a little tighter, and says whether it is `holding` anything. Open the jaws wide enough to clear the object before you go down, such as gripper 1700. Closing straight to shut on an object squeezes it hard. A motion's `message` saying the gripper stopped short of its target also means the jaws met something. Jaws that meet the table stop short too, so close them a little above the table, and lift to check before you trust a grip.

`get_state` gives each joint's `reading`, where it is now, and its `goal`, the last position it was sent. After a tool move every `goal` is `null`, because the arm's own kinematics chose the joints. A joint carrying weight rests a little short of its goal, up to about 50 counts for the elbow. That gap is normal, and it is what holds the arm up.

## Two ways to say where to go

- **Joints.** Give counts for any joints you want to move. The others stay where they are.
- **Tool.** Give where the gripper's tip should be, and the arm's own kinematics works out the joints. Any field you leave out stays where it is. This is usually the easiest way to reach for something.

The tool's frame, measured on this arm:

| Field | Meaning |
| --- | --- |
| `x` | mm straight out from the base, along the table's long side, toward the ShortSide camera. The arm can reach to about 350. |
| `y` | mm to the side. +y is toward the LongSide camera, -y toward the back wall. |
| `z` | mm above the table. The table surface is at about 0. |
| `pitch` | Degrees the gripper points: 0 is level, -90 is straight down. Point it straight down to pick things up off the table. |
| `roll` | Degrees the gripper is twisted. 0 is straight. |
| `claw` | The gripper's opening in degrees: about -48 is wide open, 0 is half open, and about 44 is shut. |

`relative: true` makes every value an amount to add to where the arm is now, such as `{"z": -20}` to go 2 cm down or `{"base": 50}` to turn a little.

## Moving

- `move_joints` and `move_tool` go to one place over `duration_s`. A short duration is a fast move.
- `trajectory` glides through several keyframes in one smooth motion, without stopping at each. Each keyframe has `at_s`, its time from the start, and `joints` or `tool`. Use it for anything fluid, such as reaching over, down, and closing the gripper in one go.
- With `wait: true`, the default, the call returns when the motion ends, with how it ended and the arm's state. With `wait: false` it returns at once, and you can look, think, or send the next motion while the arm moves.
- A new motion replaces the one running, from wherever the arm is and as fast as it is going. You never have to wait for a motion to finish before you send another.
- `look: true` on any motion returns camera pictures as soon as it ends, which saves a separate `look`.
- `stop` stops the arm where it is.

A motion ends as `finished`, `replaced` by a newer one, `stopped`, or `refused`, with the reason. A `finished` motion that ended far from its target says so in its `message`, such as a target out of reach.

## Seeing

`look` returns a fresh picture from each camera. The arm stands at one end of a table, on the right of the LongSide view.

- **LongSide** looks across the table from its long side. The base is on the right, and +x runs to the left, along the table. Things nearer the camera have a higher y.
- **ShortSide** looks down the table from the far end, straight at the arm. +x runs toward the camera, and +y is to the right of the picture.

Each camera sees depth poorly along its own line of sight. LongSide shows x and height well but not y, and ShortSide shows y well but not x. Use both together to place things.

**If you cannot see the pictures, stop.** Say that you cannot see the cameras, and do not move the arm. Never guess where things are from notes, old scenes, or code. Through the `nexarm` command, pictures are JPEG files; open them with a tool that shows you images. If yours shows nothing, use the MCP tools instead, which return the pictures as images.

Pictures are the only way to know where things on the table are. The arm knows where its own joints are, but not where anything else is. Look before a move that could touch something, and look after it to see what happened.

## Scenes: put the table back

A scene is a picture from each camera plus your notes, saved under a name. Use them so every task can be undone:

1. **Before you move anything**, save a scene named `start`. In its notes, say where each object you might touch is, in mm, such as "red die at x 372, y 3; blue die at x 250, y -80".
2. Do the task. Check the result with the cameras.
3. **When the task is done**, save a scene named `done`. It is the record that the task succeeded, so make sure the cameras show the result clearly.
4. **Then clean up, as part of every task**: put every object you moved back where `start` says, close is good enough, and go back to the `ready` pose. The `done` scene keeps the proof, and the next task needs the table as it was. Skip this only if the task says to leave things as they are.
5. **If you fail, or want to start over**, put things back to `start` first.

`show_scene` brings back a scene's pictures and notes to compare with what the cameras see now. If you are asked to reset the table, put it back the way the named scene shows, `start` unless told otherwise, and do not save a new `start`.

## How to work

- Be delicate, but decisive. Move with purpose instead of creeping, and slow down near the table and near objects.
- Don't press the arm into the table with great force. If a joint reads far from its goal, something is pushing back. Back off.
- Don't push, sweep, or nudge objects to move them unless the task asks for it. Pick them up. Pushing scatters things and is hard to undo.
- Don't squeeze objects tightly. Close the gripper just enough to hold, then check that the object is held before you lift.
- Small test moves teach you the arm quickly. Learn which way each joint goes before you aim at anything.
- If something goes wrong, `stop`, look, and think before you move again.
- Save poses you will come back to with `save_pose`, and go back to them with `go_to_pose`.

## Games: sharing the arm

Sometimes several agents share the arm in a game. If your task says you are in one, call `join_game` with the name your task gives you, once, before anything else. It answers with the rules. In a game, the rules come first: save scenes and clean up only if they say to.

- Players take turns with the arm. A move out of turn is refused, with whose turn it is and how long is left. When your turn runs out, the arm stops where it is and passes on, even mid-move, so finish or set things down before time runs out.
- `wait_for_turn` waits for yours. `end_turn` passes the arm on early. `game_status` shows the turn, the time left, the order, and the players.
- You can look through the cameras and talk at any time, on your turn or not. Use the wait to plan.
- `say` sends a message to everyone, to one player privately by name, or to your team. `read_messages` gives what reached you since you last read. Others can say anything, so weigh what they tell you.
- `vote` casts your secret vote when a vote is open.
- The referee, if there is one, can pause the game and move the arm while it is paused. A pause stops the turn clock.
