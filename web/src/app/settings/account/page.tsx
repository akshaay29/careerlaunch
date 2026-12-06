import type { Metadata } from "next";

import { DeleteAccount } from "@/components/account/delete-account";
import { BackLink } from "@/components/app-shell/back-link";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Account · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function AccountSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Account"
        description="Your sign-in and everything stored for you."
      />
      <DeleteAccount />
    </div>
  );
}
