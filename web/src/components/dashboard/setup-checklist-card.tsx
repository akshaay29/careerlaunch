"use client";

import { cn } from "cn";
import { ArrowRight, CircleCheck, CircleDashed, CircleHelp, ListChecks, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useRef } from "react";

import {
  type PreferencesOut,
  getPreferences,
  listProviderKeys,
  getSkillProfile,
  listConsents,
} from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Spinner } from "@/components/ui/spinner";
import {
  type ChecklistItem,
  checklistDisplay,
  checklistProgress,
  hasUnknown,
  setupChecklist,
} from "@/lib/dashboard";

import { CardSkeleton, DashboardCard, type Load, loadFrom, useCardLoad } from "./dashboard-card";

type Sources = Parameters<typeof setupChecklist>[0];

function okOrNull<T>(load: Load<T>): T | null {
  return load.kind === "ok" ? load.data : null;
}

/** The sources at once; any one failing leaves only its item "Couldn't check". Preferences
 * are read again only when the dashboard's read of them failed (`known` null). */
async function fetchSources(known: Pick<PreferencesOut, "saved"> | null): Promise<Load<Sources>> {
  const [skills, consents, key, prefs] = await Promise.all([
    loadFrom(() => getSkillProfile()),
    loadFrom(() => listConsents()),
    loadFrom(() => listProviderKeys()),
    known !== null
      ? Promise.resolve<Load<Pick<PreferencesOut, "saved">>>({ kind: "ok", data: known })
      : loadFrom(() => getPreferences()),
  ]);
  if ([skills, consents, key, prefs].some((l) => l.kind === "signed-out")) {
    return { kind: "signed-out" };
  }
  return {
    kind: "ok",
    data: {
      skillProfile: okOrNull(skills),
      preferences: okOrNull(prefs),
      consents: consents.kind === "ok" ? consents.data.purposes : null,
      // Connected means a key a run can use (spec-apify-key-pool), not just the first key.
      providerKey:
        key.kind === "ok"
          ? {
              has_key: key.data.keys.length > 0,
              needs_reentry: false,
              usable: key.data.usable_keys > 0,
            }
          : null,
    },
  };
}

function TryAgain({ onClick, busy }: { onClick: () => void; busy: boolean }) {
  return (
    <Button type="button" variant="outline" size="sm" disabled={busy} onClick={onClick}>
      {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
      {busy ? "Checking…" : "Try again"}
    </Button>
  );
}

const ICONS = { done: CircleCheck, todo: CircleDashed, unknown: CircleHelp } as const;
const STATE_TEXT = { done: "Done", todo: "To do", unknown: "Couldn't check" } as const;

function Item({ item }: { item: ChecklistItem }) {
  const Icon = ICONS[item.state];
  return (
    <li className="flex items-start gap-3 py-2.5">
      <Icon
        className={cn(
          "mt-0.5 size-4 shrink-0",
          item.state === "done" ? "text-success" : "text-muted-foreground",
        )}
        aria-hidden="true"
      />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
          <Link
            href={item.href}
            className={cn(
              "underline-offset-4 hover:text-primary hover:underline",
              item.state === "done" && "text-muted-foreground",
            )}
          >
            {item.label}
          </Link>
          {item.optional ? <Badge variant="outline">Optional</Badge> : null}
          <span className="sr-only">: {STATE_TEXT[item.state]}</span>
        </p>
        {item.state === "done" ? null : (
          <p className="text-xs text-muted-foreground">
            {item.state === "unknown" ? "Couldn't check this right now. " : null}
            {item.description}
          </p>
        )}
      </div>
      {item.state === "done" ? null : (
        <ArrowRight className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      )}
    </li>
  );
}

/**
 * "Finish setting up": Skill Profile, Preferences, consent and the optional Apify connection,
 * each linking to its settings page, with a progress bar over the required ones. Rendered only
 * while a required item is known to be to do (nothing at all once set up). When the only
 * items left are ones that could not be checked, a small line with Try again replaces it. Try
 * again re-reads every failed source, Preferences included when the dashboard's read failed.
 */
export function SetupChecklistCard({ preferences }: { preferences: PreferencesOut | null }) {
  // The newest Preferences read (the dashboard's, or a successful re-read here).
  const known = useRef<Pick<PreferencesOut, "saved"> | null>(preferences);
  const fetcher = useCallback(async () => {
    const next = await fetchSources(known.current);
    if (next.kind === "ok" && next.data.preferences) known.current = next.data.preferences;
    return next;
  }, []);
  const { load, reload, reloading } = useCardLoad(fetcher);

  if (load.kind === "signed-out" || load.kind === "error") return null; // other cards explain
  if (load.kind === "loading") {
    return (
      <DashboardCard title="Finish setting up" icon={ListChecks} testId="dashboard-setup" className="md:col-span-2">
        <CardSkeleton label="Checking your setup…" rows={2} />
      </DashboardCard>
    );
  }
  const items = setupChecklist(load.data);
  const display = checklistDisplay(items);
  if (display === "hidden") return null;
  if (display === "retry") {
    return (
      <div
        className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground md:col-span-2"
        data-testid="dashboard-setup-retry"
      >
        <p role="status">Couldn&apos;t check your setup right now.</p>
        <TryAgain onClick={reload} busy={reloading} />
      </div>
    );
  }
  const progress = checklistProgress(items);
  return (
    <DashboardCard
      title="Finish setting up"
      icon={ListChecks}
      testId="dashboard-setup"
      className="md:col-span-2"
      tour="setup"
    >
      <div className="flex animate-fade flex-col gap-1.5">
        <p className="text-sm text-muted-foreground" id="dashboard-setup-progress">
          {progress.done} of {progress.total} required steps done
        </p>
        <Progress
          value={progress.percent}
          role="progressbar"
          aria-labelledby="dashboard-setup-progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={progress.percent}
        />
      </div>
      <ul className="-my-1 flex animate-fade flex-col divide-y">
        {items.map((item) => (
          <Item key={item.key} item={item} />
        ))}
      </ul>
      {hasUnknown(items) ? (
        <div>
          <TryAgain onClick={reload} busy={reloading} />
        </div>
      ) : null}
    </DashboardCard>
  );
}
