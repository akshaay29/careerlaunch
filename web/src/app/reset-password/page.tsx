import type { Metadata } from "next";

import { AuthShell } from "@/components/auth/auth-shell";
import { ResetPasswordForm } from "@/components/auth/reset-password-form";

export const metadata: Metadata = { title: "Choose a new password · CareerLaunch" };

export default function ResetPasswordPage() {
  return (
    <AuthShell title="Choose a new password" description="You will be signed in once it is set.">
      <ResetPasswordForm />
    </AuthShell>
  );
}
