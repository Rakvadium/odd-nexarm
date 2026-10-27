# Hardware checks

These scripts are the only code that talks to the real arm. Each one sends only the commands this page lists, waits for you to type `yes` before it opens the port, and saves every byte it sends and receives under `logs/`. Run them yourself, at the arm.

## The read-only check

This check answers four of the open questions in [protocol.md](protocol.md). It does four things in order:

1. It opens the port and listens for 2 seconds without sending anything.
2. It sends eleven read commands, one at a time. They ask for the firmware version, the battery voltage, the six joint positions, the pose, the position of servo 1, and the zero offset of each of servos 1 to 6.
3. It listens for 2 more seconds without sending anything.
4. It prints a summary and saves the log.

It sends nothing that moves the arm or changes a setting. The script checks every frame before it goes out and refuses anything that is not one of those read commands.

### Before you start

- Clear the space around the arm. Nothing should be within its reach.
- Plug in the 12 V power and the USB cable.
- Keep one hand near the power plug for the whole run. If the arm moves, pull the plug.
- Open the official NexArm app and write down the six servo counts from its HEX pane. Then close the app. Only one program can hold the port at a time.
  - The HEX pane shows the arm's pose stream, frames that start `FF FF FF 1A 0B`. The 12 bytes before the last one are the six counts, two bytes each, low byte first. `ED 07` is 0x07ED, which is 2029.
  - Do not use the app's servo page. Its numbers are the sliders' setpoints, not where the servos are. On 2026-10-26 it showed 2048 for servos 1 to 5 and 1877 for servo 6 while the servos were at 2029, 2078, 2032, 2113, 2047, and 2048.
- Check the port name. In Device Manager, under "Ports (COM & LPT)", the arm shows up as a CH340 serial port. The commands below assume `COM3`.

### Run it

```sh
uv run python tools/hardware_check_read.py --port COM3
```

The script prints what it will do. Type `yes` and press Enter to go on. Any other answer stops it before it opens the port.

### Watch the first two seconds

The port opens right after you type `yes`. Watch and listen to the arm for the next two seconds. Opening the port may restart the arm's controller board. If it does, the board starts up as it does after power on, and it may move the arm to its start pose. That it might move is a guess. On the 2026-10-26 run the arm did not move or make a sound. Pull the plug if anything moves in a way you did not expect, and write down what you saw and heard.

### What each result means

**Listening before sending.** Any text here is the board's start-up messages, so opening the port restarted it. Garbled text counts too, because the board may print its first messages at a different speed than the script reads. Pose lines alone, or no items at all, mean it did not restart. The arm sends a pose about every 200 ms on its own, so poses here show the board was already running.

**The asks.** Each line shows the command and then the reply, or `no reply within 0.5 s`.

- `ReadFirmwareVersion()` gives two version numbers, one for each of the arm's two controller chips.
- `ReadBattery()` gives the supply voltage in millivolts. It should be close to your supply, about 12000 for 12 V.
- `ReadJointPositions()` gives six counts and six angles in degrees. 2048 is the middle of a servo's turn.
- `ReadPose()` gives the tool's position in millimeters, its angles, and the six counts again.
- `ReadServoPosition(servo=1)` asks servo 1 directly instead of asking the board. If this one gets no reply while the others do, the board does not pass messages through to the servos. On the 2026-10-26 run it got no reply.
- `ReadServoOffset(servo=1)` to `(servo=6)` give each servo's stored zero offset in counts. The board answers these itself.

If none gets a reply, check the port name, the cable, and that the official app is closed.

**Unmatched while asking.** This counts everything that arrived during the asks but answered none of them. A `ChecksumMismatch` is a message whose checksum was wrong. A `MalformedReply` had a good checksum but a layout the library did not expect. A `Frame` is a good message the library has no name for yet. A `TextLine` is text.

**Listening after.** Anything that arrives here came after the last ask. It is either something the arm sent on its own or a reply that came too late.

**Joint counts.** Compare these six numbers with the six you wrote down from the official app's HEX pane. If the arm has not moved, they should match or differ by only a few counts.

**Zero offsets.** The six stored offsets, servo 1 first, or `?` for a servo that did not answer. On 2026-10-26 they were 18 0 -27 7 -16 -35.

**Summary.** Each line answers one open question from [protocol.md](protocol.md) with `yes`, `no`, or `unclear`. Each answer looks at everything that arrived in all three parts of the check. An `unclear` comes with the reason in brackets.

- Question 1 asks whether opening the port restarts the board. It is `yes` when text arrived before anything was sent, and `no` when nothing or only poses arrived then.
- Question 3 asks whether the arm sends its pose on its own. It is `yes` when a pose arrived that cannot be the reply to `ReadPose()`: a pose that came before the script sent `ReadPose()`, or a second pose after it. It is `unclear` when the only pose came after `ReadPose()` got no reply, since that pose may be its late reply. It is `no` when no pose arrived apart from the reply to `ReadPose()`.
- Question 4 asks whether the board passes messages to the servos and back. It is `yes` when a message from servo 1 arrived at any time, even after its ask gave up. It is `no` when none arrived and the board answered at least one of the other four asks.
- Question 5 asks whether the arm's replies carry correct checksums. It is `yes` when replies arrived and no message at any time had a bad checksum. It is `no` when messages with a bad checksum arrived and the board answered none of the first four asks.

The last line gives the path of the log file. Each line in the log has the time in milliseconds, then `tx` for sent, `rx` for received, or `tx failed` with the error for a send that failed, and then the bytes in hex. The bytes on a `tx failed` line may not have reached the arm.

### What to send back

- The whole printout, copied from the terminal.
- The log file named on the last line.
- The six counts from the official app's HEX pane.
- What you saw and heard in the first two seconds.

### Results

#### 2026-10-26

The log is `logs/hardware-check-read-20261026-194245.txt`. A copy is in [`tests/fixtures/hardware_check_read_2026-10-26.txt`](../tests/fixtures/hardware_check_read_2026-10-26.txt), and a test replays it.

- Question 1. Opening the port with DTR and RTS off did not restart the board. The script printed `unclear`, because ten poses and no text arrived before it sent anything. It now answers `no` in that case. The first pose came 54 ms after the port opened, and the arm did not move or make a sound.
- Question 3. Yes. A pose arrived about every 200 ms with no request, 22 of them in 4.4 s, apart from the reply to `ReadPose()`.
- Question 4. No. The board printed `[CB] id=0x01 cmd=2 len=4`, so it received the servo read, but no reply came within 0.5 s or in the 2 s after.
- Question 5. Yes. Every frame from the arm had a correct checksum.
- The firmware is ESP32 1.0.1 and AT32 1.0.2. An earlier note said ESP32 1.0.2. The arm's own reply is the one to trust.
- The battery read 12318 mV on the 12 V supply.
- The joint counts were 2029, 2078, 2032, 2113, 2047, and 2048. The HEX pane in the official app showed the same counts in its pose stream.
- The board printed a `[CB] id=0x.. cmd=.. len=..` line for every frame it received, and `[FW] ESP32=1.0.1 AT32=1.0.2` after the version reply.

## The hold and first-move check

This is the first check that moves the arm. It answers two questions. Does a hold keep the arm still? Do servo commands sent through the board reach the servos? The read-only check showed that the board receives servo frames. It did not show that they reach a servo.

It runs in two stages, and each one waits for you to type `yes`.

**Stage 1, hold.**

1. It opens the port and listens for 1 second. The arm sends its pose about every 200 ms, so a few poses should arrive. If none does, it stops without sending anything.
2. It prints the six servo counts.
3. It sends a hold. That is one move command per servo, each to the count the servo just reported, at speed 100 and acceleration 20. It replaces any goal a servo had.
4. It listens for 1.5 seconds, then prints the six counts again and how far each one drifted. A loaded joint may settle up to 30 counts here. It rests a little short of its goal, and that gap is what holds its weight. On 2026-10-26 the elbow, servo 3, settled 16 to 18 counts. If any servo settled more than 30, stage 1 stops here without a second hold.
5. It sends the hold again. This time the safety layer re-sends each servo's goal from the first hold, because each servo is within 60 counts of it. So a loaded servo keeps the same gap and should not move.
6. It listens for 1.5 seconds, then prints the six counts again and how far each one drifted since the first hold.
7. It tries three commands that the safety layer must refuse. They are a move of servo 5 by 500 counts, a factory reset, and torque off for every servo. It prints why each was refused, then checks its own byte log to confirm that nothing was sent for them.

Stage 1 passes when every servo settled 30 counts or less on the first hold and drifted 3 counts or less on the second. Before the safety layer re-sent goals, each hold dropped the elbow another 16 to 18 counts. See [What the hold check measured](protocol.md#what-the-hold-check-measured).

**Stage 2, tiny move.** It runs only if stage 1 passed. It prints the counts it will use if nothing moves before it starts, and asks for a second `yes`.

1. It listens for 1.5 seconds and prints the six counts again. If any servo moved more than 3 counts since the second hold, perhaps while you read the prompt, it stops there and sends nothing more.
2. It turns servo 5, the wrist roll, 20 counts from the count it just read, at speed 100 and acceleration 20. 20 counts is about 2 degrees.
3. It listens for 1.5 seconds and prints how close servo 5 came to the target.
4. It turns servo 5 back to its count from stage 1, the same way, and listens for 1.5 seconds more. It prints where servo 5 ended.
5. It prints the furthest each servo read from its count before the move in any pose during those two 1.5-second listens.

Stage 2 passes when servo 5 got within 3 counts of the target in some pose after the first turn, every other servo stayed within 3 counts of its count before the move in every pose after both turns, and servo 5 ended within 3 counts of its start.

Two separate layers check every command before it goes out. The library's safety layer checks each move against the servo's safe range, a step of at most 100 counts from where the servo rests, which is its last goal if it reads within 60 counts of it and its reading otherwise, speed at most 400, and acceleration at most 50. It never sends a factory reset or torque off. The script also has its own guard at the port. That guard lets through only read commands and moves at speed 200 or less and acceleration 50 or less. A move must also end within 25 counts of the stage 1 counts, and within 33 counts of the newest pose the guard has read. 33 is the most a servo may settle on the first hold, 30, plus 3, so the second hold may send a sagged servo back to its goal. The guard reads the poses itself, from the bytes that pass through it. So a bug in the safety layer still cannot send a bigger move, and a servo that moved since stage 1 cannot be sent further than 33 counts.

If anything goes wrong, the script stops sending and closes the port. It does not send a hold on the way out.

### Before you start

- Do everything in "Before you start" for the read-only check. Clear the space, plug in power and USB, keep a hand near the power plug, close the official app, and check the port name.
- Write down the six counts from the official app's HEX pane before you close it, as before.
- Watch the gripper. Stage 2 twists it about 2 degrees one way and then back. Nothing else should move.

### Run it

```sh
uv run python tools/hardware_check_move.py --port COM3
```

The script prints what it will do. Type `yes` and press Enter to start stage 1. Any other answer stops it before it opens the port.

When stage 1 passes, the script prints what stage 2 will do, with the counts it expects to use. Type `yes` again to run stage 2. Any other answer stops it there, and it sends nothing more.

### What to watch and listen for

- Stage 1 should not move anything you can see. The servos may make a short hum or click when the hold arrives, because each one now holds its position actively. A loaded joint, most likely the elbow, may dip a little on the first hold. A joint that jumps, sags more than a little, keeps moving, or moves on the second hold is not expected. Pull the plug and write down which joint and what it did.
- In stage 2, only the gripper's wrist should turn, a little, and then turn back. Each turn should take a moment and look smooth. Pull the plug if it turns more than a few degrees, if it keeps turning, or if any other joint moves.

### What each result means

**Start, After hold 1, and After hold 2.** The six counts before the holds and after each one. Each Drift row is the counts above it minus the counts before that hold. Servos 5 and 6 read 2047 or 2048 from one pose to the next on 2026-10-26, so a drift of 1 is noise.

**Refused.** Three lines, one per command, each with the reason the safety layer gave. Then `Nothing was written for them.` If the script had written bytes for any of them, it would have stopped there with an error.

**Before move.** The six counts just before stage 2 sends anything. If any servo is more than 3 counts from its `After hold 2` count, the script prints which one and how far, and stops. Then each of the last three summary questions says `not run` with that reason.

**Stage 2 counts.** `came closest to its target` gives servo 5's count in the pose after the first turn that was nearest the target. `ended at` gives servo 5's count in the last pose after the return. `Furthest` gives, for each servo, the count furthest from its `Before move` count in any pose after either turn, as that count minus the `Before move` count. Servo 5's should be about 20.

**Summary.** Four questions, each with `yes`, `no` and the reason in brackets, or `not run` and the reason.

- Did the hold keep the arm still? `yes` means every servo settled 30 counts or less on the first hold and drifted 3 counts or less on the second. `no` names the hold and each servo that went further, and stage 2 did not run.
- Did servo writes reach the servo? `yes` means at least one pose after the first turn had servo 5 within 3 counts of its target. So move commands sent through the board do reach the servo. `no` means none did, and gives the closest count. If servo 5 did not move at all, the board most likely receives servo frames but does not pass them on to the servos.
- Did the other servos stay still? `yes` means every other servo stayed within 3 counts of its `Before move` count in every pose after both turns. `no` names each servo that went further, with its `Furthest` count.
- Did servo 5 return to its start? `yes` means the last pose after the return had servo 5 within 3 counts of its start. `no` gives where it ended. `not shown` means no pose after either turn had servo 5 more than 3 counts from its `Before move` count, so there was nothing to come back from.

The last line gives the path of the log file, in the same format as the read-only check's log.

### What to send back

- The whole printout, copied from the terminal.
- The log file named on the last line.
- The six counts from the official app's HEX pane.
- What you saw and heard in stage 1 and in stage 2, especially any sound when the hold arrived.

## The motion check

This check runs the motion layer on the real arm for the first time. It answers three questions. Does a long move go out in small chunks that the safety layer allows, and does the arm follow them? Does the arm stop when another thread calls stop? Does every other joint stay still while the base turns?

It asks for `yes` once, before it opens the port. Then it runs to the end on its own, in about 20 seconds.

**Hold.**

1. It opens the port and listens for 1 second, then prints the six servo counts.
2. It sends a hold, listens for 1.5 seconds, and prints the counts again. If any servo settled more than 30 counts, it stops here and turns nothing.

**Part 1, turn and back.**

1. It turns the base, servo 1, 150 counts over 2 seconds. That is about 13 degrees. The safety layer refuses any step over 100 counts, so the motion layer sends the turn as three chunks of 50 counts, at speed 75. It prints each move it sent.
2. It waits 1 second and prints the closest the base came to its target.
3. It turns the base back to its start the same way, waits 1 second, and prints where the base ended.

**Part 2, a stop partway.**

1. It starts a slow turn of the base, the same 150 counts over 4 seconds.
2. After 1 second, a second thread calls stop. The move sends a hold and ends. A servo within 60 counts of its chunk's goal keeps that goal, so the base may finish the chunk it was in. Expect it to stop about 50 counts, roughly 4 degrees, from its start.
3. It listens for 1.5 seconds and prints where the base stopped. Then it listens for 1.5 seconds more and prints the furthest the base read from that count.
4. It turns the base back to its start over 2 seconds.

Then it prints, for each servo, the furthest it read from its count after the hold in any pose during both parts.

Two separate layers check every command before it goes out. The safety layer checks each move against the servo's safe range, a step of at most 100 counts from where the servo rests, which is its last goal if it reads within 60 counts of it and its reading otherwise, speed at most 400, and acceleration at most 50. The script also has its own guard at the port. That guard lets through only read commands and moves at speed 200 or less and acceleration 50 or less. A move must also end within 160 counts of the base's start count, or within 33 counts for any other servo, and within 125 counts of the newest pose the guard has read itself. A chunk moves a servo's goal 60 counts, and the servo may read up to 60 short of the goal it starts from, so a chunk may land 120 counts from a reading. The guard allows that plus 5. A servo more than 60 counts behind its goal is measured from its reading, so the safety layer refuses a chunk that would land over 100 from it.

If anything goes wrong, the script stops sending and closes the port. It does not send a hold on the way out.

### Before you start

- Do everything in "Before you start" for the read-only check.
- Make sure the base has room to turn about 15 degrees either way. Counts going up turn the base to the arm's left, which is your right when you face the arm.

### Run it

```sh
uv run python tools/hardware_check_motion.py --port COM3
```

The script prints what it will do. Type `yes` and press Enter to start. Any other answer stops it before it opens the port.

### What to watch and listen for

- The hold should not move anything you can see. The elbow may dip a little.
- In part 1 the base turns about 13 degrees, pauses for a second, and turns back. Each chunk should run into the next, so the turn looks like one slow, even sweep. Write down any stutter or pause between chunks. Nothing else should move.
- In part 2 the base starts a slower turn, stops after about a second, and stays there. Then it turns back.
- Pull the plug if the base turns more than about 15 degrees, keeps turning after the stop, or if any other joint moves.

### What each result means

**Sent servo 1 to.** Each move the motion layer sent the base, with its speed. In part 2 the last one is the hold, at speed 100.

**Came closest, ended at, stopped at.** Base counts read from the poses the guard saw. The base turns no weight, so it should get within 8 counts of each goal. On the real arm it stopped 5 or 6 counts off.

**Furthest.** For each servo, the count furthest from its count after the hold, in any pose during both parts. The base's should be about 150.

**Summary.** Seven questions, each with `yes`, `no` and the reason in brackets, or `not run` and the reason.

- Did the hold keep the arm still? `yes` means every servo settled 30 counts or less on the hold.
- Did the turn go out in chunks? `yes` means the first turn went out as more than one move.
- Did the base reach its target? `yes` means some pose had the base within 8 counts of its target.
- Did the base return to its start? `yes` means the last pose after the return had the base within 8 counts of its start.
- Did stop end the slow turn partway? `yes` means the move ended early, and the base stopped more than 8 counts past its start and more than 8 counts short of its target.
- Did the base stay still after the stop? `yes` means every pose in the second 1.5-second listen had the base within 3 counts of where it stopped.
- Did the other servos stay still? `yes` means every other servo stayed within 3 counts of its count after the hold in every pose during both parts.

If the safety layer refuses a command or the guard stops a write, the script prints which one and why, and every question it did not reach says `not run`.

### What to send back

- The whole printout, copied from the terminal.
- The log file named on the last line.
- Whether the turns looked smooth or stepped, and any sound.
