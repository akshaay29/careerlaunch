"use client";

import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";

import type { RefreshStatus } from "@/api";
import { RefreshButton } from "@/components/feed/refresh-button";
import { Skeleton } from "@/components/ui/skeleton";
import { COUNTDOWN_TICK_MS } from "@/lib/refresh";
import { refreshLines } from "@/lib/dashboard";

import { DashboardCard } from "./dashboard-card";

/**
 * "Fresh jobs": the feed's Refresh now button and status line, plus the last run (when, how it
 * ended) and when the next one may start. A successful run reloads Top matches (the shared
 * feed-refresh token). The button's own line explains a status read that failed.
 */
export function RefreshCard() {
  // undefined: not read yet; null: reads stopped (the button's line says why).
  const [status, setStatus] = useState<RefreshStatus | null | undefined>(undefined);
  const [now, setNow] = useState(0);

  // "2 h ago" and the countdown move on while the page stays open.
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), COUNTDOWN_TICK_MS);
    return () => window.clearInterval(id);
  }, []);

  function onStatus(next: RefreshStatus | null) {
    setStatus(next);
    setNow(Date.now());
  }

  const lines = status ? refreshLines(status, now) : null;
  return (
    <DashboardCard title="Fresh jobs" icon={RefreshCw} testId="dashboard-refresh">
      <p className="text-sm text-muted-foreground">
        Collect new LinkedIn Listings for your Preferences on your own Apify account.
      </p>
      {status === undefined ? (
        <div role="status" className="flex flex-col gap-2" data-card-loading="">
          <p className="sr-only">Checking the last collection…</p>
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-4 w-1/2" />
        </div>
      ) : lines ? (
        <dl className="grid animate-fade grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm" data-testid="dashboard-refresh-lines">
          <dt className="text-muted-foreground">Last run</dt>
          <dd>{lines.lastRun}</dd>
          {lines.result ? (
            <>
              <dt className="text-muted-foreground">Result</dt>
              <dd>{lines.result}</dd>
            </>
          ) : null}
          <dt className="text-muted-foreground">Next</dt>
          <dd>{lines.next}</dd>
        </dl>
      ) : null}
      <div className="mt-auto">
        <RefreshButton onStatus={onStatus} />
      </div>
    </DashboardCard>
  );
}
