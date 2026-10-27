// The drive page. It shows the newest state message from /ws and turns clicks into API calls. The server and
// its safety layer decide what reaches the arm, so this page only asks. Message shapes are in docs/web.md.
// Driving live from keys, hold buttons, and a gamepad is in live.js.

import { appendLogLine, createToaster, enhance } from "/odd-design/js/enhance.js";
import { createLiveDrive } from "/static/live.js";

const SERVOS = ["Base", "Shoulder", "Elbow", "Wrist pitch", "Wrist roll", "Gripper"];
const POSE_FIELDS = [
  ["x", "X", " mm"],
  ["y", "Y", " mm"],
  ["z", "Z", " mm"],
  ["pitch", "Pitch", "°"],
  ["roll", "Roll", "°"],
  ["claw", "Claw", ""],
];
const EVENT_TONES = {
  started: "info",
  finished: "success",
  stopped: "warning",
  refused: "danger",
  error: "danger",
  disconnected: "danger",
};
const JOG_DURATION_S = 0.5;
const HOME_POSE = "rest";
const HOME_DURATION_S = 1;
const MAX_JOG_COUNTS = 100;
const STOP_LATCH_MS = 1000;
const RETRY_MIN_MS = 500;
const RETRY_MAX_MS = 8000;

const $ = (id) => document.getElementById(id);
const toaster = createToaster();

let state = null; // The newest state message, or null while /ws is closed.
let socket = null; // The open /ws, or null.
let replaying = false; // True from a /ws connect until its first state, while the server resends its last events.
let retryMs = RETRY_MIN_MS;
let stopLatchedUntil = 0;
const joints = []; // One per servo: the elements that show it, and what the page last wrote to them.

async function post(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    return { ok: false, status: 0, detail: "The server is unreachable." };
  }
  const data = await response.json();
  if (response.ok) return { ok: true, status: response.status, data };
  // FastAPI sends a 422 for a body of the wrong shape as a list of problems, and every other error as a string.
  const detail = typeof data.detail === "string" ? data.detail : data.detail.map((problem) => problem.msg).join(". ");
  return { ok: false, status: response.status, detail };
}

function complain(label, result) {
  const refused = result.status === 409 || result.status === 422;
  toaster.show({
    title: refused ? `${label} refused` : `${label} failed`,
    description: result.detail,
    tone: result.status === 422 ? "warning" : "danger",
  });
}

async function act(label, path, body) {
  const result = await post(path, body);
  if (!result.ok) complain(label, result);
  return result.ok;
}

function locked() {
  return state === null || !state.connected || state.busy !== null;
}

function position(servo) {
  return state.goals[servo] ?? state.counts[servo];
}

function stop() {
  stopLatchedUntil = performance.now() + STOP_LATCH_MS;
  setTimeout(render, STOP_LATCH_MS);
  render();
  live.stopped(act("Stop", "/api/stop"));
}

function badge(id, text, tone) {
  $(id).textContent = text;
  $(id).dataset.tone = tone;
}

function render() {
  if (state === null) badge("connection", "No server", "danger");
  else if (!state.connected) badge("connection", "Arm disconnected", "danger");
  else badge("connection", "Connected", "success");
  if (state?.busy) badge("activity", `Busy: ${state.busy}`, "warning");
  else badge("activity", "Idle", "neutral");

  $("stop").setAttribute("aria-pressed", String(performance.now() < stopLatchedUntil));
  for (const id of ["home", "hold", "move-go", "pose-play", "sequence-play", "record-go"]) {
    $(id).setAttribute("aria-disabled", String(locked()));
  }

  const known = state !== null && state.counts !== null;
  joints.forEach((joint, servo) => {
    joint.stepper.disabled = locked();
    if (!known) return;
    const here = position(servo);
    joint.count.textContent = state.counts[servo];
    joint.goal.textContent = state.goals[servo] ?? "none";
    joint.meter.value = state.counts[servo];
    if (!joint.pressing) {
      // The value attribute too, so the stepper sees the change and greys a button at a limit.
      joint.stepper.value = joint.shown = here;
      joint.stepper.setAttribute("value", here);
    }
    if (!joint.touched) joint.slider.value = joint.number.value = here;
  });

  for (const [key, , unit] of POSE_FIELDS) {
    const value = state?.pose?.[key];
    $(`pose-${key}`).textContent = value === undefined ? "unknown" : `${key === "pitch" ? value.toFixed(1) : value}${unit}`;
  }
  const age = state?.pose_age_s;
  $("pose-age").textContent = age === null || age === undefined ? "unknown" : `${age.toFixed(2)} s`;
}

function buildJoints(ranges) {
  const rows = $("joints");
  const fields = $("move-fields");
  SERVOS.forEach((name, servo) => {
    const [low, high] = ranges[servo];
    const span = high - low;
    const row = $("joint-row").content.firstElementChild.cloneNode(true);
    const [title, count, goal] = row.children;
    title.textContent = name;
    const meter = row.querySelector("meter");
    Object.assign(meter, { min: low, max: high, low: low + span / 10, high: high - span / 10, optimum: low + span / 2 });
    meter.setAttribute("aria-label", `${name} in its safe range`);
    row.querySelector(".arm-range .odd-muted").textContent = `${low} to ${high}`;
    row.querySelector(".odd-stepper").setAttribute("aria-label", `Jog ${name.toLowerCase()}`);
    const stepper = row.querySelector('input[type="number"]');
    Object.assign(stepper, { min: low, max: high });
    stepper.setAttribute("aria-label", `${name} jog target`);
    rows.append(row);

    const field = $("move-field").content.firstElementChild.cloneNode(true);
    const label = field.querySelector("label");
    const [slider, number] = field.querySelectorAll("input");
    label.textContent = name;
    label.id = `move-${servo}-label`;
    label.htmlFor = slider.id = `move-${servo}`;
    number.id = `move-${servo}-number`;
    number.setAttribute("aria-labelledby", label.id);
    Object.assign(slider, { min: low, max: high });
    fields.append(field);

    const joint = { count, goal, meter, stepper, slider, number, shown: 0, pressing: false, touched: false };
    joints.push(joint);
    stepper.addEventListener("input", () => (joint.pressing = true));
    stepper.addEventListener("change", () => jog(servo, joint));
    slider.addEventListener("input", () => (joint.touched = true));
  });

  for (const [key, label] of POSE_FIELDS.concat([["age", "Pose age"]])) {
    const stat = $("pose-stat").content.firstElementChild.cloneNode(true);
    stat.querySelector(".odd-muted").textContent = label;
    stat.querySelector(".odd-stat-value").id = `pose-${key}`;
    $("pose").append(stat);
  }
}

async function jog(servo, joint) {
  joint.pressing = false;
  const delta = Math.max(-MAX_JOG_COUNTS, Math.min(MAX_JOG_COUNTS, joint.stepper.valueAsNumber - joint.shown));
  if (locked() || !delta) return render();
  await act(`Jog ${SERVOS[servo].toLowerCase()}`, "/api/jog", {
    servo: servo + 1,
    delta_counts: delta,
    duration_s: JOG_DURATION_S,
  });
}

async function loadLibrary() {
  for (const [kind, select] of [["poses", $("pose-name")], ["sequences", $("sequence-name")]]) {
    const names = (await (await fetch(`/api/${kind}`)).json())[kind];
    const chosen = select.value;
    select.replaceChildren(...names.map((name) => new Option(name, name, false, name === chosen)));
  }
}

function send(message) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}

function connect() {
  socket = new WebSocket(`ws://${location.host}/ws`);
  socket.onopen = () => {
    retryMs = RETRY_MIN_MS;
    replaying = true;
    $("log").replaceChildren();
    loadLibrary();
  };
  socket.onmessage = (message) => {
    const data = JSON.parse(message.data);
    if (data.type === "state") {
      replaying = false;
      state = data;
      render();
      return;
    }
    if (data.type === "refused") return live.refused(data.message);
    const text = [`${data.kind[0].toUpperCase()}${data.kind.slice(1)} ${data.action}`, data.message].filter(Boolean);
    appendLogLine($("log"), text.join(": "), { tone: EVENT_TONES[data.kind], time: replaying ? undefined : new Date() });
  };
  socket.onclose = () => {
    socket = null;
    state = null;
    render();
    setTimeout(connect, retryMs);
    retryMs = Math.min(retryMs * 2, RETRY_MAX_MS);
  };
}

function onClick(id, handler) {
  $(id).addEventListener("click", (event) => {
    if (event.currentTarget.getAttribute("aria-disabled") !== "true") handler();
  });
}

function wire() {
  $("stop").addEventListener("click", stop);
  document.addEventListener(
    "keydown",
    (event) => {
      if (event.repeat) return;
      const typing = event.target.closest?.('input:not([type="range"]), select, textarea');
      if (event.key === "Escape" || (event.key === " " && !typing)) {
        if (event.key === " ") event.preventDefault();
        stop();
      }
    },
    true,
  );

  onClick("home", () => act("Home", `/api/poses/${HOME_POSE}/play`, { duration_s: HOME_DURATION_S }));
  onClick("hold", () => act("Hold", "/api/hold"));

  $("move").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (locked()) return;
    const targets = joints.map((joint) => (joint.touched ? joint.slider.valueAsNumber : null));
    if (targets.every((target) => target === null)) {
      toaster.show({ title: "Nothing to move", description: "Move a slider first.", tone: "info" });
      return;
    }
    if (await act("Move", "/api/move", { targets, duration_s: $("move-duration").valueAsNumber })) {
      for (const joint of joints) joint.touched = false;
    }
  });
  onClick("move-reset", () => {
    for (const joint of joints) joint.touched = false;
    render();
  });

  onClick("pose-play", () => {
    const name = $("pose-name").value;
    if (!name || !$("pose-duration").reportValidity()) return;
    act(`Pose ${name}`, `/api/poses/${encodeURIComponent(name)}/play`, { duration_s: $("pose-duration").valueAsNumber });
  });
  onClick("sequence-play", () => {
    const name = $("sequence-name").value;
    if (name) act(`Sequence ${name}`, `/api/sequences/${encodeURIComponent(name)}/play`);
  });

  $("record").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!locked()) record($("record-name").value, false);
  });
  onClick("overwrite-go", () => {
    $("overwrite").close();
    record($("record-name").value, true);
  });
}

async function record(name, overwrite) {
  const result = await post(`/api/poses/${encodeURIComponent(name)}`, { overwrite });
  await loadLibrary();
  if (result.ok) {
    toaster.show({ title: `Recorded ${name}`, description: result.data.counts.join(", "), tone: "success" });
  } else if (result.status === 409 && !overwrite && [...$("pose-name").options].some((o) => o.value === name)) {
    $("overwrite-text").textContent = `A pose named ${name} exists. Replace it with where the arm is now?`;
    $("overwrite").showModal();
  } else {
    complain(`Record ${name}`, result);
  }
}

const ranges = (await (await fetch("/api/ranges")).json()).ranges;
buildJoints(ranges);
const live = createLiveDrive({ send, stop, toaster });
enhance();
wire();
render();
connect();
