import type { Metadata } from "next";

import { PreferencesEditor } from "@/components/preferences/preferences-editor";
import { BackLink } from "@/components/app-shell/back-link";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Preferences · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function PreferencesSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Preferences"
        description={
          <>
            What you&apos;re looking for, your eligibility details, and how you hear about
            matches. Everything is optional.
          </>
        }
      />
      <PreferencesEditor />
    </div>
  );
}
