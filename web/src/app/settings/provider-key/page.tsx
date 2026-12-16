import type { Metadata } from "next";

import { BackLink } from "@/components/app-shell/back-link";
import { ProviderKeyPanel } from "@/components/provider-key/provider-key-panel";
import { ProviderKeySteps } from "@/components/provider-key/provider-key-steps";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";
import { CONNECT_APIFY_TITLE } from "@/lib/provider-key";

export const metadata: Metadata = { title: `${CONNECT_APIFY_TITLE} · CareerLaunch` };

// Protected by the proxy (signed-out visitors go to /login). The route keeps its API name
// (provider key); the page is called "Connect Apify".
export default function ProviderKeySettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title={CONNECT_APIFY_TITLE}
        description="CareerLaunch collects fresh LinkedIn Listings for you through your own Apify account, so the runs are billed to that account. You can add up to five keys, each with its own monthly cap; a run uses the first key with enough budget left. Each token is checked with Apify, stored encrypted, and never shown again. You can browse the shared pool without one."
      />
      <ProviderKeySteps headingLevel="h2" />
      <ProviderKeyPanel />
    </div>
  );
}
