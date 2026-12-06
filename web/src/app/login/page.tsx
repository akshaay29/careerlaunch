import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthForm } from "@/components/auth/auth-form";
import { AuthFormFallback, AuthShell } from "@/components/auth/auth-shell";

export const metadata: Metadata = { title: "Log in · CareerLaunch" };

export default function LoginPage() {
  return (
    <AuthShell title="Log in to CareerLaunch" description="Welcome back. Pick up where you left off.">
      {/* AuthForm reads ?next= (request data), so it streams in behind a boundary. */}
      <Suspense fallback={<AuthFormFallback />}>
        <AuthForm mode="login" />
      </Suspense>
    </AuthShell>
  );
}
