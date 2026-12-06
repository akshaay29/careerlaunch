import type { Metadata } from "next";
import { Suspense } from "react";

import { BackLink } from "@/components/app-shell/back-link";
import { ConsentPanel } from "@/components/consent/consent-panel";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { SETTINGS_PATH } from "@/lib/auth-paths";
import { consentReturnTarget } from "@/lib/consent";

export const metadata: Metadata = { title: "Consent settings · CareerLaunch" };

// `?next=` (a safe local path only, e.g. /settings/provider-key) is where the Student returns
// after agreeing to `?purpose=` (e.g. provider_runs); both are required. The search params are read inside <Suspense> so the page shell can still be
// prerendered.
async function ConsentFromSearchParams({
  searchParams,
}: {
  searchParams: PageProps<"/settings/consent">["searchParams"];
}) {
  const { next, purpose } = await searchParams;
  const returnTo = consentReturnTarget(
    typeof next === "string" ? next : null,
    typeof purpose === "string" ? purpose : null,
  );
  return (
    <>
      {returnTo ? (
        <Alert variant="info" data-testid="consent-return-note">
          <AlertDescription className="text-foreground">
            After you agree to this purpose, you will go back to where you were.
          </AlertDescription>
        </Alert>
      ) : null}
      <ConsentPanel allowWithdraw returnTo={returnTo} />
    </>
  );
}

// Protected by the proxy (signed-out visitors go to /login).
export default function ConsentSettingsPage(props: PageProps<"/settings/consent">) {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Consent"
        description="Agree to or withdraw each consent at any time. Withdrawing stops the work that depends on it."
      />
      <Suspense fallback={<SkeletonList label="Loading consent options…" count={2} />}>
        <ConsentFromSearchParams searchParams={props.searchParams} />
      </Suspense>
    </div>
  );
}
