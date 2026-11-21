import { Img, interpolate, spring, staticFile, useVideoConfig } from "remotion";
import { type Episode, clock, countUntil, latest } from "./run";

type At = { episode: Episode; t: number; speed: number };

// How long since a moment at run time `since`, in output frames, for springs and fades.
const framesSince = (t: number, since: number, speed: number, fps: number) => ((t - since) / speed) * fps;

export const Title = ({ episode }: { episode: Episode }) => (
  <header className="title">
    <span className="brand">LLM Arena</span>
    <span className="model">{episode.model}</span>
    <p className="task">{episode.task}</p>
  </header>
);

export const Eyes = ({ episode, t, speed }: At) => {
  const { fps } = useVideoConfig();
  const look = latest(episode.looks, t);
  if (!look) {
    return (
      <figure className="panel eyes empty">
        <figcaption>What the model sees · nothing yet</figcaption>
      </figure>
    );
  }
  const pop = spring({ frame: framesSince(t, look.t, speed, fps), fps, config: { damping: 14 } });
  const number = countUntil(
    episode.looks.map((l) => l.t),
    t,
  );
  return (
    <figure className="panel eyes" style={{ transform: `scale(${interpolate(pop, [0, 1], [1.06, 1])})` }}>
      <Img className="pip" src={staticFile(`episode/${look.file}`)} />
      <div className="flash" style={{ opacity: interpolate(pop, [0, 1], [0.7, 0]) }} />
      <figcaption>
        What the model sees · {look.camera} · look {number}
      </figcaption>
    </figure>
  );
};

export const Thinking = ({ episode, t, speed }: At) => {
  const { fps } = useVideoConfig();
  const message = latest(
    episode.messages.filter((m) => m.role === "assistant"),
    t,
  );
  if (!message) return null;
  const fade = interpolate(framesSince(t, message.t, speed, fps), [0, 8], [0, 1], { extrapolateRight: "clamp" });
  return (
    <section className="thinking" style={{ opacity: fade }}>
      <h2>{episode.model} is thinking</h2>
      <p>{message.text}</p>
    </section>
  );
};

export const Stats = ({ episode, t, speed }: At) => {
  const pose = latest(episode.poses, t);
  const refused = countUntil(
    episode.events.filter((e) => e.kind === "refused").map((e) => e.t),
    t,
  );
  const looks = countUntil(
    episode.looks.map((l) => l.t),
    t,
  );
  return (
    <div className="stats">
      <Stat label="Time" value={clock(t)} />
      {speed > 1 && <Stat label="Speed" value={`${speed}×`} />}
      <Stat label="Motions" value={String(countUntil(episode.requests, t))} />
      <Stat label="Looks" value={String(looks)} />
      {refused > 0 && <Stat label="Refused" value={String(refused)} />}
      {pose && <Stat label="Tip" value={`${pose.x}, ${pose.y}, ${pose.z} mm`} />}
    </div>
  );
};

const Stat = ({ label, value }: { label: string; value: string }) => (
  <div className="stat">
    <span>{label}</span>
    <strong>{value}</strong>
  </div>
);

export const Timeline = ({ episode, t }: { episode: Episode; t: number }) => {
  const at = (time: number) => `${(time / episode.duration_s) * 100}%`;
  const refused = episode.events.filter((e) => e.kind === "refused");
  return (
    <div className="timeline">
      {episode.requests.map((time, i) => (
        <i key={`r${i}`} className="tick motion" style={{ left: at(time) }} />
      ))}
      {episode.looks.map((look, i) => (
        <i key={`l${i}`} className="tick look" style={{ left: at(look.t) }} />
      ))}
      {refused.map((e, i) => (
        <i key={`x${i}`} className="tick refused" style={{ left: at(e.t) }} />
      ))}
      <div className="played" style={{ width: at(Math.min(t, episode.duration_s)) }} />
    </div>
  );
};
