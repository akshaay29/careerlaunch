"use client";

import { ArrowRight, Sparkles } from "lucide-react";
import Link from "next/link";
import { type CSSProperties, useEffect, useState } from "react";

import { type Feed, getFeed, getFeedNewCount } from "@/api";
import { useFeedRefresh } from "@/components/feed/feed-refresh-context";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { SaveListingButton } from "@/components/tracker/save-listing-button";
import { fetchSavedState } from "@/components/tracker/saved-state";
import { Button } from "@/components/ui/button";
import {
  FEED_PATH,
  NEW_JOBS_HREF,
  TOP_MATCHES_LIMIT,
  newJobsText,
  topMatchesEmptyMessage,
  topMatchesFeedHref,
  topMatchesNotice,
} from "@/lib/dashboard";
import { SourceBadge } from "@/components/listings/listing-attribution";
import { LevelBadges } from "@/components/listings/listing-card";
import { listingPath } from "@/lib/listings";
import { enterDelayStyle, staggerDelay } from "@/lib/motion";
import { MatchScoreRing } from "@/components/visuals/match-score-ring";

import { CardProblem, CardSkeleton, DashboardCard, loadFrom, useCardLoad } from "./dashboard-card";

const fetchTop = () =>
  loadFrom<Feed>(() => getFeed({ query: { limit: TOP_MATCHES_LIMIT } }));

/** spec-fresher-polish: how many feed jobs are new since my last visit (null: unknown or
 * none to say). Read again when the feed-refresh token moves. */
function useNewSinceVisit(token: number): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    let active = true;
    getFeedNewCount()
      .then(({ data }) => {
        if (active) setCount(data && data.since !== null ? data.count : null);
      })
      .catch(() => {
        if (active) setCount(null);
      });
    return () => {
      active = false;
    };
  }, [token]);
  return count;
}

/** Which of the shown Listings are saved (so Save shows "Saved · Open"); `{}` on failure. */
function useSaved(ids: string[] | null): Record<string, string> | null {
  const key = ids?.join(",") ?? null;
  const [saved, setSaved] = useState<{ key: string; byId: Record<string, string> } | null>(null);
  useEffect(() => {
    if (key === null) return;
    let active = true;
    void fetchSavedState(key ? key.split(",") : []).then((byId) => {
      if (active) setSaved({ key, byId });
    });
    return () => {
      active = false;
    };
  }, [key]);
  return saved !== null && saved.key === key ? saved.byId : null;
}

/** The best 5 Listings of the feed (default sort) with score, Save and "Open feed". Reloads
 * when Refresh now collected new Listings (the dashboard's feed-refresh token). */
export function TopMatchesCard() {
  const { token } = useFeedRefresh();
  const { load, reload, reloading } = useCardLoad(fetchTop, token);
  const items = load.kind === "ok" ? load.data.items.slice(0, TOP_MATCHES_LIMIT) : null;
  const saved = useSaved(items ? items.map((i) => i.id) : null);

  const notice = load.kind === "ok" ? topMatchesNotice(load.data) : null;
  const fresh = useNewSinceVisit(token);

  let body;
  if (load.kind === "loading") body = <CardSkeleton label="Loading your top matches…" rows={5} />;
  else if (load.kind !== "ok") {
    body = <CardProblem load={load} what="your top matches" onRetry={reload} busy={reloading} />;
  } else if (items === null || items.length === 0) {
    body = (
      <div className="flex animate-fade flex-col items-start gap-3" data-testid="dashboard-matches-empty">
        <p className="text-sm text-muted-foreground">{topMatchesEmptyMessage(load.data)}</p>
        <Button asChild variant="outline" size="sm">
          <Link href={topMatchesFeedHref(load.data)}>
            Open feed
            <ArrowRight aria-hidden="true" />
          </Link>
        </Button>
      </div>
    );
  } else {
    const topItem = items[0];
    body = (
      <div className="flex flex-col gap-3">
        {typeof topItem?.score === "number" ? (
          <div className="flex items-center gap-3.5 rounded-xl border border-border/70 bg-background/45 p-3">
            <MatchScoreRing score={topItem.score} size={52} strokeWidth={4.5} />
            <div className="flex min-w-0 flex-col gap-0.5">
              <span className="text-[11px] font-medium tracking-wide uppercase text-muted-foreground">
                Strongest fit
              </span>
              <Link
                href={listingPath(topItem.id)}
                className="truncate text-sm font-semibold tracking-tight underline-offset-4 hover:text-primary hover:underline"
              >
                {topItem.title}
              </Link>
              {topItem.company ? (
                <span className="truncate text-xs text-muted-foreground">{topItem.company}</span>
              ) : null}
            </div>
          </div>
        ) : null}
        <ul className="-my-1 flex flex-col divide-y">
        {items.map((item, index) => (
          <li
            key={item.id}
            className="flex animate-enter items-start justify-between gap-3 py-3"
            style={enterDelayStyle(staggerDelay(index)) as CSSProperties}
          >
            <div className="flex min-w-0 flex-col gap-1">
              <Link
                href={listingPath(item.id)}
                className="font-medium break-words underline-offset-4 hover:text-primary hover:underline"
              >
                {item.title}
              </Link>
              <p className="text-sm text-muted-foreground break-words">
                {[item.company, item.location].filter(Boolean).join(" · ")}
              </p>
              <SourceBadge
                listing={item}
                className="text-xs text-muted-foreground"
                testId="top-match-source"
              />
              <LevelBadges listing={item} compact />
              <div>
                {saved === null ? (
                  <SaveListingButton key="pending" listingId={item.id} />
                ) : (
                  <SaveListingButton
                    key={saved[item.id] ?? "unsaved"}
                    listingId={item.id}
                    applicationId={saved[item.id] ?? null}
                  />
                )}
              </div>
            </div>
            <MatchScoreBadge listingId={item.id} score={item.score} />
          </li>
        ))}
        </ul>
      </div>
    );
  }

  return (
    <DashboardCard
      title="Top matches"
      icon={Sparkles}
      testId="dashboard-matches"
      action={
        <Button asChild variant="ghost" size="sm">
          <Link href={FEED_PATH} data-testid="dashboard-open-feed" data-tour="top-matches">
            Open feed
            <ArrowRight aria-hidden="true" />
          </Link>
        </Button>
      }
    >
      {notice ? (
        <p role="status" className="text-sm text-muted-foreground" data-testid="dashboard-matches-notice">
          {notice}
        </p>
      ) : null}
      {fresh !== null && fresh > 0 ? (
        <Link
          href={NEW_JOBS_HREF}
          className="inline-flex items-center gap-1.5 self-start text-sm font-medium text-primary underline-offset-4 hover:underline"
          data-testid="dashboard-new-since-visit"
        >
          <Sparkles className="size-4" aria-hidden="true" />
          {newJobsText(fresh, "visit")}
        </Link>
      ) : null}
      {body}
    </DashboardCard>
  );
}
