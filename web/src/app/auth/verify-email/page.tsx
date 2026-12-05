import { VerifyEmailForm } from "@/features/auth/auth-forms";

export default function VerifyEmailPage() {
  return (
    <div className="py-4">
      <h1 className="sr-only">Verify Email</h1>
      <VerifyEmailForm />
    </div>
  );
}
