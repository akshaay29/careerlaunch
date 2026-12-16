"use client";

import { Lock, RotateCw } from "lucide-react";
import { useEffect, useState } from "react";

import {
  type PersonalSourceOut,
  getProviderUsage,
  listPersonalSources,
  setPersonalSource,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SkeletonList } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  PRIVATE_NOTE,
  capNote,
  costNote,
  hitLimitNote,
  lastRunLine,
  monthlyEstimate,
  onlyNewJobsPaid,
  refusalMessage,
  usd,
  withSource,
} from "@/lib/personal-sources";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; sources: PersonalSourceOut[] }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchSources(): Promise<Load> {
  try {
    const { data, response } = await listPersonalSources();
    if (data) return { kind: "ok", sources: data.sources };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/**
 * Settings → Job sources (spec-personal-sources): one switch per personal source (Naukri,
 * Wellfound, Unstop), each off until I turn it on, with who pays and the estimated monthly
 * cost. Their jobs are private to me. Text is plain text.
 */
export function PersonalSourcesManager() {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [monthlyCap, setMonthlyCap] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    fetchSources().then((next) => {
      if (active) setLoad(next);
    });
    getProviderUsage()
      .then(({ data }) => {
        if (active && data) setMonthlyCap(Number(data.caps.monthly_usd));
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  async function toggle(source: PersonalSourceOut, enabled: boolean) {
    setBusy(source.source);
    setMessage(null);
    try {
      const { data, error, response } = await setPersonalSource({
        path: { source: source.source },
        body: { enabled },
      });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (data) {
        setLoad((prev) =>
          prev.kind === "ok" ? { ...prev, sources: withSource(prev.sources, data) } : prev,
        );
      } else if (response?.status === 409) {
        const reason = (error as { reason?: string } | undefined)?.reason;
        setMessage(refusalMessage(reason));
      } else {
        setMessage(`Could not change ${source.label}. Try again.`);
      }
    } catch {
      setMessage(`Could not change ${source.label}. Try again.`);
    } finally {
      setBusy(null);
    }
  }

  if (load.kind === "loading") return <SkeletonList label="Loading your job sources…" />;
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
            Could not load your job sources ({load.message}).
          </AlertDescription>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setLoad({ kind: "loading" });
              fetchSources().then(setLoad);
            }}
          >
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        </div>
      </Alert>
    );
  }

  const estimate = monthlyEstimate(load.sources);
  return (
    <section className="flex flex-col gap-4" data-testid="personal-sources">
      <p className="flex items-start gap-2 text-sm text-muted-foreground">
        <Lock className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        {PRIVATE_NOTE}
      </p>
      {message ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription className="text-destructive">{message}</AlertDescription>
        </Alert>
      ) : null}
      <ul className="flex flex-col divide-y overflow-hidden rounded-xl border bg-card shadow-xs">
        {load.sources.map((source) => {
          const id = `personal-source-${source.source}`;
          const last = lastRunLine(source);
          return (
            <li key={source.source} className="flex items-start gap-4 p-4" data-testid={id}>
              <Switch
                id={id + "-switch"}
                checked={source.enabled}
                disabled={busy !== null}
                onCheckedChange={(checked) => void toggle(source, checked)}
                aria-describedby={id + "-note"}
                data-testid={id + "-switch"}
                className="mt-0.5"
              />
              <div className="flex min-w-0 flex-col gap-1">
                <label
                  htmlFor={id + "-switch"}
                  className="flex cursor-pointer items-center gap-2 font-medium"
                >
                  <span>{source.label}</span>
                  <Badge variant={source.paid ? "outline" : "secondary"}>
                    {source.paid ? "Paid, your key" : "Free"}
                  </Badge>
                </label>
                <p id={id + "-note"} className="text-sm text-muted-foreground">
                  {costNote(source)}
                </p>
                {hitLimitNote(source) ? (
                  <p className="text-sm text-warning" data-testid={id + "-hit-limit"}>
                    {hitLimitNote(source)}
                  </p>
                ) : null}
                {source.enabled && last ? (
                  <p className="text-sm text-muted-foreground" data-testid={id + "-last"}>
                    {last}
                  </p>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      <div className="flex flex-col gap-1 text-sm" data-testid="personal-sources-estimate">
        <p>
          Estimated cost of the sources you turned on:{" "}
          <span className="font-medium">at most about {usd(estimate)} a month</span>
          {onlyNewJobsPaid(load.sources) ? " (usually less: only new jobs are paid for)." : "."}
        </p>
        <p
          className={monthlyCap !== null && estimate > monthlyCap ? "text-warning" : "text-muted-foreground"}
          data-testid="personal-sources-cap-note"
        >
          {capNote(estimate, monthlyCap)}
        </p>
      </div>
    </section>
  );
}
