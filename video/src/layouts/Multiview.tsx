import { interpolate } from "remotion";
import { Camera, MAIN, SIDE } from "../Camera";
import { ModelView } from "../ModelView";
import { type Episode, clock } from "../run";
import { speedLabel, useRunState } from "../state";
import type { Warp } from "../warp";
import "./multiview.css";

// A control-room grid. The main camera takes the left, with nothing drawn over it. Down the right are four tiles:
// the model's last picture from each camera, then each camera live. A slim bar under the main camera holds the
// clock, the model's latest words, and the counts.
export const Multiview = ({ episode, warp }: { episode: Episode; warp: Warp }) => {
  const run = useRunState(episode, warp);
  const textIn = run.message ? interpolate(run.since(run.message.t), [0, 6], [0, 1], { extrapolateRight: "clamp" }) : 0;
  return (
    <div className="mv">
      <div className="mv-main">
        <Camera feed={MAIN} t={run.t} />
      </div>
      <div className="mv-side">
        {SIDE.map((feed) => (
          <figure key={`eyes-${feed.label}`} className="mv-tile mv-eyes">
            <ModelView run={run} camera={feed.label} />
            <figcaption>
              Model's view · {feed.label} · {run.lookOf(feed.label).count}
            </figcaption>
          </figure>
        ))}
        {SIDE.map((feed) => (
          <figure key={feed.label} className="mv-tile">
            <Camera feed={feed} t={run.t} />
            <figcaption>{feed.label}</figcaption>
          </figure>
        ))}
      </div>
      <section className="mv-bar">
        <div className="mv-progress" style={{ width: `${run.progress * 100}%` }} />
        <div className="mv-clock">
          <span className={`mv-phase ${run.phase}`}>{PHASES[run.phase]}</span>
          <strong>{clock(run.elapsed)}</strong>
        </div>
        <div className="mv-words">
          <header>
            <strong>{episode.model}</strong>
            <span>{episode.task}</span>
          </header>
          <p style={{ opacity: textIn }}>{run.message?.text ?? ""}</p>
        </div>
        <dl className="mv-counts">
          <div>
            <dt>Moves</dt>
            <dd>{run.motions}</dd>
          </div>
          <div>
            <dt>Looks</dt>
            <dd>{run.lookCount}</dd>
          </div>
          <div>
            <dt>Speed</dt>
            <dd>{speedLabel(run.speed)}</dd>
          </div>
        </dl>
      </section>
    </div>
  );
};

const PHASES = { ready: "Ready", working: "Working", done: "Done" };
