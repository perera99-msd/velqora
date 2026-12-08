import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { VoiceStudio } from "@/components/studios/VoiceStudio";

export default function VoiceStudioPage() {
  return (
    <WorkspaceGate>
      <VoiceStudio />
    </WorkspaceGate>
  );
}
