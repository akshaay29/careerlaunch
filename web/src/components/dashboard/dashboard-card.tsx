"use client";

import { cn } from "cn";
import { type LucideIcon, RefreshCw } from "lucide-react";
import {
  Component,
  Fragment,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { CardAction, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { SpotlightCard } from "@/components/visuals/spotlight-card";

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
  tour,
}: {
  title: string;
  icon: LucideIcon;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  testId: string;
  /** The first-run tour's anchor name (`data-tour`). */
  tour?: string;
}) {
  const headingId = `${testId}-heading`;
  return (
    <SpotlightCard
      role="region"
      aria-labelledby={headingId}
      data-slot="card"
      className={cn(
        "card-lift glass-panel flex flex-col gap-5 rounded-2xl border bg-card py-5 text-card-foreground [--lift:-1px] hover:border-foreground/18 has-focus-visible:border-foreground/18",
        className,
      )}
      data-testid={testId}
      data-tour={tour}
    >
      <CardHeader>
        <CardTitle id={headingId} className="flex items-center gap-2">
          <Icon className="size-4 text-accent-foreground" aria-hidden="true" />
          {title}
        </CardTitle>
        {action ? <CardAction>{action}</CardAction> : null}
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-3">{children}</CardContent>
    </SpotlightCard>
  );
}

/** The loading placeholder of a card (`label` stays readable for screen readers). */
export function CardSkeleton({ label, rows = 3 }: { label: string; rows?: number }) {
  return (
    <div role="status" className="flex flex-col gap-2.5" data-card-loading="">
      <p className="sr-only">{label}</p>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className={i % 2 === 0 ? "h-4 w-3/4" : "h-4 w-1/2"} />
      ))}
    </div>
  );
}

type BoundaryProps = {
  title: string;
  icon: LucideIcon;
  testId: string;
  what: string;
  className?: string;
  children: ReactNode;
};

/**
 * One dashboard card's error boundary: a render exception inside it shows that card's
 * "Could not load …" problem with Try again (which remounts the card, fetching again) instead
 * of blanking the whole page.
 */
export class CardErrorBoundary extends Component<BoundaryProps, { failed: boolean; attempt: number }> {
  state = { failed: false, attempt: 0 };

  static getDerivedStateFromError(): Partial<{ failed: boolean }> {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error(`Dashboard card "${this.props.title}" failed to render`, error);
  }

  retry = () => this.setState((s) => ({ failed: false, attempt: s.attempt + 1 }));

  render() {
    const { title, icon, testId, what, className, children } = this.props;
    if (!this.state.failed) return <Fragment key={this.state.attempt}>{children}</Fragment>;
    return (
      <DashboardCard title={title} icon={icon} testId={testId} className={className}>
        <CardProblem
          load={{ kind: "error", message: "display error" }}
          what={what}
          onRetry={this.retry}
          busy={false}
        />
      </DashboardCard>
    );
  }
}

/** A card's failure: signed out (Log in again) or an error with Try again. `data-card-problem`
 * tells the first-run tour not to start by itself over it. */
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
      <Alert variant="warning" data-card-problem="signed-out">
        <AlertDescription className="text-foreground">
          Your session has ended. <LogInAgainLink />
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <Alert variant="destructive" data-card-problem="error">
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
