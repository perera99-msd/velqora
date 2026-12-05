import { ArtifactViewerClient } from "./artifact-viewer-client";

export const metadata = {
  title: "VELQORA Isolated Artifact Sandbox",
  robots: { index: false, follow: false },
};

export default function ArtifactViewerPage() {
  return <ArtifactViewerClient />;
}
