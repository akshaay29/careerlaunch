import type { Metadata } from "next";

import { SkillProfileEditor } from "@/components/skills/skill-profile-editor";
import { BackLink } from "@/components/app-shell/back-link";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";

export const metadata: Metadata = { title: "Skills · CareerLaunch" };

// Protected by the proxy (signed-out visitors go to /login).
export default function SkillSettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Skills"
        description={
          <>
            Your Skill Profile is read from your active Resume. Your changes are kept when you
            upload a new Resume, until you choose &ldquo;Reset to extracted&rdquo;.
          </>
        }
      />
      <SkillProfileEditor />
    </div>
  );
}
