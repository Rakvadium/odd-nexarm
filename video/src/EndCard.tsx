import { AbsoluteFill, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { type Episode, clock } from "./run";

const VERDICTS: Record<string, string> = { success: "Success", failure: "Failed", stopped: "Stopped" };

export const EndCard = ({ episode }: { episode: Episode }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const score = episode.scorecard;
  const stamp = spring({ frame, fps, config: { damping: 10, mass: 0.6 } });
  return (
    <AbsoluteFill className="card">
      <span className="brand big">{episode.model}</span>
      <h1 className={`verdict ${score.result}`} style={{ transform: `scale(${2 - stamp})`, opacity: stamp }}>
        {VERDICTS[score.result] ?? score.result}
      </h1>
      <div className="scores">
        <Score label="Time" value={clock(episode.duration_s)} />
        <Score label="Motions" value={score.motions} />
        <Score label="Looks" value={score.looks} />
        <Score label="Refused" value={score.refused} />
      </div>
      {score.notes && <p className="card-task">{score.notes}</p>}
    </AbsoluteFill>
  );
};

const Score = ({ label, value }: { label: string; value: string | number }) => (
  <div className="score">
    <strong>{value}</strong>
    <span>{label}</span>
  </div>
);
