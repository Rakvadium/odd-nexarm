import { AbsoluteFill, OffthreadVideo, Sequence, staticFile, useCurrentFrame } from "remotion";
import { EndCard } from "./EndCard";
import { type Episode as Run, FPS, INTRO_FRAMES } from "./run";
import { Eyes, Stats, Thinking, Timeline, Title } from "./Hud";
import { Intro } from "./Intro";

const MAIN_CAMERA = "LongSide";
// Stands in for the main shot until the phone's clip is synced in.

export const Episode = ({ episode, speed }: { episode: Run | null; speed: number | null }) => {
  if (!episode || !speed) return <AbsoluteFill className="backdrop" />;
  const main = Math.ceil((episode.duration_s / speed) * FPS);
  const side = episode.cameras.find((name) => name !== MAIN_CAMERA);
  return (
    <AbsoluteFill className="backdrop">
      <Sequence durationInFrames={INTRO_FRAMES}>
        <Intro episode={episode} />
      </Sequence>
      <Sequence from={INTRO_FRAMES} durationInFrames={main}>
        <OffthreadVideo className="fill" src={staticFile(`episode/${MAIN_CAMERA}.mp4`)} playbackRate={speed} muted />
        <Overlays episode={episode} speed={speed} side={side} />
      </Sequence>
      <Sequence from={INTRO_FRAMES + main}>
        <EndCard episode={episode} />
      </Sequence>
    </AbsoluteFill>
  );
};

const Overlays = ({ episode, speed, side }: { episode: Run; speed: number; side: string | undefined }) => {
  const t = (useCurrentFrame() / FPS) * speed;
  return (
    <AbsoluteFill>
      <Title episode={episode} />
      <div className="column">
        {side && (
          <figure className="panel">
            <OffthreadVideo className="pip" src={staticFile(`episode/${side}.mp4`)} playbackRate={speed} muted />
            <figcaption>{side} · live</figcaption>
          </figure>
        )}
        <Eyes episode={episode} t={t} speed={speed} />
      </div>
      <Thinking episode={episode} t={t} speed={speed} />
      <div className="bottom">
        <Stats episode={episode} t={t} speed={speed} />
        <Timeline episode={episode} t={t} />
      </div>
    </AbsoluteFill>
  );
};
