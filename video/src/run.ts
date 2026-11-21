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
  // Until a little after the agent's last action. The scorecard's duration_s is the whole recording.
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
export const MAIN_SECONDS = 90;
// A run plays sped up so its middle lasts about this long, but never slower than real time.

export function speedFor(episode: Episode): number {
  return Math.max(1, Math.round((episode.duration_s / MAIN_SECONDS) * 2) / 2);
}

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
