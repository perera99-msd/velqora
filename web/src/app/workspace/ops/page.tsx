import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { OpsTelemetryDashboard } from "@/components/ops/OpsTelemetryDashboard";

export default function OpsPage() {
  return <WorkspaceGate><OpsTelemetryDashboard /></WorkspaceGate>;
}
