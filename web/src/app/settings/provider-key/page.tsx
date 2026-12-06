import type { Metadata } from "next";
import { ExternalLink } from "lucide-react";

import { BackLink } from "@/components/app-shell/back-link";
import { ProviderKeyPanel } from "@/components/provider-key/provider-key-panel";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_PATH } from "@/lib/auth-paths";
import { APIFY_CONSOLE_URL, APIFY_TOKENS_URL } from "@/lib/provider-key";

export const metadata: Metadata = { title: "Provider Key · CareerLaunch" };

const linkClass =
  "inline-flex items-center gap-0.5 font-medium text-primary underline underline-offset-4";

function Step({ n, children }: { n: number; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <span
        className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground"
        aria-hidden="true"
      >
        {n}
      </span>
      <div className="pt-0.5">{children}</div>
    </li>
  );
}

// Protected by the proxy (signed-out visitors go to /login).
export default function ProviderKeySettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <PageHeader
        eyebrow={<BackLink href={SETTINGS_PATH}>Back</BackLink>}
        title="Provider Key"
        description="CareerLaunch collects fresh LinkedIn Listings for you through your own Apify account, so the runs are billed to that account. Your token is checked with Apify, stored encrypted, and never shown again. You can browse the shared pool without one."
      />
      <Card data-testid="provider-key-steps">
        <CardHeader>
          <CardTitle>Set it up in three steps</CardTitle>
          <CardDescription>Apify&apos;s free plan includes USD 5 of credit each month.</CardDescription>
        </CardHeader>
        <CardContent>
          {/* A real ordered list, numbered visually by <Step>. */}
          <ol className="flex flex-col gap-4 text-sm">
            <Step n={1}>
              Create a free Apify account at{" "}
              <a
                className={linkClass}
                href={APIFY_CONSOLE_URL}
                target="_blank"
                rel="noopener noreferrer"
              >
                the Apify console
                <ExternalLink className="size-3" aria-hidden="true" />
              </a>
              .
            </Step>
            <Step n={2}>
              In{" "}
              <a
                className={linkClass}
                href={APIFY_TOKENS_URL}
                target="_blank"
                rel="noopener noreferrer"
              >
                Settings › API &amp; Integrations
                <ExternalLink className="size-3" aria-hidden="true" />
              </a>
              , create a scoped token: give it the Run permission on the approved actors only,
              choose restricted access, and set an expiry date.
            </Step>
            <Step n={3}>Paste the token below and save it.</Step>
          </ol>
        </CardContent>
      </Card>
      <ProviderKeyPanel />
    </div>
  );
}
