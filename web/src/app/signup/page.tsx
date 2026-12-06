import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthForm } from "@/components/auth/auth-form";
import { AuthFormFallback, AuthShell } from "@/components/auth/auth-shell";

export const metadata: Metadata = { title: "Sign up · CareerLaunch" };

export default function SignupPage() {
  return (
    <AuthShell
      title="Create your CareerLaunch account"
      description="Get a feed of internships and jobs ranked for your skills. It's free."
    >
      <Suspense fallback={<AuthFormFallback />}>
        <AuthForm mode="signup" />
      </Suspense>
    </AuthShell>
  );
}
