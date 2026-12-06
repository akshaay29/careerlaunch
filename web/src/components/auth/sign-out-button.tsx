"use client";

import { LogOut } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { LOGIN_PATH } from "@/lib/auth-paths";
import { clearStoredDraft } from "@/lib/manual-listing";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

/** The log-out action shared by the button and the app-shell user menu. */
export function useSignOut() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function signOut() {
    setPending(true);
    setError(null);
    let failed = false;
    try {
      // Clears the session cookies; the proxy then treats the browser as signed out.
      const { error } = await getSupabaseBrowserClient().auth.signOut();
      failed = Boolean(error);
    } catch {
      failed = true;
    }
    if (failed) {
      setError("Could not log out. Try again.");
      setPending(false);
      return;
    }
    // Nothing of this Student stays in the tab: no kept draft, and a full page load (not a
    // client-side navigation) so no rendered page or client cache survives.
    clearStoredDraft();
    window.location.replace(LOGIN_PATH);
  }

  return { pending, error, signOut };
}

export function SignOutButton() {
  const { pending, error, signOut } = useSignOut();

  return (
    <div className="flex flex-col items-end gap-1">
      <Button type="button" variant="outline" onClick={signOut} disabled={pending}>
        <LogOut aria-hidden="true" />
        Log out
      </Button>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  );
}
