import type { Metadata } from "next";

import { BackLink } from "@/components/app-shell/back-link";
import { PersonalSourcesManager } from "@/components/listings/personal-sources-manager";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Job sources · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function JobSourcesSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Job sources"
        description={
          <>
            Add Naukri, Wellfound, Indeed or Unstop to your own job search. Each is off until you turn
            it on; we link out to the original posting.
          </>
        }
      />
      <PersonalSourcesManager />
    </div>
  );
}
