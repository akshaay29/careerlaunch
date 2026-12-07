import type { Metadata } from "next";
import { Suspense } from "react";

import { SignOutButton } from "@/components/auth/sign-out-button";
import { OnboardingConsentStep } from "@/components/consent/onboarding-consent-step";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { ONBOARDING_STEP_PARAM, opensAtApifyStep } from "@/lib/provider-key";

export const metadata: Metadata = { title: "Onboarding · CareerLaunch" };

// `?step=apify` (e.g. back from the consent page) opens the Apify step. Read inside
// <Suspense> so the page shell can still be prerendered.
async function OnboardingFromSearchParams({
  searchParams,
}: {
  searchParams: PageProps<"/onboarding">["searchParams"];
}) {
  const params = await searchParams;
  return <OnboardingConsentStep startAtApify={opensAtApifyStep(params[ONBOARDING_STEP_PARAM])} />;
}

// The proxy sends signed-out visitors to /login. Step 1 is consent (Story 1.4), step 2 the
// Resume (Story 1.5), step 3 the Skill Profile (Story 1.6), step 4 Preferences (Story 1.7),
// step 5 the optional Apify connection.
export default function OnboardingPage(props: PageProps<"/onboarding">) {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow="Getting started"
        title="Welcome to CareerLaunch"
        description="A few quick steps and your ranked feed is ready."
        actions={<SignOutButton />}
      />
      <Suspense fallback={<SkeletonList label="Loading…" count={1} />}>
        <OnboardingFromSearchParams searchParams={props.searchParams} />
      </Suspense>
    </div>
  );
}
