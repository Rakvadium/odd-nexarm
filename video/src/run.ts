// The run, as tools/prepare_episode.py writes it to public/episode/episode.json. Every `t` is seconds since the
// run started.

export type Look = { t: number; camera: string; file: string };
export type Pose = { t: number; x: number; y: number; z: number; claw: number };
export type RunEvent = { t: number; kind: string; action: string; message: string };
export type Message = { t: number; role: string; text: string };

export type Episode = {
  model: string;
  task: string;
  duration_s: number;
  // When the agent got its task and when it said it was done. The recording runs on around them.
  task_start_s: number;
  task_end_s: number;
  cameras: string[];
  scorecard: { result: string; notes: string; motions: number; refused: number; looks: number; duration_s: number };
  looks: Look[];
  requests: number[];
  poses: Pose[];
  events: RunEvent[];
  messages: Message[];
};

export const FPS = 30;
export const INTRO_FRAMES = 3 * FPS;
export const OUTRO_FRAMES = 6 * FPS;
export const LEAD_S = 1.5;
export const TAIL_S = 2.5;
// The run section shows a little before the task starts and after it ends, so neither edge is abrupt.

// The run seconds the episode shows.
export const shown = (episode: Episode) => ({
  from: Math.max(0, episode.task_start_s - LEAD_S),
  to: Math.min(episode.duration_s, episode.task_end_s + TAIL_S),
});

// The agent's time on the task at run time `t`: zero before it starts, stopped once it ends.
export const taskTime = (episode: Episode, t: number) =>
  Math.min(Math.max(0, t - episode.task_start_s), episode.task_end_s - episode.task_start_s);
// The last item at or before `t`, from items sorted by `t`, or undefined if none has come yet.
export function latest<T extends { t: number }>(items: T[], t: number): T | undefined {
  let found: T | undefined;
  for (const item of items) {
    if (item.t > t) break;
    found = item;
  }
  return found;
}

export function countUntil(times: number[], t: number): number {
  return times.filter((at) => at <= t).length;
}

export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
