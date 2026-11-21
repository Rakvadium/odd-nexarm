import { OffthreadVideo, staticFile, useCurrentFrame } from "remotion";
import { FPS } from "./run";

export type Feed = { label: string; file: string | null };

// The phone will be the main shot. Until it is synced in, LongSide stands in for it.
export const MAIN: Feed = { label: "Main", file: "LongSide" };
// The cameras shown live beside the main shot. The agent's view of each is shown too, from its pictures.
export const SIDE: Feed[] = [
  { label: "LongSide", file: "LongSide" },
  { label: "ShortSide", file: "ShortSide" },
];

// A camera's frame at run time `t`. The recorder writes frame N at N / FPS seconds. Each frame trims the video's
// start so this frame of the section lands on frame N. A Freeze would be simpler, but Remotion clamps a frozen
// video to the composition's length, which a sped-up run is shorter than, so the picture stopped partway.
export const Camera = ({ feed, t, className }: { feed: Feed; t: number; className?: string }) => {
  const frame = useCurrentFrame();
  if (!feed.file) return <div className={`no-signal ${className ?? ""}`}>Not connected</div>;
  const trim = Math.max(0, Math.round(t * FPS) - frame);
  return (
    <OffthreadVideo
      className={className}
      src={staticFile(`episode/${feed.file}.mp4`)}
      trimBefore={trim}
      muted
      style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
    />
  );
};
