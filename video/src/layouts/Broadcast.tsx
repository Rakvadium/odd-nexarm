import { interpolate } from "remotion";
import { Camera, MAIN, SIDE } from "../Camera";
import { ModelView } from "../ModelView";
import { type Episode, clock } from "../run";
import { speedLabel, useRunState } from "../state";
import type { Warp } from "../warp";
import "./broadcast.css";

// A sports broadcast: the main camera fills the frame. A score bug sits in the top-left corner. One framed rail down
// the right edge groups what the model sees with the live cameras. What the model says runs as a caption.
export const Broadcast = ({ episode, warp }: { episode: Episode; warp: Warp }) => {
  const run = useRunState(episode, warp);
  const textIn = run.message ? interpolate(run.since(run.message.t), [0, 6], [0, 1], { extrapolateRight: "clamp" }) : 0;
  return (
    <div className="bc">
      <div className="bc-main">
        <Camera feed={MAIN} t={run.t} />
      </div>
      <div className="bc-bug">
        <span className="bc-model">{episode.model}</span>
        <strong className="bc-clock">{clock(run.elapsed)}</strong>
        <span className={`bc-phase ${run.phase}`}>{PHASES[run.phase]}</span>
        <span className="bc-count">
          {run.motions} moves · {run.lookCount} looks
        </span>
        {run.speed > 1.05 && <span className="bc-speed">{speedLabel(run.speed)}</span>}
        <i className="bc-progress" style={{ width: `${run.progress * 100}%` }} />
      </div>
      <div className="bc-rail">
        <h2 className="bc-head bc-head-eyes">Model view</h2>
        {SIDE.map((feed) => (
          <figure key={`eyes-${feed.label}`} className="bc-tile">
            <ModelView run={run} camera={feed.label} />
            <figcaption>{feed.label}</figcaption>
          </figure>
        ))}
        <h2 className="bc-head">Live</h2>
        {SIDE.map((feed) => (
          <figure key={feed.label} className="bc-tile">
            <Camera feed={feed} t={run.t} />
            <figcaption>{feed.label}</figcaption>
          </figure>
        ))}
      </div>
      {run.message && (
        <p className="bc-caption">
          <span style={{ opacity: textIn }}>{run.message.text}</span>
        </p>
      )}
    </div>
  );
};

const PHASES = { ready: "Pre-task", working: "Live", done: "Final" };
