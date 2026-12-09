import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { QuotaDashboard } from "@/components/settings/QuotaDashboard";

export default function QuotaPage() {
  return <WorkspaceGate><QuotaDashboard /></WorkspaceGate>;
}
