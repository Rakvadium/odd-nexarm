// Live driving. Keys, hold buttons, and a gamepad each push every joint somewhere from -1 to 1. While any push is
// on, the page sends a drive message on /ws every 50 ms with each joint's velocity, and one all-zero message when
// everything is let go. The server holds the arm if the messages stop for 300 ms. Shapes are in docs/web.md.

const MAX_VELOCITY = 1000; // Counts per second at 100%. The server's MAX_VELOCITY, in odd_nexarm/motion/drive.py.
const SEND_MS = 50;
const DEADZONE = 0.15;
const REBOUND_MS = 200;
const STOP_BUTTON = 1; // B on a standard gamepad.
const STILL = [0, 0, 0, 0, 0, 0];

// Each joint, servo 1 first: its − and + keys as KeyboardEvent.code, and how a standard gamepad pushes it.
const JOINTS = [
  { name: "Base", keys: ["KeyA", "KeyQ"], pad: "Left stick across", push: (pad) => stick(pad.axes[0]) },
  { name: "Shoulder", keys: ["KeyS", "KeyW"], pad: "Left stick up and down", push: (pad) => stick(-pad.axes[1]) },
  { name: "Elbow", keys: ["KeyD", "KeyE"], pad: "Right stick up and down", push: (pad) => stick(-pad.axes[3]) },
  { name: "Wrist pitch", keys: ["KeyF", "KeyR"], pad: "LT and RT", push: (pad) => trigger(pad, 6, 7) },
  { name: "Wrist roll", keys: ["KeyG", "KeyT"], pad: "Right stick across", push: (pad) => stick(pad.axes[2]) },
  { name: "Gripper", keys: ["KeyH", "KeyY"], pad: "LB and RB", push: (pad) => trigger(pad, 4, 5) },
];

// A stick's push, 0 inside the deadzone and growing to 1 at the rim, so a resting stick that reads 0.05 sends nothing.
function stick(value) {
  const size = Math.abs(value);
  return size < DEADZONE ? 0 : (Math.sign(value) * (size - DEADZONE)) / (1 - DEADZONE);
}

// A stick let go springs back past center for a moment, which reads as a short push the other way. `rebound`
// drops a gamepad push the other way within REBOUND_MS of the last push one way, so letting go only stops the joint.
// A stick swung across on purpose starts the other way REBOUND_MS late. `last` is the joint's { sign, at }.
export function rebound(last, value, now) {
  const sign = Math.sign(value);
  if (sign === 0) return 0;
  if (sign === -last.sign && now - last.at < REBOUND_MS) return 0;
  last.sign = sign;
  last.at = now;
  return value;
}

function trigger(pad, minus, plus) {
  return stick(pad.buttons[plus].value - pad.buttons[minus].value);
}

function typing(target) {
  return target.closest?.('input:not([type="range"]), select, textarea') != null;
}

// `send(message)` sends a message on /ws if it is open, and `stop()` stops the arm. Returns what the rest of the
// page tells this: `stopped(request)` after it asks the server to stop, and `refused(message)` for a refused drive.
export function createLiveDrive({ send, stop, toaster }) {
  const keys = new Set(); // The code of each drive key down.
  const held = new Map(); // Each hold button pressed, to its joint and sign.
  let pad = null; // The first standard gamepad, while the page has focus.
  let padStopDown = false;
  let moving = false; // Whether the last message sent moved anything.
  let sentAt = 0;
  // From a stop or a refusal until every push is let go, nothing is sent, so a key held through a stop does not
  // start the arm again. Letting go sends all zeros, which tells the server it may drive again.
  let dead = false;
  let stopping = false; // While the stop request is in flight, so the all-zero message cannot overtake it.
  let complained = false;
  const padPushes = JOINTS.map(() => ({ sign: 0, at: -Infinity })); // Each joint's last gamepad push, for `rebound`.

  function pushes(now) {
    return JOINTS.map((joint, index) => {
      let push = (keys.has(joint.keys[1]) ? 1 : 0) - (keys.has(joint.keys[0]) ? 1 : 0);
      for (const [button, sign] of held.values()) if (button === index) push += sign;
      if (pad) push += rebound(padPushes[index], joint.push(pad), now);
      return Math.max(-1, Math.min(1, push));
    });
  }

  function sendStill() {
    send({ type: "drive", velocity: STILL });
    moving = false;
  }

  function release() {
    keys.clear();
    held.clear();
    if (moving) sendStill();
  }

  function readGamepad() {
    const found = document.hasFocus() ? [...navigator.getGamepads()].find((p) => p?.mapping === "standard") : null;
    pad = found ?? null;
    const name = pad ? pad.id.split(" (")[0] : "No gamepad";
    const badge = document.getElementById("gamepad");
    if (badge.textContent !== name) {
      badge.textContent = name;
      badge.dataset.tone = pad ? "success" : "neutral";
    }
    const stopDown = pad?.buttons[STOP_BUTTON].pressed ?? false;
    if (stopDown && !padStopDown) stop();
    padStopDown = stopDown;
  }

  function frame(now) {
    readGamepad();
    const push = pushes(now);
    const pushing = push.some((value) => value !== 0);
    if (!pushing) complained = false;
    if (dead) {
      if (!pushing && !stopping) {
        dead = false;
        sendStill();
      }
    } else if (pushing && now - sentAt >= SEND_MS) {
      const scale = (MAX_VELOCITY * document.getElementById("drive-speed").valueAsNumber) / 100;
      send({ type: "drive", velocity: push.map((value) => Math.round(value * scale * 10) / 10) });
      moving = true;
      sentAt = now;
    } else if (!pushing && moving) {
      sendStill();
    }
    requestAnimationFrame(frame);
  }

  const rows = document.getElementById("drive-joints");
  JOINTS.forEach((joint, index) => {
    const row = document.getElementById("drive-row").content.firstElementChild.cloneNode(true);
    const [title, keyCell, padCell] = row.children;
    title.textContent = joint.name;
    keyCell.textContent = joint.keys.map((code) => code.slice(3)).join(" and ");
    padCell.textContent = joint.pad;
    for (const button of row.querySelectorAll("button")) {
      const sign = Number(button.dataset.sign);
      button.setAttribute("aria-label", `${joint.name} ${sign > 0 ? "+" : "−"}, hold to move`);
      button.addEventListener("pointerdown", () => held.set(button, [index, sign]));
      for (const type of ["pointerup", "pointercancel", "pointerleave"]) {
        button.addEventListener(type, () => held.delete(button));
      }
    }
    rows.append(row);
  });

  const driveKeys = new Set(JOINTS.flatMap((joint) => joint.keys));
  document.addEventListener("keydown", (event) => {
    if (!driveKeys.has(event.code) || typing(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
    event.preventDefault();
    keys.add(event.code);
  });
  document.addEventListener("keyup", (event) => keys.delete(event.code));
  window.addEventListener("blur", release);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) release();
  });
  requestAnimationFrame(frame);

  return {
    stopped(request) {
      dead = true;
      stopping = true;
      moving = false;
      request.finally(() => (stopping = false));
    },
    refused(message) {
      dead = true;
      moving = false;
      if (!complained) toaster.show({ title: "Drive refused", description: message, tone: "danger" });
      complained = true;
    },
  };
}
