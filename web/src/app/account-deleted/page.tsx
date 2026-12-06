import type { Metadata } from "next";
import Link from "next/link";

import { AuthShell } from "@/components/auth/auth-shell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { SIGNUP_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Account deleted · CareerLaunch" };

// Public (not under a protected prefix): the user was signed out when the account was deleted.
export default function AccountDeletedPage() {
  return (
    <AuthShell title="Your account has been deleted">
      <Alert variant="success">
        <AlertDescription>
          Your account and its data have been deleted, and you have been signed out. Stored files
          and your sign-in are usually removed within minutes. If that fails, we retry
          automatically every day until they are gone.
        </AlertDescription>
      </Alert>
      <Button asChild variant="outline" className="w-full">
        <Link href={SIGNUP_PATH}>Create a new account</Link>
      </Button>
    </AuthShell>
  );
}
