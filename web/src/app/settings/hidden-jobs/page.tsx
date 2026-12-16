import type { Metadata } from "next";

import { BackLink } from "@/components/app-shell/back-link";
import { HiddenJobsManager } from "@/components/listings/hidden-jobs-manager";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Hidden jobs · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function HiddenJobsSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Hidden jobs"
        description={
          <>
            Jobs you marked “Not interested”. They stay out of your feed, its counts and your
            top matches. Unhide one to see it again.
          </>
        }
      />
      <HiddenJobsManager />
    </div>
  );
}
