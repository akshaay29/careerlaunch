"use client";

import { Inbox, RefreshCw, SlidersHorizontal, Sparkles, Wrench } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";

import { type Feed, type FeedItem, getFeed } from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { ListingCard } from "@/components/listings/listing-card";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { fetchSavedState } from "@/components/tracker/saved-state";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  BELOW_THRESHOLD_LABEL,
  SHOW_BELOW_LABEL,
  feedChanged,
  feedEmptyMessage,
  feedHref,
  feedNotice,
  feedQuery,
  mergeFeedPages,
} from "@/lib/feed";
import { SETTINGS_PREFERENCES_PATH } from "@/lib/preferences";
import { SETTINGS_SKILLS_PATH } from "@/lib/skill-profile";

type Load =
  | { kind: "loading" }
  | {
      kind: "ok";
      state: Feed["state"];
      threshold: number;
      hiddenBelow: boolean;
      items: FeedItem[];
      next: string | null;
    }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchFeed(showBelow: boolean, cursor?: string): Promise<Load> {
  try {
    const { data, response } = await getFeed({ query: feedQuery(showBelow, cursor) });
    if (data) {
      return {
        kind: "ok",
        state: data.state,
        threshold: data.threshold,
        hiddenBelow: data.hidden_below_threshold,
        items: data.items,
        next: data.next_cursor,
      };
    }
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/** "Show below my threshold": one checkbox; its state lives in the `below=1` URL parameter. */
function BelowToggle({ showBelow }: { showBelow: boolean }) {
  const router = useRouter();
  const id = useId();
  return (
    <div className="flex items-center gap-2.5">
      <Checkbox
        id={id}
        checked={showBelow}
        onChange={(e) => router.replace(feedHref(e.target.checked))}
        data-testid="feed-below-toggle"
      />
      <label htmlFor={id} className="cursor-pointer text-sm font-medium">
        {SHOW_BELOW_LABEL}
      </label>
    </div>
  );
}

/** The score badge with "Why this score" and, when it applies, a muted "Below your
 * threshold" label. */
function ScoreBadge({ item }: { item: FeedItem }) {
  return (
    <MatchScoreBadge listingId={item.id} score={item.score}>
      {item.below_threshold ? (
        <span className="text-xs text-muted-foreground italic">{BELOW_THRESHOLD_LABEL}</span>
      ) : null}
    </MatchScoreBadge>
  );
}

/** The neutral finish-setup prompt (no urgency). */
function SetupPrompt({ message }: { message: string }) {
  return (
    <EmptyState
      icon={Wrench}
      title="Finish setting up"
      description={message}
      data-testid="feed-setup-needed"
      action={
        <ul className="flex flex-wrap justify-center gap-2">
          <li>
            <Button asChild variant="outline" size="sm">
              <Link href={SETTINGS_SKILLS_PATH}>
                <Sparkles aria-hidden="true" />
                Skill Profile
              </Link>
            </Button>
          </li>
          <li>
            <Button asChild variant="outline" size="sm">
              <Link href={SETTINGS_PREFERENCES_PATH}>
                <SlidersHorizontal aria-hidden="true" />
                Preferences
              </Link>
            </Button>
          </li>
        </ul>
      }
    />
  );
}

/**
 * My Listings ranked by Match Score, best first. Used by /feed, which remounts it (key) when
 * the toggle changes.
 */
export function FeedView({ showBelow }: { showBelow: boolean }) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // {listing_id: application_id} of the shown Listings the Student has saved.
  const [saved, setSaved] = useState<Record<string, string>>({});
  // retry/loadMore/refresh finish after an await: never set state once unmounted.
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Bumped on every full (first-page) load: a lookup from an older load is dropped.
  const loads = useRef(0);

  /** Looks up which Listings of a loaded page are saved (after the page is shown). A full
   * load (`fresh`) replaces the map; Load more adds to it. */
  function lookupSaved(items: FeedItem[], fresh: boolean) {
    if (fresh) {
      loads.current += 1;
      setSaved({});
    }
    const load = loads.current;
    if (items.length === 0) return;
    void fetchSavedState(items.map((item) => item.id)).then((found) => {
      if (!mounted.current || loads.current !== load) return;
      setSaved((prev) => (fresh ? found : { ...prev, ...found }));
    });
  }

  useEffect(() => {
    let active = true;
    fetchFeed(showBelow).then((next) => {
      if (!active) return;
      setLoad(next);
      if (next.kind === "ok") lookupSaved(next.items, true);
    });
    return () => {
      active = false;
    };
  }, [showBelow]);

  /** Reloads the first page (Try again, Refresh, or a feed that changed under Load more). */
  async function reload() {
    setBusy(true);
    setMessage(null);
    const next = await fetchFeed(showBelow);
    if (!mounted.current) return;
    setBusy(false);
    setLoad(next);
    if (next.kind === "ok") lookupSaved(next.items, true);
  }

  async function loadMore(cursor: string) {
    setBusy(true);
    setMessage(null);
    const next = await fetchFeed(showBelow, cursor);
    if (!mounted.current) return;
    if (next.kind === "ok" && load.kind === "ok" && feedChanged(load, next)) {
      // The feed changed (e.g. scores became ready, or the threshold moved): start over.
      await reload();
      return;
    }
    setBusy(false);
    if (next.kind === "ok") {
      lookupSaved(next.items, false);
      setLoad((prev) =>
        prev.kind === "ok"
          ? { ...next, items: mergeFeedPages(prev.items, next.items) }
          : next,
      );
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more Listings. Try again.");
    }
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your feed…" />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          <p>
            Your session has ended.{" "}
            <LogInAgainLink />
          </p>
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-col items-start gap-3">
          <p role="alert" className="text-destructive">
            Could not load your feed ({load.message}).
          </p>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={reload}>
            {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
            {busy ? "Loading…" : "Try again"}
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  const { state, threshold, hiddenBelow, items, next } = load;
  if (state === "setup_needed") {
    return <SetupPrompt message={feedEmptyMessage(state, hiddenBelow)} />;
  }
  const notice = feedNotice(state);
  return (
    <div className="flex flex-col gap-5" data-testid="feed">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card px-4 py-3 shadow-xs">
        <BelowToggle showBelow={showBelow} />
        <p className="text-sm text-muted-foreground">
          Your threshold:{" "}
          <span className="font-semibold text-foreground tabular-nums">{threshold}</span>
        </p>
      </div>
      {notice ? (
        <Alert variant="info" data-testid="feed-provisional">
          <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
            <p role="status" className="text-foreground">
              {notice}
            </p>
            <Button type="button" variant="outline" size="sm" disabled={busy} onClick={reload}>
              {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
              {busy ? "Refreshing…" : "Refresh"}
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {items.length === 0 ? (
        <EmptyState
          icon={Inbox}
          role="status"
          data-testid="feed-empty"
          description={feedEmptyMessage(state, hiddenBelow)}
        />
      ) : (
        <ul className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {items.map((item) => (
            <li key={item.id} className="min-w-0">
              <ListingCard
                listing={item}
                badge={<ScoreBadge item={item} />}
                applicationId={saved[item.id] ?? null}
              />
            </li>
          ))}
        </ul>
      )}
      {message ? (
        <Alert variant="destructive" className="py-2.5">
          <AlertDescription>
            <p role="alert" className="text-destructive">
              {message}
            </p>
          </AlertDescription>
        </Alert>
      ) : null}
      {next ? (
        <div className="flex justify-center">
          <Button type="button" variant="outline" disabled={busy} onClick={() => loadMore(next)}>
            {busy ? <Spinner /> : null}
            {busy ? "Loading…" : "Load more"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
