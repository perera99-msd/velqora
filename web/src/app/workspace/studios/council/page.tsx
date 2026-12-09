import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { CouncilStudio } from "@/components/studios/CouncilStudio";

export default function CouncilStudioPage() {
  return (
    <WorkspaceGate>
      <CouncilStudio />
    </WorkspaceGate>
  );
}
