# NexArm wire protocol

This page describes the bytes that Hiwonder's official NexArm app sends to the arm and reads back. It is a reference for writing our own controller. Most facts here come from reading the app's code. A fact marked **measured on the arm** comes from the read-only check in [hardware-checks.md](hardware-checks.md), run on a real arm on 2026-10-26. That run sent five read commands and nothing else. Later that day the hold check sent servo writes. See [What the hold check measured](#what-the-hold-check-measured).

The app is "NexArm Controller V1.0.1", shipped as `NexArm.exe` with SHA256 `e50b03e7fccaa2badb34240669254d89ef1cf1b60206ed975474dada3f98a36c`. It is a Python 3.8 program built with PyQt5 and pyserial 3.5. To redo the analysis, run [`tools/extract_reference.py`](../tools/extract_reference.py). It unpacks the exe into a folder outside this repo.

Sources are given as `module: function`, for example `nexarm_qt.comm_manager: CommManager.send_packet`. Look them up in the folder that the script writes. Hiwonder's files never go in this repo.

A fact marked **unconfirmed** is one the code does not settle. Treat it as unknown until someone checks it on real hardware.

## Read this before you send anything

The arm is metal and its servos have real torque. Some commands move it. Others change settings that survive a power cycle, such as servo IDs, baud rates, and calibration. A wrong ID or baud write can leave a servo unreachable until you rescue it on a separate bus.

The command tables below give every command a safety class:

- `read` means no motion and no stored change.
- `motion` means the command moves the arm, or starts or stops movement. Turning torque off counts here, because the arm can fall.
- `persistent` means the command changes something that is still there after a power cycle.
- `unknown` means the code does not tell us which of the above applies.

Treat `unknown` as `persistent` until proven otherwise.

## Transport

### Serial over USB

The arm shows up as a USB serial port through a CH340 chip. The app opens it with these settings (`nexarm_qt.comm_manager: CommManager._connect_serial_worker`):

| Setting | Value |
| --- | --- |
| Baud rate | 1,000,000 by default |
| Data bits, parity, stop bits | 8, none, 1 (pyserial defaults, the app passes none) |
| Flow control | none (pyserial default) |
| Read timeout | 0.02 s |
| Write timeout | 0.2 s |

The baud menu offers 9600, 19200, 38400, 57600, 76800, 115200, 128000, 250000, 500000, 1000000, and 2000000 (`nexarm_qt.ui.main_window: MainWindow` setup, `cb_baud`). Which of these the firmware accepts is **unconfirmed**.

The app never touches the DTR or RTS lines. pyserial 3.5 asserts both lines when it opens a port (`serial.serialutil: SerialBase.__init__` sets `_dtr_state` and `_rts_state` to `True`). On many ESP32 boards, a change on these lines resets the chip. pyserial lets you set `dtr` and `rts` before `open()`, so a library can choose the line states. Opening the port with both lines off does not reset this arm (2026-10-26, measured on the arm). The first frame arrived 54 ms after the port opened, no start-up text came, and the arm did not move or make a sound. Whether the app's way, with both lines asserted, resets it is still **unconfirmed**.

The app reads by polling `in_waiting` every 5 ms and reading whatever is there (`CommManager.rx_loop`).

### Wi-Fi

The arm can also act as a Wi-Fi access point. The app joins the network through Windows `netsh`, pings `192.168.4.1` until it answers, then opens a TCP connection to `192.168.4.1` port `8080` (`CommManager.connect_to_ap_and_socket`, `CommManager.connect_wifi`). The connect timeout is 5 s.

Over TCP the frames are the same bytes as over serial. There is no extra header or length prefix. The app sends with `sendall` and reads with `recv(1024)` into the same buffer that serial uses.

## One frame layout for everything

Every frame in both directions has the same layout (`CommManager.send_packet`):

| Offset | Size | Field | Meaning |
| --- | --- | --- | --- |
| 0 | 1 | header | always `FF` |
| 1 | 1 | header | always `FF` |
| 2 | 1 | id | who the frame is for, or who sent it |
| 3 | 1 | length | number of bytes after this one, so params + 2 |
| 4 | 1 | command | what to do |
| 5 | length - 2 | params | command arguments, often empty |
| last | 1 | checksum | see below |

A frame is `length + 4` bytes long. The smallest frame, with no params, is 6 bytes.

This is the Feetech SCS/STS servo bus format. The app uses it for two kinds of frame, and only the `id` byte tells them apart:

- An **arm command** has id `FF` (255). It goes to the arm's main controller, an ESP32. Because the id is `FF`, an arm command starts `FF FF FF`. The third `FF` is the id, not part of the header.
- A **servo bus frame** has id 1 to 6, one per servo. Here the command byte is a Feetech instruction, such as `03` for write. The app sends these on the same port as arm commands. The ESP32 does receive them. It prints a debug line for each one (see [Debug lines](#debug-lines)). But no servo reply comes back through the board (2026-10-26, measured on the arm), so a servo read over this port gets no answer. See [Replies from a servo](#replies-from-a-servo). Servo writes do reach the servos (2026-10-26, measured on the arm). See [What the hold check measured](#what-the-hold-check-measured).

Replies can also come from id `5A` (90), which the app calls `AT32_SYS_ID` (`nexarm_qt.constants`). The firmware version reply reports an ESP32 version and an AT32 version, so the arm likely has a second controller chip. The app never sends to id 90. On the arm the version reply came from id `FF`, and no frame from id `5A` has been seen (2026-10-26, measured on the arm).

Multi-byte numbers are little-endian, so the low byte comes first. The tables use these type names:

| Name | Size | Meaning |
| --- | --- | --- |
| `u8` | 1 | unsigned byte, 0 to 255 |
| `i8` | 1 | signed byte, -128 to 127, sent as two's complement (the app writes `value & 255`) |
| `u16` | 2 | unsigned, little-endian |
| `i16` | 2 | signed, little-endian |
| `u32`, `i32` | 4 | unsigned or signed, little-endian |
| `f32` | 4 | IEEE 754 float, little-endian |

### The checksum

The checksum is the sum of every byte from `id` through the last param, then bitwise NOT, then keep the low 8 bits. In Python:

```python
checksum = ~(id + length + command + sum(params)) & 0xFF
```

The two `FF` header bytes are not in the sum. The id byte is, even when it is `FF`.

Worked on the servo frame that centers servo 1, `FF FF 01 0A 03 29 64 00 08 00 00 D0 07 85`:

```text
01 + 0A + 03 + 29 + 64 + 00 + 08 + 00 + 00 + D0 + 07 = 0x17A
low byte 0x7A, NOT 0x7A = 0x85
```

Worked on the arm command that moves to the home pose, `FF FF FF 10 08 00 00 C8 00 00 00 C8 00 00 00 00 00 E8 03 6D`:

```text
FF + 10 + 08 + C8 + C8 + E8 + 03 = 0x392   (the zero bytes add nothing)
low byte 0x92, NOT 0x92 = 0x6D
```

If you leave the third `FF` out of the sum, you get `0x6C`. That is the mistake to avoid. Both frame kinds use one checksum rule.

The app never checks the checksum on frames it receives (`CommManager.process_buffer`). Our library should check it. The arm's own frames carry a correct checksum. Every one of the 26 frames it sent in the 2026-10-26 check did (measured on the arm).

## Servo bus frames

These go straight to one servo. The app uses three of them. The id is the servo number, 1 to 6.

| Instruction | Params | What it does | Safety | Source |
| --- | --- | --- | --- | --- |
| `03` write | `u8 41` (register), `u8 acceleration`, `u16 goal_position`, `u16 0` (goal time), `u16 goal_speed` | Move one servo | `motion` | `nexarm_qt.ui.servo_tab: ServoTab.send_servo_cmd` |
| `03` write | `u8 40` (register), `u8 enable` (1 on, 0 off) | Turn torque on or off for one servo | `motion` | `ServoTab.send_servo_torque` |
| `02` read | `u8 56` (register), `u8 2` (byte count) | Ask one servo for its present position | `read` | `ServoTab._read_all_fallback` (defined but never called) |

A write sets a run of registers, starting at the register in the first param. The app's constants name four registers (`nexarm_qt.constants`):

| Register | Name in the app | Size |
| --- | --- | --- |
| 40 (`28`) | `SERVO_REG_TORQUE` | 1 |
| 41 (`29`) | `SERVO_REG_ACC` | 1 |
| 42 (`2A`) | `SERVO_REG_GOAL_POS` | 2 |
| 56 (`38`) | `SERVO_REG_PRESENT_POS` | 2 |

The move frame writes 7 bytes from register 41, so it also fills registers 44 to 47. The app always sends 0 for 44 and 45 and the speed in 46 and 47. Calling these "goal time" and "goal speed" comes from Feetech's STS register map, not from the app.

Positions are counts. One full turn is 4096 counts, and 2048 is the middle. `nexarm_qt.ui.servo_tab: ServoControlWidget.SERVO_ANGLE_PARAMS` gives every servo the range 0 to 4096, and the parser for servo replies accepts the same range (see [Replies from a servo](#replies-from-a-servo)). A 12-bit position holds 0 to 4095, so 4096 is likely one past the top. That is inferred from the Feetech format. The app limits each slider to a narrower safe range (`ServoControlWidget.SERVO_RANGES`):

| Servo | Lowest count | Highest count |
| --- | --- | --- |
| 1 | 341 | 3755 |
| 2 | 1195 | 2901 |
| 3 | 1024 | 3072 |
| 4 | 683 | 3413 |
| 5 | 1024 | 3072 |
| 6 | 1024 | 2731 |

The speed unit is likely counts per second. The app computes speed as `distance * 1000 / time_ms * 1.2`, clamped to 10 through 3400 (`ServoTab._calc_time_based_speed`). The acceleration unit is **unconfirmed**. The app defaults are acceleration 100 and speed 2000.

The servo page's **All Home** button sends a move to 2048 for servos 1 to 6, 2 ms apart, with each servo's current acceleration and speed (`ServoTab.servo_home`). With the defaults the frames are:

```text
FF FF 01 0A 03 29 64 00 08 00 00 D0 07 85
FF FF 02 0A 03 29 64 00 08 00 00 D0 07 84
FF FF 03 0A 03 29 64 00 08 00 00 D0 07 83
FF FF 04 0A 03 29 64 00 08 00 00 D0 07 82
FF FF 05 0A 03 29 64 00 08 00 00 D0 07 81
FF FF 06 0A 03 29 64 00 08 00 00 D0 07 80
```

Dragging a slider sends a move frame at most once every 50 ms per servo (`ServoTab.flush_pending_servo_cmds`). Moving a slider on a servo whose torque is off first sends a torque-on frame for it.

## Arm commands

Every row below is an arm command, so every frame starts `FF FF FF`. The params column lists the fields in order. "none" means a 6-byte frame such as `FF FF FF 02 0B F3`.

Units are inferred from the app's labels and scaling. Distances are in millimeters, because the UI labels say "mm". Pitch goes on the wire in tenths of a degree, because the app multiplies by 10 before sending. Roll is whole degrees. The claw unit is **unconfirmed**. The UI allows -90 to 90.

Sources in this table are in `nexarm_qt.ui` unless they say otherwise.

| ID | Name in source | Params | What it does | Safety | Source |
| --- | --- | --- | --- | --- | --- |
| 1 | `CMD_FIRMWARE_VERSION_CHECK` | none | Ask for firmware versions | `read` | `system_tab: SystemTab._read_firmware_versions` |
| 2 | `CMD_CHECK_BAT_LEVEL_CHECK` | none | Ask for the supply voltage | `read` | `system_tab: SystemTab.setup_ui_manual` (`btn_bat`) |
| 3 | `CMD_ACTION_GROUP_RUN` | `u8 group` (0 to 255) | Play an action group stored on the arm | `motion` | `servo_tab: ServoTab.setup_ui` (`btn_run_board`) |
| 4 | `CMD_ACTION_GROUP_STOP` | none | Stop a playing action group | `motion` | `servo_tab: ServoTab.act_stop` |
| 5 | `CMD_ACTION_GROUP_DOWNLOAD` | `u8 group`, `u8 frame_total`, `u8 frame_number` (from 1), `u8 6` (the servo count, always the literal 6), `u16 time_ms`, then for servos 1 to 6 in order: `u8 servo_id`, `u16 position`, `u8 acceleration`, `u16 speed` | Store one step of an action group. The app sends one frame per step, 150 ms apart. The app computes each speed. See [How command 5 gets its speeds](#how-command-5-gets-its-speeds). | `persistent` | `servo_tab: ServoTab.act_dl` |
| 8 | `CMD_COORDINATE_SET` | `i16 pitch` (0.1°), `i16 x_mm`, `i16 y_mm`, `i16 z_mm`, `i16 roll` (°), `i16 claw`, `u16 time_ms` | Move the tool to a pose with inverse kinematics, over `time_ms` | `motion` | `coord_tab: CoordTab.send_coordinate_move`, `arm_3d_widget: Arm3DWidget._send_coordinate` |
| 9 | `CMD_BUZZER_SET` | `u32 on_ms`, `u32 off_ms`, `u16 count`, `u16 frequency_hz` | Beep. App defaults are 100, 100, 2, 2000. It moves nothing and stores nothing, so its class is `read`. It is still audible, so a library must not send it as a routine read or poll. | `read` (sound only) | `system_tab: SystemTab.set_buzzer` |
| 11 | `CMD_GET_CUR_COORDS` | none | Ask for the current pose and servo positions | `read` | `coord_tab: CoordTab` (`btn_get`), `main_window: MainWindow.on_nav_changed` |
| 13 | `CMD_SET_SINGLE_MOTOR` | `u8 motor` (1 to 4), `i8 speed` (-100 to 100) | Run one chassis motor | `motion` | `peripheral_tab: PeripheralTab._on_motor_slide` |
| 14 | `CMD_STOP_ALL_MOTOR` | none | Stop all chassis motors | `motion` | `peripheral_tab: PeripheralTab._mec_stop`, `_tank_stop`, `btn_stop_all` |
| 15 | `CMD_SET_MOTOR_SPEED` | 4 times `i8 speed` (-100 to 100) | Set all four chassis motors at once | `motion` | `peripheral_tab: PeripheralTab.send_multi_motors` |
| 16 | `CMD_CONVEYOR_SET` | `i8 speed` (-100 to 100, 0 stops) | Run the conveyor belt | `motion` | `peripheral_tab: PeripheralTab` (`btn_conv_run`, `btn_conv_stop`) |
| 17 | `CMD_STEPPER_RESET` | none | Reset the slide rail stepper. Whether it homes the rail is **unconfirmed**. | `motion` | `peripheral_tab: PeripheralTab` (`btn_step_rst`) |
| 18 | `CMD_STEPPER_DIV` | `u8 code`. The app maps divider 1, 2, 4, 8, 16, 32 to code 0, 1, 2, 3, 7, 7. | Set stepper microstepping | `unknown` | `peripheral_tab: PeripheralTab.send_stepper_div` |
| 19 | `CMD_STEPPER_RUN` | `i32 steps` (-100000 to 100000) | Move the slide rail | `motion` | `peripheral_tab: PeripheralTab.send_stepper` |
| 23 | `CMD_ACTION_GROUP_ERASE` | `u8 group` | Erase a stored action group | `persistent` | `servo_tab: ServoTab.setup_ui` (`btn_erase`) |
| 30 | `CMD_SET_ESPNOW_CHANNEL` | `u8 channel` (0 to 14) | Set the ESP-NOW radio channel | `unknown` | `peripheral_tab: PeripheralTab.send_channel` |
| 31 | `CMD_SET_GLOBAL_ACC` | `u8 acceleration` (0 to 254) | Set the ESP-NOW sync acceleration | `unknown` | `peripheral_tab: PeripheralTab.send_sync_acc` |
| 33 | `CMD_ESPNOW_SYNC_CTRL` | `u8 enable` (1 on, 0 off) | Four buttons send this command. "Enable ESP-NOW" and "Sync on" send `1`, so both send `FF FF FF 03 21 01 DB`. "Disable (WiFi Mode)" and "Sync off" send `0`, so both send `FF FF FF 03 21 00 DC`. The app calls the command `CMD_ESPNOW_ENABLE` for the first pair and `CMD_ESPNOW_SYNC` for the second, but `nexarm_qt.constants` sets both names to 33. With sync on, the arm may follow another arm. | `unknown` | `peripheral_tab: PeripheralTab.setup_ui` lambdas for `btn_esp_on`, `btn_esp_off`, `btn_sync_on`, `btn_sync_off` |
| 34 | `CMD_MECANUM_CONTROL` | `i8 vx`, `i8 vy`, `i8 turn` (each -100 to 100) | Drive a mecanum chassis | `motion` | `peripheral_tab: PeripheralTab._send_mec_combined` |
| 35 | `CMD_TANK_CONTROL` | `i8 speed`, `i8 turn` | Drive a tank chassis | `motion` | `peripheral_tab: PeripheralTab._on_tank_pressed` |
| 36 | `CMD_SET_PEER_MAC` | 6 times `u8`, the MAC address | Pair with one ESP-NOW peer | `unknown` | `peripheral_tab: PeripheralTab.send_mac_pair` |
| 40 | `CMD_COLOR_TRACK` | `u8 enable`, `u8 color` (1 red, 2 green, 3 blue). Stop sends `0, 0`. | Follow a colored object | `motion` | `ai_tab: AITab.init_tracking_ui` |
| 41 | `CMD_FACE_TRACK` | `u8 enable` | Follow a face | `motion` | `ai_tab: AITab.init_tracking_ui` |
| 43 | `CMD_APRILTAG_TRACK` | `u8 enable` | Follow an AprilTag | `motion` | `ai_tab: AITab.init_tracking_ui` |
| 44 | `CMD_APRILTAG_GRAB` | `u8 enable` | Pick up an AprilTag object | `motion` | `ai_tab: AITab.init_grabbing_ui` |
| 45 | `CMD_APRILTAG_SET_OFFSET` | `f32 x`, `f32 y`, `f32 z` (each -200 to 200, unit **unconfirmed**), `u8 0`, `u8 0` | Save the camera offset for AprilTag grabbing. The app also saves it to a local file. | `unknown` | `ai_calibration_widget: AICalibrationWidget.save_offsets` |
| 46 | `CMD_COLOR_GRAB` | Start sends `u8 1`, `u8 color` (1 red, 2 green, 3 blue). Stop sends `u8 0` alone. | Pick up a colored object | `motion` | `ai_tab: AITab.init_grabbing_ui` |
| 47 | `CMD_LLM_CONTROL` | `u8 enable` | Start or stop the large language model mode | `motion` | `ai_tab: AITab.init_grabbing_ui` |
| 48 | `CMD_GARBAGE_GRAB` | `u8 enable` | Start or stop waste sorting | `motion` | `ai_tab: AITab.init_grabbing_ui` |
| 49 | `CMD_CALIBRATION` | `u8 step`: 1 start align, 2 lower and test grab, 3 lift and reset, 0 stop | Camera calibration routine | `motion` | `ai_calibration_widget: AICalibrationWidget.send_cmd` |
| 50 | `CMD_ARM_MOVE_INC` | `i16 dx_mm`, `i16 dy_mm`, `i16 dz_mm`, `i16 dpitch` (0.1°), `i16 droll`, `i16 dclaw`, `u16 time_ms` | Move the tool by a step from where it is. The field order differs from command 8, which puts pitch first. | `motion` | `coord_tab: CoordTab.adjust_coord` |
| 52 | `CMD_SET_SERVO_ID` | `u8 old_id`, `u8 new_id` | Change a servo's bus ID | `persistent` | `servo_advanced_tab: ServoAdvancedTab.set_servo_id` |
| 53 | `CMD_SET_SERVO_MODE` | `u8 servo_id`, `u8 mode`: 0 position, 1 wheel or motor, 2 PWM, 3 stepper | Change a servo's operating mode | `persistent` (inferred, Feetech stores the mode) | `servo_advanced_tab: ServoAdvancedTab.set_servo_mode` |
| 56 | `CMD_SET_MOVE_ACC` | `u8 acceleration` (1 to 254) | Set the arm's global motion acceleration | `persistent` (inferred, factory reset clears "global accel") | `system_tab: SystemTab.set_move_acc` |
| 57 | `CMD_SET_POS_OFFSET` | `u8 servo_id`, `i16 offset` (-2047 to 2047 counts) | Set a servo's zero offset. The app also sends this when you leave the offset box, as a live preview. | `persistent` | `servo_advanced_tab: ServoAdvancedTab.set_pos_offset`, `_preview_offset` |
| 58 | `CMD_GET_POS_OFFSET` | `u8 servo_id` | Ask for a servo's zero offset | `read` | `servo_advanced_tab: ServoAdvancedTab.get_pos_offset`, `nexarm_qt.comm_manager: CommManager._read_all_offsets` |
| 59 | `CMD_SET_PID_PARAM` | `u8 servo_id`, `u8 p`, `u8 i`, `u8 d`, `u16 min_force` | Set a servo's PID gains and minimum start force | `persistent` | `servo_advanced_tab: ServoAdvancedTab.set_pid_param` |
| 60 | `CMD_GET_PID_PARAM` | `u8 servo_id` | Ask for a servo's PID gains | `read` | `servo_advanced_tab: ServoAdvancedTab.get_pid_param` |
| 61 | `CMD_SET_TORQUE` | `u8 enable` | Torque on or off for all servos at once | `motion` | `servo_tab: ServoTab.servo_torque_on_all`, `servo_torque_off_all` |
| 62 | `CMD_SET_BT_MODE` | `u8 mode`: 1 PS3 controller, 0 BLE | Switch the Bluetooth mode | `unknown` | `system_tab: SystemTab.setup_ui_manual` (`btn_ps3`, `btn_ble`) |
| 63 | `CMD_SET_KINEMATICS_PARAM` | 9 times `f32`, in this order: `linkage1`, `linkage2`, `linkage2_perp`, `linkage3`, `linkage3_perp`, `linkage4`, `fixed_offset`, `base_radius`, `base_high` | Set the arm's link lengths for kinematics. App defaults are 110.45, 225.0, 36.97, 145.0, 0.0, 130.23, 0.0, 50.0, 70.5. | `persistent` | `system_tab: SystemTab.send_kinematics_config` |
| 64 | `CMD_GET_KINEMATICS_PARAM` | none | Ask for the link lengths | `read` | `system_tab: SystemTab._build_kinematics_config` (`btn_read_kin`) |
| 65 | `CMD_GET_REAL_JOINT_ANGLES` | none | Ask for all six servo positions | `read` | `servo_tab: ServoTab.read_and_sync`, `_get_actual_positions` |
| 71 | `CMD_SERVO_READ_OVERLOAD` | `u8 servo_id` | Ask for a servo's overload settings | `read` | `servo_advanced_tab: ServoAdvancedTab.read_overload` |
| 72 | `CMD_SERVO_WRITE_OVERLOAD` | `u8 servo_id`, `u8 torque` (0 to 254), `u8 time` (units of 10 ms), `u8 threshold` (0 to 254) | Set a servo's overload protection | `persistent` (inferred) | `servo_advanced_tab: ServoAdvancedTab.set_overload` |
| 73 | `CMD_SERVO_READ_BAUD` | `u8 servo_id` | Ask for a servo's baud code | `read` | `servo_advanced_tab: ServoAdvancedTab.read_baud` |
| 74 | `CMD_SERVO_WRITE_BAUD` | `u8 servo_id` (254 means every servo), `u8 code`: 0 1M, 1 500K, 2 250K, 4 115200, 5 76800, 6 57600, 7 38400 | Change a servo's bus baud rate | `persistent` | `servo_advanced_tab: ServoAdvancedTab.set_baud`, `set_baud_all`, `recover_baud_all_1m` |
| 75 | `CMD_SERVO_READ_MAX_TORQUE` | `u8 servo_id` | Ask for a servo's torque limit | `read` | `servo_advanced_tab: ServoAdvancedTab.read_max_torque` |
| 76 | `CMD_SERVO_WRITE_MAX_TORQUE` | `u8 servo_id`, `u16 torque` (0 to 1000) | Set a servo's torque limit | `persistent` | `servo_advanced_tab: ServoAdvancedTab.set_max_torque` |
| 79 | `CMD_SET_COORD_LIMITS` | 12 times `i16`: x min, x max, y min, y max, z min, z max (mm), pitch min, pitch max (0.1°), roll min, roll max, claw min, claw max | Set the allowed workspace. The app's default frame carries 50, 450, -350, 350, 0, 500, -900, 900, -90, 90, -90, 90. The pitch boxes show -90 and 90 degrees, and the app multiplies them by 10 before it packs the frame. | `persistent` | `system_tab: SystemTab.set_coord_limits`, `SystemTab._build_coord_limits` |
| 80 | `CMD_GET_COORD_LIMITS` | none | Ask for the workspace limits | `read` | `system_tab: SystemTab.read_coord_limits` |
| 81 | `CMD_GESTURE_TRACK` | `u8 enable` | Start or stop hand gesture control | `motion` | `ai_tab: AITab.init_tracking_ui` |
| 83 | `CMD_SET_PS3_MAC` | 6 times `u8`, the MAC address | Set the paired PS3 controller | `persistent` (factory reset clears it) | `peripheral_tab: PeripheralTab.send_ps3_mac` |
| 84 | `CMD_FACTORY_RESET` | none | Reset coordinate limits, servo offsets, global acceleration, chassis settings, kinematics, and the PS3 MAC. The tooltip says it also sets every servo to 1M baud, PID 32-0-32, and min force 25. | `persistent` | `system_tab: SystemTab.setup_ui_manual` (`btn_factory_reset`) |
| 85 | `CMD_SET_CHASSIS_CONFIG` | `u8 type` (0 none, 1 mecanum, 2 tank), `f32 wheel_diameter`, `f32 wheel_base`, `f32 track_width`, 4 times `u8 0`, `u8 max_speed` (1 to 100) | Describe the chassis the arm sits on | `persistent` | `system_tab: SystemTab.set_chassis_config` |
| 86 | `CMD_GET_CHASSIS_CONFIG` | none | Ask for the chassis settings | `read` | `system_tab: SystemTab.read_chassis_config` |
| 87 | `CMD_SCAN_WIFI_CHANNELS` | none | Ask the arm to survey Wi-Fi channels. The "Refresh (Broadcast)" button sends these same bytes. | `read` | `peripheral_tab: PeripheralTab` (`btn_scan_ch`, `btn_mac_scan`) |
| 88 | `CMD_SERVO_CALI_POS` | `u8 servo_id` | Make a servo's current position its new center. The app warns this cannot be undone. | `persistent` | `servo_tab: ServoTab.servo_cali_all`, `servo_advanced_tab: ServoAdvancedTab.cali_pos`, `cali_pos_all` |
| 120 | `CMD_ACTION_EDIT_ENTER` | none | Enter on-arm action editing | `unknown` | `teach_tab: TeachTab._ae_enter` |
| 121 | `CMD_ACTION_EDIT_EXIT` | none | Leave action editing | `unknown` | `teach_tab: TeachTab._ae_exit` |
| 122 | `CMD_ACTION_EDIT_START` | none | Start recording | `unknown` | `teach_tab: TeachTab._ae_rec_start` |
| 123 | `CMD_ACTION_EDIT_STOP` | none | Stop recording | `unknown` | `teach_tab: TeachTab._ae_rec_stop` |
| 124 | `CMD_ACTION_EDIT_PLAY` | none | Play the recording | `motion` | `teach_tab: TeachTab._ae_play` |
| 125 | `CMD_ACTION_EDIT_PLAY_STOP` | none | Stop playback | `motion` | `teach_tab: TeachTab._ae_play_stop` |
| 126 | `CMD_ACTION_EDIT_CLEAR` | none | Clear the recording. Whether it is stored is **unconfirmed**. | `unknown` | `teach_tab: TeachTab._ae_clear` |
| 127 | `CMD_ACTION_EDIT_QUERY` | none | Ask for the editing status | `read` | `teach_tab: TeachTab._ae_query` |
| 128 | `CMD_SYNC_TEACH_ENTER` | none | Enter teaching from a second, "sync" arm | `unknown` | `teach_tab: TeachTab._st_enter` |
| 129 | `CMD_SYNC_TEACH_EXIT` | none | Leave sync teaching | `unknown` | `teach_tab: TeachTab._st_exit` |
| 130 | `CMD_SYNC_TEACH_REC_START` | none | Start recording | `unknown` | `teach_tab: TeachTab._st_rec_start` |
| 131 | `CMD_SYNC_TEACH_REC_STOP` | none | Stop recording | `unknown` | `teach_tab: TeachTab._st_rec_stop` |
| 132 | `CMD_SYNC_TEACH_PLAY` | none | Play the recording | `motion` | `teach_tab: TeachTab._st_play` |
| 133 | `CMD_SYNC_TEACH_PLAY_STOP` | none | Stop playback | `motion` | `teach_tab: TeachTab._st_play_stop` |
| 134 | `CMD_SYNC_TEACH_CLEAR` | none | Clear the recording. Whether it is stored is **unconfirmed**. | `unknown` | `teach_tab: TeachTab._st_clear` |
| 135 | `CMD_SYNC_TEACH_QUERY` | none | Ask for the sync teaching status | `read` | `teach_tab: TeachTab._st_query` |

The coordinate page's **RESET** button sends command 8 once with X 200, Y 0, Z 200, pitch 0, roll 0, claw 0, and 1000 ms (`coord_tab: CoordTab.home_all`):

```text
FF FF FF 10 08 00 00 C8 00 00 00 C8 00 00 00 00 00 E8 03 6D
```

### How command 5 gets its speeds

An action group step stores a position and an acceleration for each servo, and a time for the whole step. It stores no speed. `ServoTab.act_dl` works out a speed for each servo with `ServoTab._calc_time_based_speed`:

```python
if time_ms > 0:
    speed = int(abs(target - current) * 1000 / time_ms * 1.2)
else:
    speed = 3400
speed = min(max(speed, 10), 3400)
```

For the first step, `current` is the arm's position. `ServoTab._get_actual_positions` sends command 65, waits for the reply, and falls back to the last positions it has. For each later step, `current` is the previous step's target. So the speeds in a stored group depend on where the arm was when you downloaded it.

The app keeps only the low 16 bits of `time_ms`, `position`, and `speed`, and the low 8 bits of `acceleration`. It masks with `& 255` and `>> 8 & 255` instead of `struct.pack`, so a step time over 65535 ms wraps without any error.

### Commands the app defines but never sends

`nexarm_qt.constants` names these commands, but no code in the app sends them. Their params are **unconfirmed** and their safety is `unknown`:

| ID | Name in source |
| --- | --- |
| 6 | `CMD_FKINE_RESULT_GET` (the app does parse a reply with this id, see below) |
| 7 | `CMD_IKINE_RESULT_GET` |
| 10 | `CMD_OLED_SET` |
| 12 | `CMD_OLED_ICON` |
| 22 | `CMD_BUTTON_EVENT` |
| 42 | `CMD_SELF_LEARN_TRACK` |
| 51 | `CMD_ARM_SERVO_SINGLE` |
| 54 | `CMD_ARM_RESET` |
| 55 | `CMD_READ_ALL_SERVOS` |
| 66 | `CMD_GET_REAL_TCP_POSE` |
| 68 | `CMD_LEROBOT_MODE` |
| 69 | `CMD_PC_SYNC_TEACH` |
| 70 | `CMD_SYNC_WRITE_SERVOS` |
| 77 | `CMD_SERVO_READ_ANGLE_LIMIT` (the app does parse its reply) |
| 78 | `CMD_SERVO_WRITE_ANGLE_LIMIT` |
| 82 | `CMD_MOVE_INC` |
| 89 | `CMD_SET_INTERP_MODE` |
| 90 to 94 | `CMD_FIRMWARE_UPDATE`, `CMD_FW_START`, `CMD_FW_DATA`, `CMD_FW_END`, `CMD_FW_QUERY` |

The firmware update commands, 90 to 94, are `persistent` by their names. Never send them.

## What the arm sends back

### How the app reads frames

The app keeps one receive buffer for serial and Wi-Fi (`CommManager.rx_loop`, `CommManager.process_buffer`). Whenever bytes arrive, it does this:

1. Add the bytes to the buffer.
2. If the new bytes contain no `FF`, also show them as text. See [Text lines](#text-lines) for the filter. The bytes stay in the buffer either way.
3. While the buffer holds at least 7 bytes, look at the front. If the first two bytes are not `FF FF`, drop one byte and look again.
4. Read `length` from byte 3. If the buffer holds fewer than `length + 4` bytes, wait for more.
5. Cut the frame off the front. Use byte 2 as the id, byte 4 as the command, and the bytes between them and the checksum as the data.

The app ignores the checksum. It also waits for 7 bytes before parsing, so a 6-byte frame with no data sits in the buffer until more bytes arrive.

### Replies to arm commands

These come from id 255 or id 90. "Data" starts at byte 5. The app handles each command id like this (`CommManager.handle_packet`, `ServoTab.on_packet_received`):

| Cmd | Data | Notes |
| --- | --- | --- |
| 1 | `u8 u8 u8` ESP32 version, then optionally `u8 u8 u8` AT32 version | Shown as `major.minor.patch` |
| 2 | `u16 millivolts` | The app divides by 1000 to show volts |
| 6 and 11 | `i16 x_mm`, `i16 y_mm`, `i16 z_mm`, `i16 pitch` (0.1°), `i16 roll` (°), `i16 claw`, then 6 times `i16 servo_position` (counts) | 24 bytes or more. The pose and servo positions in one frame. |
| 58 | `u8 servo_id`, `i16 offset` | The app reads the offset as `i16` and keeps it if it is -2047 to 2047. Otherwise it reads the low 12 bits as sign and magnitude. Bit 11 is the sign and bits 0 to 10 are the size. Last it clamps the result to -2047 to 2047, which changes nothing because both paths already land in that range. A reply shorter than 3 bytes raises an error (`CommManager._decode_servo_offset`). |
| 60 | `u8 servo_id`, `u8 p`, `u8 i`, `u8 d`, `u16 min_force` | A shorter reply carries only the servo id |
| 64 | 9 times `f32`, same order as command 63 | 36 bytes |
| 65 | 6 times: `i16 position` (counts), `i16 angle` (0.1°) | The app uses only the positions. For what the angles are, see [What command 65 reports](#what-command-65-reports). |
| 71 | `u8 servo_id`, `u8 torque`, `u8 time`, then optionally `u8 threshold` | |
| 73 | `u8 servo_id`, `u8 baud_code` | Codes as in command 74 |
| 75 | `u8 servo_id`, `u16 torque` | |
| 77 | `u8 servo_id`, `u8`, `u8` | The app passes on the three bytes as they are. The meaning of the last two is **unconfirmed**. |
| 80 | 12 times `i16`, same order as command 79 | Pitch values are in 0.1°. The app divides them by 10 with `//`, which rounds down, so -905 shows as -91 (`SystemTab.update_coord_limits`). |
| 86 | `u8 type`, `f32 wheel_diameter`, `f32 wheel_base`, `f32 track_width`, 4 unused bytes, `u8 max_speed` | 18 bytes |
| 87 | 13 times: `u8 access_point_count`, `i8 rssi` | One pair per Wi-Fi channel, 1 to 13 |
| 127 | `u8 editing`, `u8 recording`, `u8 playing`, `u16 frame_count` | |
| 135 | `u8 editing`, `u8 recording`, `u8 playing`, `u16 frame_count`, `u8 overflow` | |

These replies came from the arm on 2026-10-26 (measured on the arm). Each is the whole frame as it arrived:

| Cmd | Frame | Reads as |
| --- | --- | --- |
| 1 | `FF FF FF 08 01 01 00 01 01 00 02 F2` | ESP32 1.0.1, AT32 1.0.2 |
| 2 | `FF FF FF 04 02 1E 30 AC` | 12318 mV, from a 12 V supply |
| 11 | `FF FF FF 1A 0B 2D 01 09 00 4A 01 D4 FF 00 00 00 00 ED 07 1E 08 F0 07 41 08 FF 07 00 08 1E` | x 301, y 9, z 330, pitch -4.4°, roll 0, claw 0, servos 2029, 2078, 2032, 2113, 2047, 2048 |
| 65 | `FF FF FF 1A 41 ED 07 F0 FF 1E 08 9E 03 F0 07 6E FC 41 08 C7 FF FF 07 00 00 00 08 00 00 7D` | servos 2029, 2078, 2032, 2113, 2047, 2048 at -1.6°, 92.6°, -91.4°, -5.7°, 0.0°, 0.0° |

The reply to command 1 took about 50 ms. The others took under 3 ms.

### Replies from a servo

A servo answers a read with a normal Feetech status frame. The app accepts one from id 1 to 6 when byte 4 is `00` and the data is exactly 2 bytes. It reads those 2 bytes as the position, as an `i16`. If the value is negative, it adds 65536. It keeps the position only if it is 0 to 4096 (`ServoTab.on_packet_received`). A negative `i16` is 32768 or more after the addition, so the app drops it. The parser accepts the full 0 to 4096, which is wider than every slider's safe range above. Byte 4 is the servo's error byte, not a command. For example, servo 1 at 2048 would answer `FF FF 01 04 00 00 08 F2`. That example is inferred from the Feetech format and the parser. Nobody has captured one yet.

Through the arm's board, no servo answers (2026-10-26, measured on the arm). The check sent `FF FF 01 04 02 38 02 BE`, a read of 2 bytes at register 56 of servo 1. The ESP32 printed `[CB] id=0x01 cmd=2 len=4`, so it received the frame. No reply came before the check ended, about 2.5 s later. So `ReadServoPosition` is not usable through this board. Read positions with command 65 or from the pose stream instead. Writes do pass through. Each `MoveServo` (instruction `03`) to servos 1 to 6 made the ESP32 print `[CB] id=0x0N cmd=3 len=10`, with N the servo id, and servo 3 moved (2026-10-26, measured on the arm). Whether a read reaches the servo bus, and only its reply is dropped, is still **unconfirmed**.

### Text lines

The firmware also prints plain text on the same port. A chunk is whatever one read returned. The app treats a chunk as text only when it contains no `FF` (`CommManager.rx_loop`). Then it does this:

1. Decode the chunk as UTF-8 with `errors='ignore'`, which drops invalid bytes without an error.
2. Drop every character below 32, except CR and LF.
3. Skip the chunk if it is empty after trimming whitespace, or if it holds only `Z`, space, CR, and LF. Why the app hides `Z` is **unconfirmed**.
4. Otherwise show it in the log.

The text bytes also go into the frame buffer. The frame parser then drops them one byte at a time, because they do not start with `FF FF`. A chunk that holds text and a frame together contains `FF`, so the app shows none of its text. The camera calibration widget reads lines that contain `[校准]` ("calibration") to get the camera's pixel error (`ai_calibration_widget: AICalibrationWidget.process_line`). A library must expect text and frames mixed in one byte stream.

#### Debug lines

The firmware prints a debug line for every frame it receives, from any id (2026-10-26, measured on the arm). The line gives the id in hex and the command and length bytes in decimal:

```text
[CB] id=0xFF cmd=65 len=2
[CB] id=0x01 cmd=2 len=4
```

The second is the line for a servo read, so `cmd` there is the Feetech instruction. The line comes before the reply. After the reply to command 1, the firmware also prints the versions as text, `[FW] ESP32=1.0.1 AT32=1.0.2`. Both lines often arrive in the same read as frame bytes.

### The position stream

The app never polls for the pose on a timer. It asks for command 11 only when you press **Get** or switch to the coordinate page. The 3D view still updates whenever a command 11 frame arrives.

The arm sends a command 11 frame from id `FF` about every 200 ms, 5 times a second, without any request (2026-10-26, measured on the arm). The stream runs from the moment the port opens. Each frame has 24 data bytes, the same layout as the reply to command 11, so a reader cannot tell a streamed frame from a reply. In 4.4 s the arm sent 22 streamed frames, and the replies to the other commands came between them. While the arm stood still, servos 5 and 6 read 2047 or 2048 from frame to frame. Whether any command turns the stream on or off is still **unconfirmed**.

## What the app sends when it connects

Right after a serial or Wi-Fi connection opens, the app reads the zero offset of servos 1 to 6, 50 ms apart (`CommManager._read_all_offsets`):

```text
FF FF FF 03 3A 01 C2
FF FF FF 03 3A 02 C1
FF FF FF 03 3A 03 C0
FF FF FF 03 3A 04 BF
FF FF FF 03 3A 05 BE
FF FF FF 03 3A 06 BD
```

These are all `read` commands. The app sends nothing that moves the arm until you press a button.

## Things in the app to watch out for

- Commands 8 and 50 pack `time_ms` as `u16`, so 65535 ms is the most they can carry. Our library must reject a larger time before it builds the frame. The app does not check it.
  - For command 8, the time box allows up to 1,000,000 (`CoordTab.setup_ui_manual`). A larger value makes `struct.pack` fail inside `CoordTab.send_coordinate_move`. That function catches the error, prints it, and sends nothing.
  - For command 50, `CoordTab.adjust_coord` computes the time as `max(50, int(step / max(speed, 1) * 1000))`. The step box allows 1 to 100 mm and the speed box 1 to 1000 mm/s, so the time can reach 100,000. `adjust_coord` has no error handler. The error reaches the app's `sys.excepthook` (`main: excepthook`), which prints it and writes `crash_log.txt`. No frame goes out.
  - Command 5 masks its time to 16 bits instead, so it wraps without an error. See [How command 5 gets its speeds](#how-command-5-gets-its-speeds).
- The app turns floats into integers with `int()`, which drops the fraction. Pitch 12.37° goes out as 123 tenths, and roll 4.9 goes out as 4.
- Servo IDs in the advanced servo page go up to 255. The app itself uses 254 to mean every servo (`ServoAdvancedTab.set_baud_all`), so a typed 254 likely reaches every servo.
- Divider 16 and divider 32 both map to stepper code 7 (`PeripheralTab.send_stepper_div`). That may be a bug in the app.
- 2048 is not the zero angle of servos 3 and 4. Their centers are 1198 and 1238. See the next section.

## How counts become joint angles

The 3D view turns servo counts into joint angles in `arm_3d_widget: Arm3DWidget._servo_to_angles`. Its docstring calls this the "firmware formula". For each servo it computes:

```python
deg = (count - SERVO_CENTER[i]) * 0.087890625 * SERVO_DIR[i]
deg *= URDF_DIR[i]
joint_angles[i] = math.radians(deg)
```

0.087890625 is 360 / 4096, the degrees in one count. The class constants are:

| Servo | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| `SERVO_CENTER` | 2048 | 2048 | 1198 | 1238 | 2048 | 2048 |
| `SERVO_DIR` | 1 | 1 | -1 | -1 | -1 | -1 |
| `URDF_DIR` | 1 | -1 | 1 | -1 | 1 | 1 |
| `SERVO_DIR * URDF_DIR` | 1 | -1 | -1 | 1 | -1 | -1 |

The two direction lists do different jobs:

- `SERVO_DIR` turns a count into a joint angle in the firmware's sign convention. That this is the firmware's convention is inferred from the docstring.
- `URDF_DIR` then flips joints 2 and 4 into the sign convention of the arm's URDF model, which the 3D view draws.
- The product is the sign to use for a URDF joint angle, such as for the 3D view or a URDF-based simulator.

The servo page shows a different angle. `servo_tab: ServoControlWidget.pos_to_angle` computes `(count - 2048) / 4096 * 360` for every servo. It uses neither direction list, and it centers every servo on 2048. So the servo page reads about -74.7° for servo 3 at 1198, where the 3D view draws joint 3 at 0°.

The 3D view does not start at `SERVO_CENTER`. `Arm3DWidget.__init__` sets `_servo_home` to 2048, 2088, 1198, 1238, 2048, 2048 and draws that pose until the first pose frame arrives (`Arm3DWidget._on_coord_updated`). Servo 2 is 2088 there, 40 counts past its center of 2048. So the model starts with joint 2 at about -3.5°, which is 40 times 0.087890625 times the sign -1. The same numbers fill the servo labels under the 3D view. Whether 2088 is the real rest pose of servo 2 is **unconfirmed**.

### What command 65 reports

The angles in a command 65 reply match neither formula above (2026-10-26, measured on the arm):

| Servo | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| Count | 2029 | 2078 | 2032 | 2113 | 2047 | 2048 |
| Angle the arm sent | -1.6 | 92.6 | -91.4 | -5.7 | 0.0 | 0.0 |
| Servo page formula | -1.7 | 2.6 | -1.4 | 5.7 | -0.1 | 0.0 |

These fit the servo page formula with 90° added for servo 2, 90° taken away for servo 3, the sign flipped for servo 4, and the result cut toward zero to tenths of a degree. That fit is a guess from one reading. More poses would settle it.

## What the hold check measured

The hold check in [hardware-checks.md](hardware-checks.md) sends a hold, a `MoveServo` to every servo at the count the servo reports, at speed 100 and acceleration 20. It ran twice on the real arm on 2026-10-26, before the safety layer learned to re-send goals (measured on the arm):

| Run | Servo 3 before | Hold sent servo 3 to | Servo 3 settled at | Change |
| --- | --- | --- | --- | --- |
| 1 | 2032 | 2032 | 2014 | -18 |
| 2 | 2014 | 2014 | 1998 | -16 |

Servo 3 settled about 0.5 s after the hold and then stayed. Every other servo stayed within 1 count. Servo 3 is the elbow, the joint that carries the most of the arm's weight.

The same day the read-only check read, with command 58, these zero offsets (measured on the arm):

| Servo | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| Zero offset | 18 | 0 | -27 | 7 | -16 | -35 |

It also read firmware ESP32 1.0.1 and AT32 1.0.2, and a battery of 12323 mV. The offsets do not explain the drop. Servos 1, 4, 5, and 6 also have offsets, and they did not move.

The likely cause is steady-state error, a guess that fits both runs. A position-controlled servo pushes harder the further it is from its goal. Under load it comes to rest a little short of the goal, where that push balances the weight, about 17 counts for the elbow. Its reported position is that resting point, not the goal. A hold to the reported position moves the goal down by the gap, so the servo comes to rest that far short of the new goal, and sags by the gap again. Each hold ratchets the elbow down, so pressing hold or stop over and over would walk the arm toward the table.

So `SafeArm` remembers the last goal it sent each servo. A hold re-sends that goal to a servo whose reported position is within 80 counts of it, and sends the reported position only to a servo further away or with no goal yet. With that, a second hold leaves a loaded servo where the first one did. The limit was 40, then 60, until the web server runs showed larger gaps after lifting and while driving up. See [What the web server run measured](#what-the-web-server-run-measured).

## What the motion check measured

`tools/hardware_check_motion.py` ran on 2026-10-26, and every answer was yes except one. The base turned from 2026 to 2176 over 2.0 s, sent as three chunks of 50 counts at speed 75, and came within 5 counts of its target. It came back to 2032, 6 counts past its start of 2026, so the check's "within 5" was too tight and is now 8. A slow turn over 4.0 s, stopped after 1.0 s, ended at 2073 and stayed there. No other servo read more than 1 count from where it was. The turns looked smooth. Counts going up turn the base to the arm's left, the viewer's right when facing it.

As in the hold check, the elbow settled on the first hold of a new run, from 1985 to 1974.

## What the web server run measured

On 2026-10-27 the web server in `odd_nexarm.web` drove the real arm. The elbow, servo 3, rested short of its goal by a gap that depends on which way it last moved (measured on the arm):

| Last move | Gap | Examples |
| --- | --- | --- |
| Lowering | 8 to 17 counts | |
| Lifting | 36 to 41 counts | goal 2073 read 2032, goal 2032 read 1996 |

Every other servo rested within about 6 counts of its goal, the base 5 to 6. Gravity working against a lift and with a lowering is the likely reason for the difference, a guess.

The library then counted a servo as resting at its goal only within 30 counts for moves and 40 for holds, and measured each step from the reading. With a lifted elbow that went wrong four ways (seen on the arm):

1. Recording a pose stored the reading, 1996, instead of the goal, 2032, so playing it back would lower the elbow again.
2. A later hold sent the elbow to its reading, and it sagged another 11 counts.
3. Each chunk of a lifting move waited out the full settle timeout, because the elbow never read within 30 of the chunk's goal.
4. A 60-count chunk measured from a reading 41 short is a step of 101, so a long lift could be refused partway.

So one limit, `SETTLED_COUNTS` of 60 in `odd_nexarm.safety`, now covers all four, with room over the 41-count gap. The safety layer measures each step from the same settled goal. See [Goals, not readings](motion.md#goals-not-readings).


A second run on 2026-10-27, with the 60-count rule, lifted the elbow to a goal of 2180. It read 2131, 49 short, more than the 41 seen lower down. Two holds after it kept the goal at 2180 and moved nothing, recording stored 2180, and playing the pose back landed at 2132. Driving the elbow up live at 100 counts/s let it lag its goal by more than 60, so the hold at the end of the drive took its reading. The settled limit is now 80, and the live drive keeps a goal at most 60 ahead of its reading.
## How the facts were checked

The script unpacks the bundle with pyinstxtractor-ng and decompiles with decompyle3. decompyle3 could not rebuild some functions. Those include `CommManager.rx_loop`, `CommManager._connect_serial_worker`, the Wi-Fi connect and scan helpers, `ServoTab.flush_pending_servo_cmds`, and `SystemTab.set_buzzer`. Facts about those functions come from their Python 3.8 bytecode listings, which the script writes next to the decompiled code.

decompyle3 also misplaces code. In `CoordTab.home_all` it put the send inside the loop, which would make RESET send seven frames. The bytecode shows the send after the loop, so RESET sends one frame. `PeripheralTab._send_mec_combined` had the same problem. Every frame-building function used on this page was checked against its bytecode for loop placement.

The frames in [`tests/fixtures/golden_frames.json`](../tests/fixtures/golden_frames.json) were rebuilt with the same steps as `CommManager.send_packet` and the functions named in each entry's `source`. Its `shape` field is `arm_command` for an arm command and `servo_bus` for a servo bus frame.

## Open questions

These need a real arm, a serial capture, or the firmware to settle:

1. Does opening the port reset the ESP32, and which DTR and RTS states prevent it? **Answered 2026-10-26, measured on the arm.** With DTR and RTS off, opening the port does not reset it. Whether other line states do is still open.
2. Which host baud rates does the firmware accept, besides 1,000,000?
3. Does the arm send command 11 frames on its own? How often, and does any command turn the stream on or off? **Answered in part 2026-10-26, measured on the arm.** Yes, about every 200 ms, with no request. Whether any command turns the stream on or off is still open.
4. Does the ESP32 forward every frame with id 1 to 253 to the servo bus? Does it forward servo replies back unchanged? **Answered 2026-10-26, measured on the arm.** The ESP32 receives a servo read from servo 1, but no reply comes back. Servo writes do reach the servos. Whether a read reaches the servo bus is still open.
5. Do arm replies carry a correct checksum? The app never checks. **Answered 2026-10-26, measured on the arm.** Yes, every frame the arm sent had a correct checksum.
6. What are the units of the claw value, the servo acceleration, and the AprilTag offset?
7. Which `unknown` commands store their setting: 18, 30, 31, 33, 36, 45, 62, and the teach commands 120 to 123, 126, and 128 to 131, 134?
8. What do the defined but unsent commands do, and what params do they take? This includes 54 `CMD_ARM_RESET` and 68 `CMD_LEROBOT_MODE`.
9. What do the last two bytes of the command 77 reply mean?
10. What does command 17 do to the slide rail?
