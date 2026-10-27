# Hardware checks

These scripts are the only code that talks to the real arm. Each one sends a fixed list of commands, waits for you to type `yes` before it opens the port, and saves every byte it sends and receives under `logs/`. Run them yourself, at the arm.

## The read-only check

This check answers four of the open questions in [protocol.md](protocol.md). It does four things in order:

1. It opens the port and listens for 2 seconds without sending anything.
2. It sends five read commands, one at a time. They ask for the firmware version, the battery voltage, the six joint positions, the pose, and the position of servo 1.
3. It listens for 2 more seconds without sending anything.
4. It prints a summary and saves the log.

It sends nothing that moves the arm or changes a setting. The script checks every frame before it goes out and refuses anything that is not one of those five commands.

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

**The five asks.** Each line shows the command and then the reply, or `no reply within 0.5 s`.

- `ReadFirmwareVersion()` gives two version numbers, one for each of the arm's two controller chips.
- `ReadBattery()` gives the supply voltage in millivolts. It should be close to your supply, about 12000 for 12 V.
- `ReadJointPositions()` gives six counts and six angles in degrees. 2048 is the middle of a servo's turn.
- `ReadPose()` gives the tool's position in millimeters, its angles, and the six counts again.
- `ReadServoPosition(servo=1)` asks servo 1 directly instead of asking the board. If this one gets no reply while the others do, the board does not pass messages through to the servos. On the 2026-10-26 run it got no reply.

If all five get no reply, check the port name, the cable, and that the official app is closed.

**Unmatched while asking.** This counts everything that arrived during the asks but answered none of them. A `ChecksumMismatch` is a message whose checksum was wrong. A `MalformedReply` had a good checksum but a layout the library did not expect. A `Frame` is a good message the library has no name for yet. A `TextLine` is text.

**Listening after.** Anything that arrives here came after the last ask. It is either something the arm sent on its own or a reply that came too late.

**Joint counts.** Compare these six numbers with the six you wrote down from the official app's HEX pane. If the arm has not moved, they should match or differ by only a few counts.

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
