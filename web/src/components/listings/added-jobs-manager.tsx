"use client";

import { BriefcaseBusiness, RotateCw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import {
  type ManualListingOut,
  deleteManualListing,
  deleteUnusedManualListings,
  listManualListings,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { listingPath } from "@/lib/listings";
import {
  DELETE_MANUAL_LISTING_FAILED,
  REMOVE_UNUSED_TEXT,
  deleteManualListingText,
  mergeById,
  removedUnusedNotice,
} from "@/lib/manual-listing";

const PAGE_SIZE = 100;

type Load =
  | { kind: "loading" }
  | { kind: "ok"; items: ManualListingOut[]; nextCursor: string | null }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchPage(cursor?: string): Promise<Load> {
  try {
    const { data, response } = await listManualListings({
      query: { include_expired: true, limit: PAGE_SIZE, ...(cursor ? { cursor } : {}) },
    });
    if (data) return { kind: "ok", items: data.items, nextCursor: data.next_cursor ?? null };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/**
 * The jobs the Student added from another site that are not in their Tracker (expired ones
 * too), each with Delete, and "Remove all unused". A job in the Tracker is deleted from its
 * Application instead, so it is not listed. Used by /settings/added-jobs. Text is plain text.
 */
export function AddedJobsManager() {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const reload = useCallback(async () => {
    const next = await fetchPage();
    if (next.kind === "error") {
      setMessage("Could not refresh the list. Reload the page to see the latest one.");
    } else {
      setLoad(next);
    }
  }, []);

  useEffect(() => {
    let active = true;
    fetchPage().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, []);

  function start(id: string) {
    setBusy(id);
    setMessage(null);
    setNotice(null);
  }

  async function remove(item: ManualListingOut) {
    start(item.id);
    try {
      const { response } = await deleteManualListing({ path: { listing_id: item.id } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (response?.ok || response?.status === 404) {
        setNotice(`Deleted "${item.title}".`);
        await reload();
      } else {
        setMessage(DELETE_MANUAL_LISTING_FAILED);
      }
    } catch {
      setMessage(DELETE_MANUAL_LISTING_FAILED);
    } finally {
      setBusy(null);
    }
  }

  async function removeUnused() {
    start("unused");
    try {
      const { data, response } = await deleteUnusedManualListings();
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (data) {
        setNotice(removedUnusedNotice(data.deleted));
        await reload();
      } else {
        setMessage("Could not remove the unused jobs. Try again.");
      }
    } catch {
      setMessage("Could not remove the unused jobs. Try again.");
    } finally {
      setBusy(null);
    }
  }

  async function loadMore(cursor: string) {
    start("more");
    const next = await fetchPage(cursor);
    setBusy(null);
    if (next.kind === "ok") {
      setLoad((prev) =>
        prev.kind === "ok"
          ? { kind: "ok", items: mergeById(prev.items, next.items), nextCursor: next.nextCursor }
          : next,
      );
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more jobs. Try again.");
    }
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading the jobs you added…" count={2} />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          Your session has ended. <LogInAgainLink />
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive" role="alert">
        <AlertDescription className="text-destructive">
          Could not load the jobs you added ({load.message}).
        </AlertDescription>
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setMessage(null);
              setLoad({ kind: "loading" });
              fetchPage().then(setLoad);
            }}
          >
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        </div>
      </Alert>
    );
  }

  const unused = load.items.filter((item) => !item.tracked);
  const { nextCursor } = load;
  return (
    <section className="flex flex-col gap-4" aria-labelledby="added-jobs-heading" data-testid="added-jobs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="added-jobs-heading" className="text-lg font-semibold tracking-tight">
          Not in your Tracker
        </h2>
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="text-destructive hover:text-destructive"
              disabled={busy !== null || unused.length === 0}
              data-testid="remove-unused-jobs"
            >
              {busy === "unused" ? <Spinner /> : <Trash2 aria-hidden="true" />}
              Remove all unused
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Remove all unused jobs?</AlertDialogTitle>
              <AlertDialogDescription>{REMOVE_UNUSED_TEXT}</AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <AlertDialogAction onClick={() => void removeUnused()}>Remove</AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>

      {message ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription className="text-destructive">{message}</AlertDescription>
        </Alert>
      ) : null}
      {notice ? (
        <Alert variant="success" role="status">
          <AlertDescription className="text-foreground">{notice}</AlertDescription>
        </Alert>
      ) : null}

      {unused.length === 0 ? (
        <EmptyState
          icon={BriefcaseBusiness}
          description="Every job you added is in your Tracker. Delete one from its Application."
        />
      ) : (
        <ul className="flex flex-col divide-y overflow-hidden rounded-xl border bg-card shadow-xs">
          {unused.map((item) => (
            <li
              key={item.id}
              className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
              data-testid={`added-job-${item.id}`}
            >
              <div className="flex min-w-0 flex-col gap-1">
                {item.expired ? (
                  <p className="font-medium break-words">{item.title}</p>
                ) : (
                  <Link
                    href={listingPath(item.id)}
                    className="font-medium break-words underline-offset-4 hover:underline"
                  >
                    {item.title}
                  </Link>
                )}
                <p className="text-xs text-muted-foreground break-words">
                  {[item.company, item.expired ? "Expired" : null].filter(Boolean).join(" · ")}
                </p>
              </div>
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    className="shrink-0 self-start sm:self-center"
                    disabled={busy !== null}
                    aria-label={`Delete ${item.title}`}
                  >
                    {busy === item.id ? <Spinner /> : <Trash2 aria-hidden="true" />}
                    Delete
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>Delete this job?</AlertDialogTitle>
                    <AlertDialogDescription>{deleteManualListingText(false)}</AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>Cancel</AlertDialogCancel>
                    <AlertDialogAction onClick={() => void remove(item)}>Delete</AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            </li>
          ))}
        </ul>
      )}
      {nextCursor ? (
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy !== null}
            onClick={() => void loadMore(nextCursor)}
          >
            {busy === "more" ? <Spinner /> : null}
            Show older jobs
          </Button>
        </div>
      ) : null}
    </section>
  );
}
