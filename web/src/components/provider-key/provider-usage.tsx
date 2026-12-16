"use client";

import { Gauge, History } from "lucide-react";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { getProviderUsage, type ProviderUsage, putSpendCaps } from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { ScrollStrip } from "@/components/ui/scroll-strip";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  capsFailure,
  formatDateTime,
  formatUsd,
  monthLine,
  pausedBanner,
  precheckCaps,
  runKeyText,
  runOutcome,
} from "@/lib/provider-usage";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; usage: ProviderUsage }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchUsage(): Promise<Load> {
  try {
    const { data, response } = await getProviderUsage();
    if (response?.status === 401) return { kind: "signed-out" };
    if (data) return { kind: "ok", usage: data };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/**
 * The Student's collection usage (FR-28, AD-12): a paused banner, this month's spend, the
 * spend caps and the latest runs. Never shows run ids, search parameters or tokens.
 */
export function ProviderUsageSection({ refreshKey = 0 }: { refreshKey?: number } = {}) {
  const perRunId = useId();
  const monthlyId = useId();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [perRun, setPerRun] = useState("");
  const [monthly, setMonthly] = useState("");
  const [pending, setPending] = useState(false);
  const busy = useRef(false);
  const [capsError, setCapsError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // The first load fills the cap form; a refetch (the key was saved or deleted) only updates
  // the status, month and runs, and a failed refetch keeps what is already shown.
  useEffect(() => {
    let active = true;
    fetchUsage().then((next) => {
      if (!active) return;
      if (refreshKey === 0) {
        setLoad(next);
        if (next.kind === "ok") {
          setPerRun(next.usage.caps.per_run_usd.toFixed(2));
          setMonthly(next.usage.caps.monthly_usd.toFixed(2));
        }
      } else if (next.kind === "ok" || next.kind === "signed-out") {
        setLoad(next);
      }
    });
    return () => {
      active = false;
    };
  }, [refreshKey]);

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your usage…" count={1} />;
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
      <Alert variant="destructive">
        <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
          <span role="alert" className="text-destructive">
            Could not load your usage ({load.message}).
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setLoad({ kind: "loading" });
              fetchUsage().then((next) => {
                setLoad(next);
                if (next.kind === "ok") {
                  setPerRun(next.usage.caps.per_run_usd.toFixed(2));
                  setMonthly(next.usage.caps.monthly_usd.toFixed(2));
                }
              });
            }}
          >
            Try again
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  const { usage } = load;
  const banner = pausedBanner(usage.status);
  const keyCount = usage.keys?.length ?? 0;
  const showKeyColumn = keyCount > 1;

  async function onSaveCaps(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || busy.current) return;
    setNotice(null);
    const check = precheckCaps(perRun, monthly);
    if (!check.ok) {
      setCapsError(check.message);
      return;
    }
    setCapsError(null);
    busy.current = true;
    setPending(true);
    try {
      const { data, error, response } = await putSpendCaps({
        body: { per_run_usd: check.perRun, monthly_usd: check.monthly },
      });
      if (data) {
        setNotice("Your caps were saved. They apply from the next run.");
        // Refresh the figures; if that fails, keep the usage already shown.
        const next = await fetchUsage();
        if (next.kind === "ok") {
          setLoad(next);
          setPerRun(next.usage.caps.per_run_usd.toFixed(2));
          setMonthly(next.usage.caps.monthly_usd.toFixed(2));
        }
      } else if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
      } else {
        setCapsError(capsFailure(response?.status, error));
      }
    } catch {
      setCapsError("Could not reach the server. Try again.");
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  return (
    <Card id="spend-caps" className="scroll-mt-20" data-testid="provider-usage">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Gauge className="size-4 text-muted-foreground" aria-hidden="true" />
          Usage and spend caps
        </CardTitle>
        <CardDescription data-testid="provider-usage-month" className="text-foreground">
          {monthLine(usage.month, keyCount)}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        {banner ? (
          <Alert variant="destructive" role="alert" data-testid="provider-usage-paused">
            <AlertTitle>{banner.title}</AlertTitle>
            <AlertDescription className="flex flex-col gap-1">
              <p className="text-foreground">{banner.body}</p>
              <p className="text-xs">You can still browse the shared pool.</p>
            </AlertDescription>
          </Alert>
        ) : null}

        <form className="flex flex-col gap-4 rounded-lg border bg-muted/30 p-4" onSubmit={onSaveCaps} noValidate>
          <p className="text-sm text-muted-foreground">
            A run is skipped before it starts when its estimate is above your per-run cap, or
            when it could take this month&apos;s spend above your monthly cap.
            {keyCount > 1
              ? " The monthly cap is a default for each key (change one key's own cap in the list above)."
              : null}
            {usage.caps.is_default ? " You're using the default caps." : null}
          </p>
          <div className="flex flex-wrap gap-4">
            <label htmlFor={perRunId} className="flex flex-col gap-1.5 text-sm font-medium">
              Per-run cap (USD)
              <Input
                id={perRunId}
                inputMode="decimal"
                value={perRun}
                onChange={(e) => {
                  setPerRun(e.target.value);
                  setCapsError(null);
                }}
                disabled={pending}
                className="w-36 font-normal tabular-nums"
              />
            </label>
            <label htmlFor={monthlyId} className="flex flex-col gap-1.5 text-sm font-medium">
              {keyCount > 1 ? "Default monthly cap per key (USD)" : "Monthly cap (USD)"}
              <Input
                id={monthlyId}
                inputMode="decimal"
                value={monthly}
                onChange={(e) => {
                  setMonthly(e.target.value);
                  setCapsError(null);
                }}
                disabled={pending}
                className="w-36 font-normal tabular-nums"
              />
            </label>
          </div>
          {capsError ? (
            <p role="alert" className="text-sm text-destructive">
              {capsError}
            </p>
          ) : null}
          {notice ? (
            <p role="status" className="text-sm text-success">
              {notice}
            </p>
          ) : null}
          <div>
            <Button type="submit" disabled={pending}>
              {pending ? <Spinner /> : null}
              {pending ? "Saving…" : "Save caps"}
            </Button>
          </div>
        </form>

        <div className="flex flex-col gap-3">
          <h3 className="text-sm font-semibold">Recent runs</h3>
          {usage.runs.length === 0 ? (
            <EmptyState icon={History} description="No collection runs yet." className="py-6" />
          ) : (
            <ScrollStrip className="rounded-lg border">
              <table className="w-full text-left text-sm" data-testid="provider-usage-runs">
                <thead className="bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-medium">When</th>
                    <th className="px-3 py-2 font-medium">Outcome</th>
                    {showKeyColumn ? <th className="px-3 py-2 font-medium">Key</th> : null}
                    <th className="px-3 py-2 text-right font-medium">Estimate</th>
                    <th className="px-3 py-2 text-right font-medium">Actual</th>
                    <th className="px-3 py-2 text-right font-medium">Items</th>
                  </tr>
                </thead>
                <tbody>
                  {usage.runs.map((run, i) => (
                    <tr key={`${run.created_at}-${i}`} className="border-t hover:bg-muted/30">
                      <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(run.created_at)}</td>
                      <td className="px-3 py-2">{runOutcome(run)}</td>
                      {showKeyColumn ? (
                        <td className="px-3 py-2" data-testid="provider-usage-run-key">
                          {runKeyText(run)}
                        </td>
                      ) : null}
                      <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">
                        {formatUsd(run.estimated_cost_usd)}
                      </td>
                      <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">
                        {formatUsd(run.cost_usd)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">{run.items ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollStrip>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
