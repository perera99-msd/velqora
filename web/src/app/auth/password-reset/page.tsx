import { PasswordResetForms } from "@/features/auth/auth-forms";

export default function PasswordResetPage() {
  return (
    <div className="py-4">
      <h1 className="sr-only">Password Reset</h1>
      <PasswordResetForms />
    </div>
  );
}
