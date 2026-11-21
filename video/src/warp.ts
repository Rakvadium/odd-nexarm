import { type Episode, shown } from "./run";

// How run time maps to episode time. The arm's motions play close to real time, and the stretches where it sits
// still, such as while the model thinks, fast-forward, so nothing is cut but nothing drags.

export const ACTIVE_SPEED = 1.5;
export const IDLE_SPEED = 6;
// The least an idle stretch is sped up. A long one goes faster, to last about IDLE_SECONDS on screen.
export const IDLE_SECONDS = 2.5;
const STEP_S = 0.1;
const MOVE_MM = 2;
// A tip that moves more than this between two poses, or a claw that changes, counts as the arm moving.
const PAD_S = 0.6;
// Activity starts this early and ends this late, so a motion is not caught already under way.
const RAMP_S = 1.2;
// Speed changes are smoothed over this much run time, so they ease instead of jumping.

export type Warp = {
  // Seconds of episode for the run section, from just before the task starts to just after it ends.
  length: number;
  // Run time at `seconds` into the episode's run section.
  runAt: (seconds: number) => number;
  // Episode seconds at run time `t`.
  outAt: (t: number) => number;
  // How fast the run plays at run time `t`.
  speedAt: (t: number) => number;
};

export function makeWarp(episode: Episode): Warp {
  const { from, to } = shown(episode);
  const samples = Math.ceil((to - from) / STEP_S) + 1;
  const active = activity(episode, from, samples);
  const raw = speeds(active);
  const speed = smooth(raw, Math.round(RAMP_S / STEP_S));
  const out = [0];
  for (let i = 1; i < samples; i++) out.push(out[i - 1] + STEP_S / speed[i - 1]);
  const index = (t: number) => Math.min(samples - 1, Math.max(0, (t - from) / STEP_S));
  const lerp = (values: number[], at: number) => {
    const i = Math.floor(at);
    const j = Math.min(values.length - 1, i + 1);
    return values[i] + (values[j] - values[i]) * (at - i);
  };
  return {
    length: out[samples - 1],
    outAt: (t) => lerp(out, index(t)),
    speedAt: (t) => lerp(speed, index(t)),
    runAt: (seconds) => {
      let low = 0;
      let high = samples - 1;
      while (high - low > 1) {
        const mid = (low + high) >> 1;
        if (out[mid] <= seconds) low = mid;
        else high = mid;
      }
      const span = out[high] - out[low];
      const along = span > 0 ? Math.min(1, Math.max(0, (seconds - out[low]) / span)) : 0;
      return from + (low + along) * STEP_S;
    },
  };
}

// Whether the arm is busy at each sample: a trajectory running, or the tip or claw moving between poses.
function activity(episode: Episode, from: number, samples: number): boolean[] {
  const active = new Array<boolean>(samples).fill(false);
  const mark = (start: number, end: number) => {
    const first = Math.max(0, Math.floor((start - from - PAD_S) / STEP_S));
    const last = Math.min(samples - 1, Math.ceil((end - from + PAD_S) / STEP_S));
    for (let i = first; i <= last; i++) active[i] = true;
  };
  const running = new Map<string, number>();
  for (const event of episode.events) {
    if (event.kind === "started") running.set(event.action, event.t);
    else if (running.has(event.action)) {
      mark(running.get(event.action) ?? event.t, event.t);
      running.delete(event.action);
    }
  }
  for (let i = 1; i < episode.poses.length; i++) {
    const [a, b] = [episode.poses[i - 1], episode.poses[i]];
    if (Math.hypot(b.x - a.x, b.y - a.y, b.z - a.z) > MOVE_MM || a.claw !== b.claw) mark(a.t, b.t);
  }
  return active;
}

// The speed for each sample: ACTIVE_SPEED while busy, and for each idle stretch, fast enough to last about
// IDLE_SECONDS but never slower than IDLE_SPEED.
function speeds(active: boolean[]): number[] {
  const speed = new Array<number>(active.length);
  let start = 0;
  while (start < active.length) {
    let end = start;
    while (end < active.length && active[end] === active[start]) end++;
    const length = (end - start) * STEP_S;
    const fill = active[start] ? ACTIVE_SPEED : Math.max(IDLE_SPEED, length / IDLE_SECONDS);
    speed.fill(fill, start, end);
    start = end;
  }
  return speed;
}

// A moving average of the speeds' logarithms, so a ramp from 1.5× to 30× eases in evenly.
function smooth(values: number[], width: number): number[] {
  const logs = values.map(Math.log);
  return logs.map((_, i) => {
    const from = Math.max(0, i - width);
    const to = Math.min(logs.length - 1, i + width);
    let sum = 0;
    for (let j = from; j <= to; j++) sum += logs[j];
    return Math.exp(sum / (to - from + 1));
  });
}
