"use client";

import { type LucideIcon, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";

/** What one card's request gave: its data, a 401, or another failure. */
export type Load<T> =
  | { kind: "loading" }
  | { kind: "ok"; data: T }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

type Answer<T> = { data?: T; response?: Response };

/** Runs a generated-client call and maps its answer to a {@link Load}. */
export async function loadFrom<T>(call: () => Promise<Answer<T>>): Promise<Load<T>> {
  try {
    const { data, response } = await call();
    if (data !== undefined && data !== null) return { kind: "ok", data };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/**
 * One card's data: fetched on mount and again on `reload()` (Try again) or when `token`
 * changes. Only the newest request's answer is kept.
 */
export function useCardLoad<T>(
  fetcher: () => Promise<Load<T>>,
  token: unknown = 0,
): { load: Load<T>; reload: () => void; reloading: boolean } {
  const [load, setLoad] = useState<Load<T>>({ kind: "loading" });
  const [reloading, setReloading] = useState(false);
  const request = useRef(0);
  const fetcherRef = useRef(fetcher);
  useEffect(() => {
    fetcherRef.current = fetcher;
  }, [fetcher]);

  /** One fetch; only the newest request's answer is applied (never after unmount). */
  const fetchNow = useCallback(() => {
    request.current += 1;
    const mine = request.current;
    void fetcherRef.current().then((next) => {
      if (request.current !== mine) return;
      setReloading(false);
      setLoad(next);
    });
  }, []);

  // On mount and whenever `token` changes (what is shown stays until the answer).
  useEffect(() => {
    fetchNow();
    return () => {
      request.current += 1; // drop answers after unmount
    };
  }, [fetchNow, token]);

  /** Try again (an event handler: shows the busy state). */
  const reload = useCallback(() => {
    setReloading(true);
    fetchNow();
  }, [fetchNow]);

  return { load, reload, reloading };
}

/** A dashboard card: a titled region with an optional header action. */
export function DashboardCard({
  title,
  icon: Icon,
  action,
  children,
  className,
  testId,
}: {
  title: string;
  icon: LucideIcon;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  testId: string;
}) {
  const headingId = `${testId}-heading`;
  return (
    <Card role="region" aria-labelledby={headingId} className={className} data-testid={testId}>
      <CardHeader>
        <CardTitle id={headingId} className="flex items-center gap-2">
          <Icon className="size-4 text-accent-foreground" aria-hidden="true" />
          {title}
        </CardTitle>
        {action ? <CardAction>{action}</CardAction> : null}
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-3">{children}</CardContent>
    </Card>
  );
}

/** The loading placeholder of a card (`label` stays readable for screen readers). */
export function CardSkeleton({ label, rows = 3 }: { label: string; rows?: number }) {
  return (
    <div role="status" className="flex flex-col gap-2.5">
      <p className="sr-only">{label}</p>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className={i % 2 === 0 ? "h-4 w-3/4" : "h-4 w-1/2"} />
      ))}
    </div>
  );
}

/** A card's failure: signed out (Log in again) or an error with Try again. */
export function CardProblem({
  load,
  what,
  onRetry,
  busy,
}: {
  load: Extract<Load<unknown>, { kind: "signed-out" | "error" }>;
  what: string;
  onRetry: () => void;
  busy: boolean;
}) {
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          Your session has ended. <LogInAgainLink />
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <Alert variant="destructive">
      <AlertDescription className="flex flex-col items-start gap-2">
        <p role="alert" className="text-destructive">
          Could not load {what} ({load.message}).
        </p>
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={onRetry}>
          {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
          {busy ? "Loading…" : "Try again"}
        </Button>
      </AlertDescription>
    </Alert>
  );
}
