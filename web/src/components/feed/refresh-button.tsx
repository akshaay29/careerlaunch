"use client";

import { cn } from "cn";
import { CircleCheck, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { type RefreshStatus, getRefreshStatus, refreshListings } from "@/api";
import { useFeedRefresh } from "@/components/feed/feed-refresh-context";
import { useReducedMotion } from "@/components/motion/use-reduced-motion";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import {
  COUNTDOWN_TICK_MS,
  NO_STATE,
  REFRESH_CHECK_FAILED_MESSAGE,
  REFRESH_LABEL,
  REFRESH_RETRY_LABEL,
  REFRESH_SIGNED_OUT_MESSAGE,
  REFRESH_START_FAILED_MESSAGE,
  RequestSequence,
  type StateClock,
  blockInfo,
  doneMessage,
  failureMessage,
  hasSourceLines,
  inFlightPollDelay,
  isInFlight,
  msUntil,
  planText,
  progressLabel,
  refusalMessage,
  sourceLine,
  statusFailure,
  trackState,
} from "@/lib/refresh";

/** Why automatic status reads stopped: signed out (401/403), or too many failures. */
type Stopped = "signed_out" | "check_failed" | null;

/**
 * "Refresh now" in the feed header: collects fresh Listings on the Student's own Apify key.
 * It reads the status on mount (resuming the progress of a run in flight) and polls it while
 * a run is going: every 3 s, slowing to 10 s after a minute in the same state and 30 s after
 * five; never while the tab is hidden (it reads at once when the tab is shown again). Only the
 * newest request's answer is used. A 401/403 stops polling with a signed-out line; three other
 * failures in a row stop it with a Retry button. When the run ends the feed reloads. While it
 * can't refresh, the button is disabled and the reason (with a link, or a live countdown) is
 * shown in the polite status line.
 *
 * `onStatus` (the dashboard's Refresh card) receives every status applied here, or null when
 * automatic reads stopped (signed out, or too many failures).
 */
export function RefreshButton({
  onStatus,
  hideCooldown = false,
}: {
  onStatus?: (status: RefreshStatus | null) => void;
  /** spec-fresher-polish: the dashboard card says when the next refresh may start in its own
   * "Next" row, so the button does not repeat the cooldown line. */
  hideCooldown?: boolean;
} = {}) {
  const { toast } = useToast();
  const { requestReload } = useFeedRefresh();
  const statusId = useId();
  const [status, setStatus] = useState<RefreshStatus | null>(null);
  const [starting, setStarting] = useState(false);
  const [stopped, setStopped] = useState<Stopped>(null);
  // How the run followed here ended ("Done — 23 Listings collected."), until the next start.
  const [finished, setFinished] = useState<{ text: string; ok: boolean } | null>(null);
  // A followed run just succeeded: the button's ring pulses once (never under reduced motion).
  const reduced = useReducedMotion();
  const reducedRef = useRef(reduced);
  useEffect(() => {
    reducedRef.current = reduced;
  }, [reduced]);
  const [pulse, setPulse] = useState(false);
  if (reduced && pulse) setPulse(false);
  // Read when rendering the countdown; set from timers and responses, never during render.
  const [now, setNow] = useState(0);

  const mounted = useRef(true);
  const timer = useRef<number | null>(null);
  const failures = useRef(0);
  const sequence = useRef(new RequestSequence());
  const inFlightRequest = useRef<AbortController | null>(null);
  const startingRef = useRef(false);
  const stoppedRef = useRef<Stopped>(null);
  const clock = useRef<StateClock>(NO_STATE);
  const onStatusRef = useRef(onStatus);
  useEffect(() => {
    onStatusRef.current = onStatus;
  }, [onStatus]);
  // The run being followed: its end is announced (toast) and reloads the feed.
  const following = useRef<string | null>(null);

  // The latest `poll`, for the timers it schedules (a callback can't name itself).
  const pollRef = useRef<() => Promise<void>>(async () => {});

  const clearTimer = useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  }, []);

  /** Cancel the status read in flight (its answer would be stale anyway). */
  const abortRead = useCallback(() => {
    inFlightRequest.current?.abort();
    inFlightRequest.current = null;
  }, []);

  /** The next status read in `delay` ms (replacing one already scheduled). */
  const schedule = useCallback(
    (delay: number) => {
      clearTimer();
      timer.current = window.setTimeout(() => {
        timer.current = null;
        // Paused while the tab is hidden; `visibilitychange` reads again when it is shown.
        if (!document.hidden) void pollRef.current();
      }, delay);
    },
    [clearTimer],
  );

  const stop = useCallback((why: Stopped) => {
    stoppedRef.current = why;
    setStopped(why);
    if (why !== null) onStatusRef.current?.(null);
  }, []);

  /** Apply a status (from a read or the POST): follow a run in flight, announce its end. */
  const apply = useCallback(
    (next: RefreshStatus, at: number) => {
      failures.current = 0;
      stop(null);
      setStatus(next);
      onStatusRef.current?.(next);
      clock.current = trackState(clock.current, next, at);
      if (isInFlight(next.state)) {
        following.current = next.run_id;
        schedule(inFlightPollDelay(at - clock.current.since));
        return;
      }
      if (following.current !== null && following.current === next.run_id) {
        if (next.state === "succeeded") {
          setFinished({ text: doneMessage(next.added), ok: true });
          if (!reducedRef.current) setPulse(true);
          toast(doneMessage(next.added));
          requestReload();
        } else if (next.state === "failed") {
          setFinished({ text: failureMessage(next.reason), ok: false });
          toast(failureMessage(next.reason), "error");
        }
      }
      following.current = null;
    },
    [requestReload, schedule, stop, toast],
  );

  /** One status read; keeps polling while a run is in flight. */
  const poll = useCallback(async () => {
    if (startingRef.current) return; // the POST's answer is newer
    clearTimer();
    abortRead();
    const controller = new AbortController();
    inFlightRequest.current = controller;
    const n = sequence.current.next();
    let next: RefreshStatus | null = null;
    let httpStatus: number | undefined;
    try {
      const { data, response } = await getRefreshStatus({ signal: controller.signal });
      next = data ?? null;
      httpStatus = response?.status;
    } catch {
      next = null;
    }
    // A newer read or a press of the button overtook this one: drop its answer.
    if (!mounted.current || !sequence.current.isLatest(n)) return;
    inFlightRequest.current = null;
    const at = Date.now();
    setNow(at);
    if (next !== null) {
      apply(next, at);
      return;
    }
    failures.current += 1;
    const failure = statusFailure(httpStatus, failures.current);
    if (failure.kind === "retry") schedule(failure.delay);
    else stop(failure.kind === "signed_out" ? "signed_out" : "check_failed");
  }, [abortRead, apply, clearTimer, schedule, stop]);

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
      abortRead();
    };
  }, [schedule, clearTimer, abortRead]);

  // Read again as soon as the tab is shown (polling pauses while it is hidden).
  useEffect(() => {
    function onVisibility() {
      if (!document.hidden && stoppedRef.current === null) void pollRef.current();
    }
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  // The cooldown countdown: redrawn every 30 s; the status is read again once it is over.
  const cooling = status?.blocking_reason === "cooldown";
  const nextAllowedAt = status?.next_allowed_at ?? null;
  useEffect(() => {
    if (!cooling) return;
    const id = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (
        msUntil(nextAllowedAt, t) === 0 &&
        timer.current === null &&
        stoppedRef.current === null &&
        !document.hidden
      ) {
        void pollRef.current();
      }
    }, COUNTDOWN_TICK_MS);
    return () => window.clearInterval(id);
  }, [cooling, nextAllowedAt]);

  /** The Retry button after three failed reads. */
  function retry() {
    failures.current = 0;
    stop(null);
    void poll();
  }

  async function start() {
    if (startingRef.current) return;
    startingRef.current = true;
    setStarting(true);
    setFinished(null);
    clearTimer();
    abortRead(); // a read in flight now would be older than the POST's answer
    const n = sequence.current.next();
    let followUp: (() => void) | null = null;
    try {
      const { data, error, response } = await refreshListings();
      if (!mounted.current || !sequence.current.isLatest(n)) return;
      const at = Date.now();
      setNow(at);
      if (data) {
        following.current = data.run_id;
        followUp = () => {
          apply(data, at);
          if (!isInFlight(data.state)) void poll();
        };
        return;
      }
      if (response?.status === 401 || response?.status === 403) {
        stop("signed_out");
        toast(REFRESH_SIGNED_OUT_MESSAGE, "error");
        return;
      }
      toast(
        response?.status === 409 || response?.status === 429
          ? refusalMessage(error, at)
          : REFRESH_START_FAILED_MESSAGE,
        "error",
      );
      followUp = () => void poll(); // shows why (and follows a run already in flight)
    } catch {
      if (mounted.current) toast(REFRESH_START_FAILED_MESSAGE, "error");
      // A timeout or a dropped connection may come after some sources have started: read the
      // status again so the page follows (or shows) what did.
      followUp = () => void poll();
    } finally {
      startingRef.current = false;
      if (mounted.current) {
        setStarting(false);
        followUp?.();
      }
    }
  }

  const inFlight = status !== null && isInFlight(status.state);
  const block =
    status !== null &&
    !inFlight &&
    !status.can_refresh &&
    !(hideCooldown && status.blocking_reason === "cooldown")
      ? blockInfo(status.blocking_reason, status.next_allowed_at, now)
      : null;
  // A run in flight shows its progress; once it ends here, how it ended.
  const several = hasSourceLines(status);
  const progress = inFlight
    ? several
      ? "Collecting from your sources…"
      : progressLabel(status)
    : (finished?.text ?? null);
  // One line per source while the click runs and once it ends here; before a click, what it
  // would start and the most it could cost.
  const lines = status !== null && several && (inFlight || finished !== null) ? status.sources : [];
  const plan =
    status !== null && !inFlight && status.can_refresh && !starting
      ? planText(status.plan, now)
      : null;
  const succeeded = !inFlight && finished?.ok === true;
  const running = starting || inFlight;
  const disabled =
    status === null || starting || inFlight || !status.can_refresh || stopped === "signed_out";
  const problem =
    stopped === "signed_out"
      ? REFRESH_SIGNED_OUT_MESSAGE
      : stopped === "check_failed"
        ? REFRESH_CHECK_FAILED_MESSAGE
        : null;

  return (
    <div className="flex flex-col items-start gap-1 sm:items-end" data-testid="feed-refresh">
      <div className="relative">
        <Button
          type="button"
          size="sm"
          disabled={disabled}
          aria-describedby={statusId}
          onClick={start}
          className={cn(pulse && "animate-success-pulse")}
          onAnimationEnd={(event) => {
            if (event.target === event.currentTarget) setPulse(false);
          }}
          data-testid="feed-refresh-now"
          data-tour="refresh-now"
        >
          {running ? <Spinner /> : <RefreshCw aria-hidden="true" />}
          {REFRESH_LABEL}
        </Button>
        {/* While a run starts or runs: an indeterminate bar under the button (absolutely
            placed, so nothing moves). */}
        {running ? (
          <div
            aria-hidden="true"
            className="absolute inset-x-1 -bottom-1 h-0.5 animate-fade overflow-hidden rounded-full bg-primary/15"
            data-testid="feed-refresh-progress"
          >
            <div className="h-full w-2/5 animate-indeterminate rounded-full bg-primary" />
          </div>
        ) : null}
      </div>
      <p
        id={statusId}
        role="status"
        aria-live="polite"
        className="min-h-4 text-xs text-muted-foreground"
        data-testid="feed-refresh-status"
      >
        {problem ? (
          <>
            {problem}
            {stopped === "check_failed" ? (
              <>
                {" "}
                <button
                  type="button"
                  onClick={retry}
                  className="font-medium text-primary underline-offset-4 hover:underline"
                  data-testid="feed-refresh-retry"
                >
                  {REFRESH_RETRY_LABEL}
                </button>
              </>
            ) : null}
          </>
        ) : null}
        {!problem && succeeded && progress ? (
          <CircleCheck
            className="mr-1 inline size-3.5 animate-pop align-[-2px] text-success"
            aria-hidden="true"
          />
        ) : null}
        {problem ? null : progress}
        {!problem && progress && block ? " " : null}
        {problem ? null : block?.message}
        {!problem && block?.action ? (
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
      {/* One polite region for what a refresh does: the plan before the click, a line per
          source while it runs and once it ends. */}
      <div
        role="region"
        aria-live="polite"
        aria-label="Refresh details"
        className="flex flex-col items-start gap-1 sm:items-end"
        data-testid="feed-refresh-details"
      >
        {lines.length > 0 ? (
          <ul
            className="space-y-0.5 text-xs text-muted-foreground sm:text-right"
            data-testid="feed-refresh-sources"
          >
            {lines.map((line) => (
              <li key={line.source} data-testid={`feed-refresh-source-${line.source}`}>
                {sourceLine(line, now)}
              </li>
            ))}
          </ul>
        ) : null}
        {plan ? (
          <p
            className="max-w-xs text-xs text-muted-foreground sm:text-right"
            data-testid="feed-refresh-plan"
          >
            {plan}
          </p>
        ) : null}
      </div>
    </div>
  );
}
