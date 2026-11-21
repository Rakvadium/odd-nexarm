import { type ComponentType, useMemo } from "react";
import { AbsoluteFill, Sequence } from "remotion";
import { EndCard } from "./EndCard";
import { Intro } from "./Intro";
import { FPS, INTRO_FRAMES, type Episode as Run } from "./run";
import { makeWarp, type Warp } from "./warp";

export type Layout = ComponentType<{ episode: Run; warp: Warp }>;

// An episode in one layout: the intro card, the run, and the end card. `theme` names the layout's look, which the
// cards pick up too.
export const Episode = ({ episode, layout: RunView, theme }: { episode: Run | null; layout: Layout; theme: string }) => {
  const warp = useMemo(() => (episode ? makeWarp(episode) : null), [episode]);
  if (!episode || !warp) return <AbsoluteFill className={`card ${theme}`} />;
  const main = Math.ceil(warp.length * FPS);
  return (
    <AbsoluteFill className={theme}>
      <Sequence durationInFrames={INTRO_FRAMES}>
        <Intro episode={episode} />
      </Sequence>
      <Sequence from={INTRO_FRAMES} durationInFrames={main}>
        <RunView episode={episode} warp={warp} />
      </Sequence>
      <Sequence from={INTRO_FRAMES + main}>
        <EndCard episode={episode} />
      </Sequence>
    </AbsoluteFill>
  );
};
