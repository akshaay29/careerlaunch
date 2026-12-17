"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { DASHBOARD_PATH, LOGIN_PATH, SIGNUP_PATH } from "@/lib/auth-paths";
import { CONNECT_APIFY_TITLE, apifyFeatureHref } from "@/lib/provider-key";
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

/** Top-nav actions: Log in / Sign up, or "Go to my dashboard" for a signed-in visitor (the
 * proxy normally sends them there first). */
export function LandingNavActions() {
  const signedIn = useSignedIn();
  if (signedIn) {
    return (
      <Button asChild size="sm" className="rounded-full px-4">
        <Link href={DASHBOARD_PATH}>
          Go to my dashboard
          <ArrowRight aria-hidden="true" />
        </Link>
      </Button>
    );
  }
  return (
    <div className="flex items-center gap-1.5 sm:gap-2">
      <Button asChild variant="ghost" size="sm" className="rounded-full px-3.5 text-muted-foreground hover:text-foreground">
        <Link href={LOGIN_PATH}>Log in</Link>
      </Button>
      <Button asChild size="sm" className="rounded-full bg-foreground px-4 text-background hover:bg-foreground/90">
        <Link href={SIGNUP_PATH}>Sign up</Link>
      </Button>
    </div>
  );
}

/** Hero calls to action. */
export function LandingHeroActions() {
  const signedIn = useSignedIn();
  return (
    <div className="flex w-full flex-col items-stretch gap-3 sm:w-auto sm:flex-row sm:items-center sm:justify-start">
      {signedIn ? (
        <Button asChild size="lg" className="rounded-full bg-foreground px-6 text-background shadow-sm hover:bg-foreground/90">
          <Link href={DASHBOARD_PATH}>
            Go to my dashboard
            <ArrowRight aria-hidden="true" />
          </Link>
        </Button>
      ) : (
        <>
          <Button asChild size="lg" className="rounded-full bg-foreground px-6 text-background shadow-sm hover:bg-foreground/90">
            <Link href={SIGNUP_PATH}>
              Get started — it&apos;s free
              <ArrowRight aria-hidden="true" />
            </Link>
          </Button>
          <Button
            asChild
            size="lg"
            variant="outline"
            className="rounded-full border-border/80 bg-card/60 px-6 backdrop-blur-md hover:bg-card"
          >
            <Link href={LOGIN_PATH}>Log in</Link>
          </Button>
        </>
      )}
    </div>
  );
}

/** The "Bring your own Apify key" card's link: sign up first, or straight to Connect Apify. */
export function ApifyFeatureLink() {
  const signedIn = useSignedIn();
  return (
    <Link
      href={apifyFeatureHref(signedIn)}
      className="mt-auto inline-flex w-fit items-center gap-1 rounded-sm text-sm font-medium text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/40"
      data-testid="landing-apify-link"
    >
      {signedIn ? CONNECT_APIFY_TITLE : "Sign up to connect Apify"}
      <ArrowRight className="size-3.5" aria-hidden="true" />
    </Link>
  );
}
