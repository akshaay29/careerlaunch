"use client";

import { Eye, EyeOff, RotateCw } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { type HiddenJob, listHiddenJobs, unhideJob } from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { NO_HIDDEN_JOBS_MESSAGE, hiddenLine, withoutHidden } from "@/lib/hidden-jobs";
import { listingPath } from "@/lib/listings";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; items: HiddenJob[] }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchHidden(): Promise<Load> {
  try {
    const { data, response } = await listHiddenJobs();
    if (data) return { kind: "ok", items: data.items };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/**
 * Settings → Hidden jobs (spec-fresher-polish): the jobs I marked "Not interested", newest
 * first, each with Unhide (back in my feed). Text is plain text.
 */
export function HiddenJobsManager() {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchHidden().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, []);

  async function unhide(item: HiddenJob) {
    setBusy(item.listing_id);
    setMessage(null);
    setNotice(null);
    try {
      const { response } = await unhideJob({ path: { listing_id: item.listing_id } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (response?.ok || response?.status === 404) {
        setNotice(`"${item.title}" is back in your feed.`);
        setLoad((prev) =>
          prev.kind === "ok" ? { ...prev, items: withoutHidden(prev.items, item.listing_id) } : prev,
        );
      } else {
        setMessage("Could not unhide this job. Try again.");
      }
    } catch {
      setMessage("Could not unhide this job. Try again.");
    } finally {
      setBusy(null);
    }
  }

  if (load.kind === "loading") return <SkeletonList label="Loading your hidden jobs…" />;
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          <p>
            Your session has ended. <LogInAgainLink />
          </p>
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <div className="flex flex-col items-start gap-3">
          <AlertDescription className="text-destructive" role="alert">
            Could not load your hidden jobs ({load.message}).
          </AlertDescription>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setLoad({ kind: "loading" });
              fetchHidden().then(setLoad);
            }}
          >
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        </div>
      </Alert>
    );
  }

  return (
    <section className="flex flex-col gap-4" data-testid="hidden-jobs">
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
      {load.items.length === 0 ? (
        <EmptyState icon={EyeOff} description={NO_HIDDEN_JOBS_MESSAGE} data-testid="hidden-jobs-empty" />
      ) : (
        <ul className="flex flex-col divide-y overflow-hidden rounded-xl border bg-card shadow-xs">
          {load.items.map((item) => (
            <li
              key={item.listing_id}
              className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
              data-testid={`hidden-job-${item.listing_id}`}
            >
              <div className="flex min-w-0 flex-col gap-1">
                <Link
                  href={listingPath(item.listing_id)}
                  className="font-medium break-words underline-offset-4 hover:underline"
                >
                  {item.title}
                </Link>
                <p className="text-sm text-muted-foreground">{hiddenLine(item)}</p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy !== null}
                onClick={() => void unhide(item)}
                data-testid="hidden-job-unhide"
              >
                {busy === item.listing_id ? <Spinner /> : <Eye aria-hidden="true" />}
                Unhide
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
