"use client";

import { RefreshCw, Sparkles } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { type RefreshStatus, getFeedNewCount } from "@/api";
import { useFeedRefresh } from "@/components/feed/feed-refresh-context";
import { RefreshButton } from "@/components/feed/refresh-button";
import { Skeleton } from "@/components/ui/skeleton";
import { COUNTDOWN_TICK_MS } from "@/lib/refresh";
import {
  FEED_PATH,
  NEW_COUNT_POLL_MS,
  newJobsText,
  refreshLines,
  shouldPollNewCount,
} from "@/lib/dashboard";

/**
 * spec-fresher-polish: "N new jobs from this refresh" once a refresh followed here succeeds
 * (the feed-refresh token moves): the feed's cards first collected or first scored after the
 * run started. While the scores are still being computed the count is read again every 5 s,
 * for about a minute.
 */
function useRefreshNewCount(status: RefreshStatus | null | undefined): number | null {
  const { token } = useFeedRefresh();
  const [count, setCount] = useState<{ token: number; value: number } | null>(null);
  const since = status?.state === "succeeded" ? (status.started_at ?? null) : null;
  const sinceRef = useRef(since);
  useEffect(() => {
    sinceRef.current = since;
  }, [since]);
  useEffect(() => {
    if (token === 0) return;
    let active = true;
    let timer: number | null = null;
    let polls = 0;
    async function read() {
      const at = sinceRef.current;
      if (!active || !at) return;
      try {
        const { data } = await getFeedNewCount({ query: { since: at } });
        if (!active || !data) return;
        setCount({ token, value: data.count });
        polls += 1;
        if (shouldPollNewCount(data.scoring, polls)) {
          timer = window.setTimeout(() => void read(), NEW_COUNT_POLL_MS);
        }
      } catch {
        // No count line: the Result row still says how many Listings came in.
      }
    }
    // The status that says "succeeded" lands with the token; read once it is applied.
    timer = window.setTimeout(() => void read(), 0);
    return () => {
      active = false;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [token]);
  return count !== null && count.token === token ? count.value : null;
}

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
  const fresh = useRefreshNewCount(status);
  return (
    <DashboardCard title="Fresh jobs" icon={RefreshCw} testId="dashboard-refresh">
      <p className="text-sm text-muted-foreground">
        Collect new Listings from LinkedIn and every other source you have turned on, for your Preferences, on your own Apify account.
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
      {fresh !== null ? (
        <p role="status" className="flex items-center gap-1.5 text-sm font-medium" data-testid="dashboard-refresh-new">
          <Sparkles className="size-4 text-primary" aria-hidden="true" />
          <Link href={`${FEED_PATH}?sort=newest`} className="underline-offset-4 hover:underline">
            {newJobsText(fresh, "refresh")}
          </Link>
        </p>
      ) : null}
      <div className="mt-auto">
        {/* The "Next" row says when the next refresh may start: the button does not repeat it. */}
        <RefreshButton onStatus={onStatus} hideCooldown />
      </div>
    </DashboardCard>
  );
}
