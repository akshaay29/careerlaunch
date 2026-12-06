import type { Metadata } from "next";

import { BackLink } from "@/components/app-shell/back-link";
import { AddExternalJobForm } from "@/components/tracker/add-external-job-form";
import { PageHeader } from "@/components/ui/page-header";
import { TRACKER_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Add external job · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login). The job is sent from the browser
// with the Student's token.
export default function AddExternalJobPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={TRACKER_PATH}>My Tracker</BackLink>}
        title="Add external job"
        description="Found a job on a company site or another board? Add it here to track it with the rest. Only you can see it."
      />
      <AddExternalJobForm />
    </div>
  );
}
