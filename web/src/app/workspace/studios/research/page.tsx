import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { DeepResearchStudio } from "@/components/studios/DeepResearchStudio";

export default function DeepResearchStudioPage() {
  return (
    <WorkspaceGate>
      <DeepResearchStudio />
    </WorkspaceGate>
  );
}
