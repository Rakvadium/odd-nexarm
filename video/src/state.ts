import { useCurrentFrame, useVideoConfig } from "remotion";
import { type Episode, countUntil, latest, taskTime } from "./run";
import type { Warp } from "./warp";

// Everything a layout draws at the current frame, worked out once so each layout only places it.
export function useRunState(episode: Episode, warp: Warp) {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = warp.runAt(frame / fps);
  // Frames on screen since run time `at`, for fades and pulses.
  const since = (at: number) => (warp.outAt(t) - warp.outAt(at)) * fps;
  const look = latest(episode.looks, t);
  const message = latest(
    episode.messages.filter((m) => m.role === "assistant"),
    t,
  );
  const lookTimes = episode.looks.map((l) => l.t);
  const refusals = episode.events.filter((e) => e.kind === "refused").map((e) => e.t);
  const phase: "ready" | "working" | "done" =
    t < episode.task_start_s ? "ready" : t > episode.task_end_s ? "done" : "working";
  // The newest picture the agent took from `camera`, and how many it has taken from it so far.
  const lookOf = (camera: string) => {
    const mine = episode.looks.filter((l) => l.camera === camera);
    return { look: latest(mine, t), count: countUntil(mine.map((l) => l.t), t) };
  };
  return {
    t,
    lookOf,
    since,
    phase,
    elapsed: taskTime(episode, t),
    speed: warp.speedAt(t),
    look,
    lookCount: countUntil(lookTimes, t),
    message,
    motions: countUntil(episode.requests, t),
    refused: countUntil(refusals, t),
    pose: latest(episode.poses, t),
    // How far through the task, from 0 to 1, for progress bars.
    progress: Math.min(1, Math.max(0, (t - episode.task_start_s) / (episode.task_end_s - episode.task_start_s))),
  };
}

export type RunState = ReturnType<typeof useRunState>;

// Speed as a short label: one decimal under 3×, whole numbers above.
export const speedLabel = (speed: number) => `${speed >= 3 ? Math.round(speed) : speed.toFixed(1)}×`;
