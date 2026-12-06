import type { Metadata } from "next";

import { DocumentManager } from "@/components/documents/document-manager";
import { BackLink } from "@/components/app-shell/back-link";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Documents · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function DocumentSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Documents"
        description={
          <>
            Keep your other application files here, such as cover letters, transcripts and
            certificates. Only you can see and download your Documents.
          </>
        }
      />
      <DocumentManager />
    </div>
  );
}
