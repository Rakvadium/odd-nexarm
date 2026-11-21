import { Img, staticFile } from "remotion";
import type { RunState } from "./state";

// The last picture the agent took from `camera`: what it saw there, which stays until it looks again.
export const ModelView = ({ run, camera }: { run: RunState; camera: string }) => {
  const { look } = run.lookOf(camera);
  if (!look) return <div className="no-signal">Not looked yet</div>;
  return <Img src={staticFile(`episode/${look.file}`)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />;
};
