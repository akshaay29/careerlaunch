import type { Metadata } from "next";

import { ResumeManager } from "@/components/resumes/resume-manager";
import { BackLink } from "@/components/app-shell/back-link";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Resumes · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function ResumeSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Resumes"
        description={
          <>
            Upload new versions, choose which one is active, download or delete them. Only you can
            see your Resumes.
          </>
        }
      />
      <ResumeManager />
    </div>
  );
}
