import { Composition, staticFile } from "remotion";
import { Episode as EpisodeView, type Layout } from "./Episode";
import { Broadcast } from "./layouts/Broadcast";
import { Multiview } from "./layouts/Multiview";
import { type Episode, FPS, INTRO_FRAMES, OUTRO_FRAMES } from "./run";
import { makeWarp } from "./warp";
import "./style.css";

const LAYOUTS: { id: string; layout: Layout; theme: string }[] = [
  { id: "Multiview", layout: Multiview, theme: "theme-mv" },
  { id: "Broadcast", layout: Broadcast, theme: "theme-bc" },
];

type Props = { episode: Episode | null };

const metadata = async ({ props }: { props: Props }) => {
  const episode: Episode = props.episode ?? (await (await fetch(staticFile("episode/episode.json"))).json());
  const main = Math.ceil(makeWarp(episode).length * FPS);
  return { durationInFrames: INTRO_FRAMES + main + OUTRO_FRAMES, props: { episode } };
};

export const Root = () => (
  <>
    {LAYOUTS.map(({ id, layout, theme }) => (
      <Composition
        key={id}
        id={id}
        component={({ episode }: Props) => <EpisodeView episode={episode} layout={layout} theme={theme} />}
        width={1920}
        height={1080}
        fps={FPS}
        durationInFrames={INTRO_FRAMES + OUTRO_FRAMES + FPS}
        defaultProps={{ episode: null } satisfies Props}
        calculateMetadata={metadata}
      />
    ))}
  </>
);
