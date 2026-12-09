import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { DataAnalystStudio } from "@/components/studios/DataAnalystStudio";

export default function DataAnalystStudioPage() {
  return (
    <WorkspaceGate>
      <DataAnalystStudio />
    </WorkspaceGate>
  );
}
