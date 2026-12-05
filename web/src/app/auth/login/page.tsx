import { LoginForm } from "@/features/auth/auth-forms";

export default function LoginPage() {
  return (
    <div className="py-4">
      <h1 className="sr-only">Sign In</h1>
      <LoginForm />
    </div>
  );
}
