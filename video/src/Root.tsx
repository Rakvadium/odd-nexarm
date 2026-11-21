import { Composition, staticFile } from "remotion";
import { Episode as EpisodeView } from "./Episode";
import { type Episode, FPS, INTRO_FRAMES, OUTRO_FRAMES, speedFor } from "./run";
import "./style.css";

type Props = { episode: Episode | null; speed: number | null };

export const Root = () => (
  <Composition
    id="Episode"
    component={EpisodeView}
    width={1920}
    height={1080}
    fps={FPS}
    durationInFrames={INTRO_FRAMES + OUTRO_FRAMES + FPS}
    defaultProps={{ episode: null, speed: null } satisfies Props}
    calculateMetadata={async ({ props }: { props: Props }) => {
      const episode: Episode = props.episode ?? (await (await fetch(staticFile("episode/episode.json"))).json());
      const speed = props.speed ?? speedFor(episode);
      const main = Math.ceil((episode.duration_s / speed) * FPS);
      return { durationInFrames: INTRO_FRAMES + main + OUTRO_FRAMES, props: { episode, speed } };
    }}
  />
);
