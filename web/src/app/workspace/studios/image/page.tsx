import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { ImageStudio } from "@/components/studios/ImageStudio";

export default function ImageStudioPage() {
  return (
    <WorkspaceGate>
      <ImageStudio />
    </WorkspaceGate>
  );
}
