import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { AdminControlsPanel } from "@/components/ops/AdminControlsPanel";

export default function AdminControlsPage() {
  return (
    <WorkspaceGate>
      <AdminControlsPanel />
    </WorkspaceGate>
  );
}
