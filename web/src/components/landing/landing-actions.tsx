"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { FEED_PATH, LOGIN_PATH, SIGNUP_PATH } from "@/lib/auth-paths";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

/** Whether the browser holds a session (display only; protected pages are checked by the proxy). */
function useSignedIn(): boolean {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => {
    let active = true;
    try {
      getSupabaseBrowserClient()
        .auth.getSession()
        .then(({ data }) => {
          if (active) setSignedIn(Boolean(data.session));
        })
        .catch(() => {});
    } catch {
      // No Supabase env: treat as signed out.
    }
    return () => {
      active = false;
    };
  }, []);
  return signedIn;
}

/** Top-nav actions: Log in / Sign up, or "Open my feed" for a signed-in visitor. */
export function LandingNavActions() {
  const signedIn = useSignedIn();
  if (signedIn) {
    return (
      <Button asChild size="sm">
        <Link href={FEED_PATH}>
          Open my feed
          <ArrowRight aria-hidden="true" />
        </Link>
      </Button>
    );
  }
  return (
    <div className="flex items-center gap-1 sm:gap-2">
      <Button asChild variant="ghost" size="sm">
        <Link href={LOGIN_PATH}>Log in</Link>
      </Button>
      <Button asChild size="sm">
        <Link href={SIGNUP_PATH}>Sign up</Link>
      </Button>
    </div>
  );
}

/** Hero calls to action. */
export function LandingHeroActions() {
  const signedIn = useSignedIn();
  return (
    <div className="flex w-full flex-col items-stretch gap-3 sm:w-auto sm:flex-row sm:items-center sm:justify-center">
      {signedIn ? (
        <Button asChild size="lg">
          <Link href={FEED_PATH}>
            Open my feed
            <ArrowRight aria-hidden="true" />
          </Link>
        </Button>
      ) : (
        <>
          <Button asChild size="lg">
            <Link href={SIGNUP_PATH}>
              Get started — it&apos;s free
              <ArrowRight aria-hidden="true" />
            </Link>
          </Button>
          <Button asChild size="lg" variant="outline">
            <Link href={LOGIN_PATH}>Log in</Link>
          </Button>
        </>
      )}
    </div>
  );
}
