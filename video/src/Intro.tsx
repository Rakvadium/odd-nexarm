import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { Episode } from "./run";

export const Intro = ({ episode }: { episode: Episode }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const rise = spring({ frame, fps, config: { damping: 16 } });
  const task = interpolate(frame, [20, 35], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <AbsoluteFill className="card">
      <span className="brand big">LLM Arena</span>
      <h1 style={{ transform: `translateY(${interpolate(rise, [0, 1], [40, 0])}px)`, opacity: rise }}>
        {episode.model}
      </h1>
      <p className="card-task" style={{ opacity: task }}>
        “{episode.task}”
      </p>
    </AbsoluteFill>
  );
};
