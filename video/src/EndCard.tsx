import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { type Episode, clock } from "./run";

const VERDICTS: Record<string, string> = { success: "Success", failure: "Failed", stopped: "Stopped" };

export const EndCard = ({ episode }: { episode: Episode }) => {
  const frame = useCurrentFrame();
  const score = episode.scorecard;
  const fade = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill className="card">
      <div style={{ opacity: fade, transform: `translateY(${interpolate(fade, [0, 1], [16, 0])}px)` }}>
        <p className="card-kicker">{episode.model}</p>
        <h1 className={`card-verdict ${score.result}`}>{VERDICTS[score.result] ?? score.result}</h1>
        <dl className="card-scores">
          <div>
            <dt>Task time</dt>
            <dd>{clock(episode.task_end_s - episode.task_start_s)}</dd>
          </div>
          <div>
            <dt>Moves</dt>
            <dd>{score.motions}</dd>
          </div>
          <div>
            <dt>Looks</dt>
            <dd>{score.looks}</dd>
          </div>
          <div>
            <dt>Refused</dt>
            <dd>{score.refused}</dd>
          </div>
        </dl>
        {score.notes && <p className="card-note">{score.notes}</p>}
      </div>
    </AbsoluteFill>
  );
};
