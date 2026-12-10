import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { AccountPrivacyPanel } from "@/components/settings/AccountPrivacyPanel";

export default function AccountPrivacyPage() {
  return (
    <WorkspaceGate>
      <AccountPrivacyPanel />
    </WorkspaceGate>
  );
}
