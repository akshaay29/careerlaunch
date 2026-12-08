import type { Metadata } from "next";

import { BackLink } from "@/components/app-shell/back-link";
import { AddedJobsManager } from "@/components/listings/added-jobs-manager";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Jobs you added · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function AddedJobsSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Jobs you added"
        description={
          <>
            Jobs you added from another site that are no longer in your Tracker, expired ones
            too. Only you can see them. Delete the ones you no longer need.
          </>
        }
      />
      <AddedJobsManager />
    </div>
  );
}
