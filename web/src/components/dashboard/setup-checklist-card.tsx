"use client";

import { cn } from "cn";
import { ArrowRight, CircleCheck, CircleDashed, CircleHelp, ListChecks } from "lucide-react";
import Link from "next/link";
import { useCallback } from "react";

import {
  type PreferencesOut,
  getProviderKey,
  getSkillProfile,
  listConsents,
} from "@/api";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import {
  type ChecklistItem,
  checklistProgress,
  setupChecklist,
  showChecklist,
} from "@/lib/dashboard";

import { CardSkeleton, DashboardCard, type Load, loadFrom, useCardLoad } from "./dashboard-card";

type Sources = Parameters<typeof setupChecklist>[0];

function okOrNull<T>(load: Load<T>): T | null {
  return load.kind === "ok" ? load.data : null;
}

/** The four sources at once; any one failing leaves only its item "Couldn't check". */
async function fetchSources(preferences: PreferencesOut | null): Promise<Load<Sources>> {
  const [skills, consents, key] = await Promise.all([
    loadFrom(() => getSkillProfile()),
    loadFrom(() => listConsents()),
    loadFrom(() => getProviderKey()),
  ]);
  if ([skills, consents, key].some((l) => l.kind === "signed-out")) return { kind: "signed-out" };
  return {
    kind: "ok",
    data: {
      skillProfile: okOrNull(skills),
      preferences,
      consents: consents.kind === "ok" ? consents.data.purposes : null,
      providerKey: okOrNull(key),
    },
  };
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
 * while a required item is not done (nothing at all once set up).
 */
export function SetupChecklistCard({ preferences }: { preferences: PreferencesOut | null }) {
  const fetcher = useCallback(() => fetchSources(preferences), [preferences]);
  const { load } = useCardLoad(fetcher);

  if (load.kind === "signed-out" || load.kind === "error") return null; // other cards explain
  if (load.kind === "loading") {
    return (
      <DashboardCard title="Finish setting up" icon={ListChecks} testId="dashboard-setup" className="md:col-span-2">
        <CardSkeleton label="Checking your setup…" rows={2} />
      </DashboardCard>
    );
  }
  const items = setupChecklist(load.data);
  if (!showChecklist(items)) return null;
  const progress = checklistProgress(items);
  return (
    <DashboardCard
      title="Finish setting up"
      icon={ListChecks}
      testId="dashboard-setup"
      className="md:col-span-2"
    >
      <div className="flex flex-col gap-1.5">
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
      <ul className="-my-1 flex flex-col divide-y">
        {items.map((item) => (
          <Item key={item.key} item={item} />
        ))}
      </ul>
    </DashboardCard>
  );
}
