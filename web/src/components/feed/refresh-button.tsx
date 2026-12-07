"use client";

import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { type RefreshStatus, getRefreshStatus, refreshListings } from "@/api";
import { useFeedRefresh } from "@/components/feed/feed-refresh-context";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import {
  COUNTDOWN_TICK_MS,
  REFRESH_LABEL,
  REFRESH_SIGNED_OUT_MESSAGE,
  REFRESH_START_FAILED_MESSAGE,
  blockInfo,
  doneMessage,
  failureMessage,
  isInFlight,
  msUntil,
  nextPollDelay,
  progressLabel,
  refusalMessage,
} from "@/lib/refresh";

/**
 * "Refresh now" in the feed header: collects fresh Listings on the Student's own Apify key.
 * It reads the status on mount (resuming the progress of a run in flight), polls it every 3 s
 * while a run is going (backing off on errors, stopping when it ends or on unmount), then
 * reloads the feed. While it can't refresh, the button is disabled and the reason (with a
 * link, or a live countdown) is shown in the polite status line.
 */
export function RefreshButton() {
  const { toast } = useToast();
  const { requestReload } = useFeedRefresh();
  const statusId = useId();
  const [status, setStatus] = useState<RefreshStatus | null>(null);
  const [starting, setStarting] = useState(false);
  // How the run followed here ended ("Done — 23 Listings collected."), until the next start.
  const [finished, setFinished] = useState<string | null>(null);
  // Read when rendering the countdown; set from timers and responses, never during render.
  const [now, setNow] = useState(0);

  const mounted = useRef(true);
  const timer = useRef<number | null>(null);
  const failures = useRef(0);
  // The run being followed: its end is announced (toast) and reloads the feed.
  const following = useRef<string | null>(null);

  // The latest `poll`, for the timers it schedules (a callback can't name itself).
  const pollRef = useRef<() => Promise<void>>(async () => {});

  const clearTimer = useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  }, []);

  /** The next status read in `delay` ms (replacing one already scheduled). */
  const schedule = useCallback(
    (delay: number) => {
      clearTimer();
      timer.current = window.setTimeout(() => void pollRef.current(), delay);
    },
    [clearTimer],
  );

  /** One status read; keeps polling while a run is in flight. */
  const poll = useCallback(async () => {
    timer.current = null;
    let next: RefreshStatus | null = null;
    try {
      const { data } = await getRefreshStatus();
      next = data ?? null;
    } catch {
      next = null;
    }
    if (!mounted.current) return;
    setNow(Date.now());
    if (next === null) {
      // A failed read: try again later, backing off.
      failures.current += 1;
      schedule(nextPollDelay(failures.current));
      return;
    }
    failures.current = 0;
    setStatus(next);
    if (isInFlight(next.state)) {
      following.current = next.run_id;
      schedule(nextPollDelay(0));
      return;
    }
    if (following.current !== null && following.current === next.run_id) {
      if (next.state === "succeeded") {
        setFinished(doneMessage(next.added));
        toast(doneMessage(next.added));
        requestReload();
      } else if (next.state === "failed") {
        setFinished(failureMessage(next.reason));
        toast(failureMessage(next.reason), "error");
      }
    }
    following.current = null;
  }, [requestReload, schedule, toast]);

  useEffect(() => {
    pollRef.current = poll;
  }, [poll]);

  // The first read (resuming the progress of a run already in flight).
  useEffect(() => {
    mounted.current = true;
    schedule(0);
    return () => {
      mounted.current = false;
      clearTimer();
    };
  }, [schedule, clearTimer]);

  // The cooldown countdown: redrawn every 30 s; the status is read again once it is over.
  const cooling = status?.blocking_reason === "cooldown";
  const nextAllowedAt = status?.next_allowed_at ?? null;
  useEffect(() => {
    if (!cooling) return;
    const id = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (msUntil(nextAllowedAt, t) === 0 && timer.current === null) void poll();
    }, COUNTDOWN_TICK_MS);
    return () => window.clearInterval(id);
  }, [cooling, nextAllowedAt, poll]);

  async function start() {
    if (starting) return;
    setStarting(true);
    setFinished(null);
    clearTimer();
    try {
      const { data, error, response } = await refreshListings();
      if (!mounted.current) return;
      setNow(Date.now());
      if (data) {
        setStatus(data);
        following.current = data.run_id;
        failures.current = 0;
        if (isInFlight(data.state)) schedule(nextPollDelay(0));
        else void poll();
        return;
      }
      if (response?.status === 401) {
        toast(REFRESH_SIGNED_OUT_MESSAGE, "error");
        return;
      }
      toast(
        response?.status === 409 || response?.status === 429
          ? refusalMessage(error, Date.now())
          : REFRESH_START_FAILED_MESSAGE,
        "error",
      );
      void poll(); // shows why (and follows a run already in flight)
    } catch {
      if (mounted.current) toast(REFRESH_START_FAILED_MESSAGE, "error");
    } finally {
      if (mounted.current) setStarting(false);
    }
  }

  const inFlight = status !== null && isInFlight(status.state);
  const block =
    status !== null && !inFlight && !status.can_refresh
      ? blockInfo(status.blocking_reason, status.next_allowed_at, now)
      : null;
  // A run in flight shows its progress; once it ends here, how it ended.
  const progress = inFlight ? progressLabel(status) : finished;
  const disabled = status === null || starting || inFlight || !status.can_refresh;

  return (
    <div className="flex flex-col items-start gap-1 sm:items-end" data-testid="feed-refresh">
      <Button
        type="button"
        size="sm"
        disabled={disabled}
        aria-describedby={statusId}
        onClick={start}
        data-testid="feed-refresh-now"
      >
        {starting || inFlight ? <Spinner /> : <RefreshCw aria-hidden="true" />}
        {REFRESH_LABEL}
      </Button>
      <p
        id={statusId}
        role="status"
        aria-live="polite"
        className="min-h-4 text-xs text-muted-foreground"
        data-testid="feed-refresh-status"
      >
        {progress}
        {progress && block ? " " : null}
        {block?.message}
        {block?.action ? (
          <>
            {" "}
            <Link
              href={block.action.href}
              className="font-medium text-primary underline-offset-4 hover:underline"
              data-testid="feed-refresh-action"
            >
              {block.action.label}
            </Link>
          </>
        ) : null}
      </p>
    </div>
  );
}
