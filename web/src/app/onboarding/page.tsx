import type { Metadata } from "next";

import { SignOutButton } from "@/components/auth/sign-out-button";
import { OnboardingConsentStep } from "@/components/consent/onboarding-consent-step";
import { PageHeader } from "@/components/ui/page-header";

export const metadata: Metadata = { title: "Onboarding · CareerLaunch" };

// The proxy sends signed-out visitors to /login. Step 1 is consent (Story 1.4), step 2 the
// Resume (Story 1.5), step 3 the Skill Profile (Story 1.6), step 4 Preferences (Story 1.7),
// step 5 the optional Apify connection.
export default function OnboardingPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow="Getting started"
        title="Welcome to CareerLaunch"
        description="A few quick steps and your ranked feed is ready."
        actions={<SignOutButton />}
      />
      <OnboardingConsentStep />
    </div>
  );
}
