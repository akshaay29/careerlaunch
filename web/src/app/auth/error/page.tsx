import type { Metadata } from "next";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";

import { AuthShell } from "@/components/auth/auth-shell";
import { ResendConfirmation } from "@/components/auth/resend-confirmation";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { LOGIN_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Sign-in link problem · CareerLaunch" };

export default function AuthErrorPage() {
  return (
    <AuthShell title="This link is invalid or has expired">
      <Alert variant="warning">
        <AlertDescription>
          Confirmation and sign-in links work once and expire after a while. Send yourself a new
          confirmation email, or log in if you already confirmed.
        </AlertDescription>
      </Alert>
      <ResendConfirmation />
      <Button asChild variant="ghost" className="self-start">
        <Link href={LOGIN_PATH}>
          <ArrowLeft aria-hidden="true" />
          Back to log in
        </Link>
      </Button>
    </AuthShell>
  );
}
