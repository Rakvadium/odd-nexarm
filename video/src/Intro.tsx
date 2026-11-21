import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import type { Episode } from "./run";

export const Intro = ({ episode }: { episode: Episode }) => {
  const frame = useCurrentFrame();
  const name = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });
  const task = interpolate(frame, [14, 26], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <AbsoluteFill className="card">
      <div>
        <p className="card-kicker" style={{ opacity: name }}>
          Robot arm trial
        </p>
        <h1 style={{ opacity: name }}>{episode.model}</h1>
        <p className="card-note" style={{ opacity: task }}>
          {episode.task}
        </p>
      </div>
    </AbsoluteFill>
  );
};
