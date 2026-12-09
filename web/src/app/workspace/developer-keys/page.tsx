import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { VirtualKeysManager } from "@/components/settings/VirtualKeysManager";

export default function DeveloperKeysPage() {
  return <WorkspaceGate><VirtualKeysManager /></WorkspaceGate>;
}
