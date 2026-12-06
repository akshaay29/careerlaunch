"use client";

import { Inbox, RefreshCw, Search, SearchX, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import {
  type ListingOut,
  type MatchScoreItem,
  getMatchScores,
  listListings,
  searchListings,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { fetchSavedState } from "@/components/tracker/saved-state";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { matchScoreIds, mergeScores } from "@/lib/breakdown";
import {
  LISTINGS_EMPTY_MESSAGE,
  SEARCH_PAGE_SIZE,
  checkSearchQuery,
  mergeListingPages,
  resultCountMessage,
  searchEmptyMessage,
  searchHref,
} from "@/lib/listings";

import { ListingCard } from "./listing-card";

const PAGE_SIZE = 20;

/** Where the next page starts: a browse cursor, or a search offset. */
type Next = { cursor: string } | { offset: number } | null;

type Load =
  | { kind: "loading" }
  | { kind: "ok"; items: ListingOut[]; next: Next }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchBrowse(cursor?: string): Promise<Load> {
  try {
    const { data, response } = await listListings({
      query: cursor ? { limit: PAGE_SIZE, cursor } : { limit: PAGE_SIZE },
    });
    if (data) {
      return {
        kind: "ok",
        items: data.items,
        next: data.next_cursor ? { cursor: data.next_cursor } : null,
      };
    }
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

async function fetchSearch(q: string, offset: number): Promise<Load> {
  try {
    const { data, response } = await searchListings({
      query: { q, limit: SEARCH_PAGE_SIZE, offset },
    });
    if (data) {
      const next = data.next_offset == null ? null : { offset: data.next_offset };
      return { kind: "ok", items: data.items, next };
    }
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/** The Student's Match Scores of one search results page (one batch call). Optional: on any
 * failure there are simply no badges. */
async function fetchScores(items: ListingOut[]): Promise<MatchScoreItem[]> {
  const ids = matchScoreIds(items.map((item) => item.id));
  if (ids.length === 0) return [];
  try {
    const { data } = await getMatchScores({ query: { ids } });
    return data?.items ?? [];
  } catch {
    return [];
  }
}

function fetchPage(query: string, next?: Next): Promise<Load> {
  if (query) return fetchSearch(query, next && "offset" in next ? next.offset : 0);
  return fetchBrowse(next && "cursor" in next ? next.cursor : undefined);
}

/**
 * The search box: a label, the input, Search and Clear. Submitting puts the query in the `q`
 * URL parameter (so a search can be shared and reloaded); Clear returns to browsing.
 */
function SearchForm({ query }: { query: string }) {
  const router = useRouter();
  const inputId = useId();
  const errorId = useId();
  const [text, setText] = useState(query);
  const [error, setError] = useState<string | null>(null);

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (text.trim() === "") {
      setError(null);
      if (query) router.push(searchHref(""));
      return;
    }
    const checked = checkSearchQuery(text);
    if (!checked.ok) {
      setError(checked.message);
      return;
    }
    setError(null);
    router.push(searchHref(checked.query));
  }

  function onClear() {
    setText("");
    setError(null);
    if (query) router.push(searchHref(""));
  }

  return (
    <form
      role="search"
      onSubmit={onSubmit}
      className="flex flex-col gap-2 rounded-xl border bg-card p-4 shadow-xs"
      data-testid="listing-search"
    >
      <label htmlFor={inputId} className="text-sm font-medium">
        Search Listings
      </label>
      <div className="flex flex-wrap gap-2">
        <div className="relative min-w-0 flex-1 basis-48">
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            id={inputId}
            type="search"
            name="q"
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            placeholder="e.g. backend intern"
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? errorId : undefined}
            className="pl-9"
          />
        </div>
        <Button type="submit">Search</Button>
        <Button type="button" variant="ghost" onClick={onClear} disabled={!text && !query}>
          <X aria-hidden="true" />
          Clear
        </Button>
      </div>
      {error ? (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </form>
  );
}

/**
 * The shared Listing pool: newest first, or, with a search query (the `q` URL parameter), the
 * best matches first. "Load more" in both. Used by /listings, which remounts it (key) when the
 * query changes.
 */
export function ListingBrowser({ query = "" }: { query?: string }) {
  const checked = query ? checkSearchQuery(query) : null;
  const usable = checked === null || checked.ok;
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // Search results only: Match Scores by Listing id (browsing shows none).
  // Scores belong to the query they were fetched for: another query's scores are never shown.
  const [scores, setScores] = useState<{ query: string; byId: Record<string, number> }>({
    query,
    byId: {},
  });
  const shownScores = scores.query === query ? scores.byId : {};
  // {listing_id: application_id} of the shown Listings the Student has saved.
  const [saved, setSaved] = useState<Record<string, string>>({});
  // Bumped on every full (first-page) load: a saved-state lookup from an older load is dropped.
  const loads = useRef(0);
  // The query being shown (null once unmounted): a response for any other query is dropped.
  const current = useRef<string | null>(query);

  useEffect(() => {
    current.current = query;
    return () => {
      current.current = null;
    };
  }, [query]);

  /** After a page is shown: its saved state, and its scores (search results only). A full
   * load (`fresh`: first page, retry) replaces the saved-state map; Load more adds to it. */
  function scorePage(forQuery: string, items: ListingOut[], fresh: boolean) {
    if (fresh) {
      loads.current += 1;
      setSaved({});
    }
    const load = loads.current;
    if (items.length > 0) {
      void fetchSavedState(items.map((item) => item.id)).then((found) => {
        if (current.current !== forQuery || loads.current !== load) return;
        setSaved((prev) => (fresh ? found : { ...prev, ...found }));
      });
    }
    if (!forQuery) return;
    void fetchScores(items).then((found) => {
      if (current.current !== forQuery) return;
      setScores((prev) => ({
        query: forQuery,
        byId: mergeScores(prev.query === forQuery ? prev.byId : {}, found),
      }));
    });
  }

  useEffect(() => {
    if (!usable) return;
    let active = true;
    const forQuery = query;
    fetchPage(forQuery).then((next) => {
      if (!active) return;
      setLoad(next);
      if (next.kind === "ok") scorePage(forQuery, next.items, true);
    });
    return () => {
      active = false;
    };
  }, [query, usable]);

  async function retry() {
    const forQuery = query;
    setBusy(true);
    const next = await fetchPage(forQuery);
    if (current.current !== forQuery) return;
    setBusy(false);
    setLoad(next);
    if (next.kind === "ok") scorePage(forQuery, next.items, true);
  }

  async function loadMore(from: Next) {
    const forQuery = query;
    setBusy(true);
    setMessage(null);
    const next = await fetchPage(forQuery, from);
    if (current.current !== forQuery) return;
    setBusy(false);
    if (next.kind === "ok") {
      scorePage(forQuery, next.items, false);
      setLoad((prev) =>
        prev.kind === "ok"
          ? { kind: "ok", items: mergeListingPages(prev.items, next.items), next: next.next }
          : next,
      );
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more Listings. Try again.");
    }
  }

  const form = <SearchForm query={query} />;

  if (checked && !checked.ok) {
    return (
      <div className="flex flex-col gap-4">
        {form}
        <Alert variant="destructive">
          <AlertDescription>
            <p role="alert" className="text-destructive" data-testid="search-invalid">
              {checked.message}
            </p>
          </AlertDescription>
        </Alert>
      </div>
    );
  }
  if (load.kind === "loading") {
    return (
      <div className="flex flex-col gap-4">
        {form}
        <SkeletonList label={query ? "Searching…" : "Loading Listings…"} />
      </div>
    );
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
      <div className="flex flex-col gap-4">
        {form}
        <Alert variant="destructive">
          <AlertDescription className="flex flex-col items-start gap-3">
            <p role="alert" className="text-destructive">
              Could not load Listings ({load.message}).
            </p>
            <Button type="button" variant="outline" size="sm" disabled={busy} onClick={retry}>
              {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
              {busy ? "Loading…" : "Try again"}
            </Button>
          </AlertDescription>
        </Alert>
      </div>
    );
  }

  const { items, next } = load;
  if (items.length === 0) {
    return (
      <div className="flex flex-col gap-4">
        {form}
        <EmptyState
          icon={query ? SearchX : Inbox}
          role="status"
          className="break-words"
          data-testid="listings-empty"
          description={query ? searchEmptyMessage(query) : LISTINGS_EMPTY_MESSAGE}
        />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4" data-testid="listing-browser">
      {form}
      {query ? (
        <p role="status" className="sr-only">
          {resultCountMessage(items.length, next !== null)}
        </p>
      ) : null}
      <ul className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {items.map((listing) => (
          <li key={listing.id} className="min-w-0">
            <ListingCard
              listing={listing}
              applicationId={saved[listing.id] ?? null}
              badge={
                query && listing.id in shownScores ? (
                  <MatchScoreBadge listingId={listing.id} score={shownScores[listing.id]} />
                ) : undefined
              }
            />
          </li>
        ))}
      </ul>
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
