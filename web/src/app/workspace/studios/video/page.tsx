import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { VideoStudio } from "@/components/studios/VideoStudio";

export default function VideoStudioPage() {
  return (
    <WorkspaceGate>
      <VideoStudio />
    </WorkspaceGate>
  );
}
