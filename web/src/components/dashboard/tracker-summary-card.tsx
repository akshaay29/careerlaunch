"use client";

import { ArrowRight, KanbanSquare, Send } from "lucide-react";
import Link from "next/link";
import type { CSSProperties } from "react";

import { type ApplicationSummary, getApplicationSummary } from "@/api";
import { StatusBadge } from "@/components/tracker/status-badge";
import { Button } from "@/components/ui/button";
import { appliedThisWeekText, summaryLinks } from "@/lib/dashboard";
import { trackerViewHref } from "@/lib/board";
import { enterDelayStyle, staggerDelay } from "@/lib/motion";
import { EMPTY_FILTERS } from "@/lib/tracker";

import { CardProblem, CardSkeleton, DashboardCard, loadFrom, useCardLoad } from "./dashboard-card";

const fetchSummary = () => loadFrom<ApplicationSummary>(() => getApplicationSummary());

/** How many Applications are in each Status (each a link to its board column) and how many
 * were applied to this week. */
export function TrackerSummaryCard() {
  const { load, reload, reloading } = useCardLoad(fetchSummary);

  let body;
  if (load.kind === "loading") body = <CardSkeleton label="Loading your Tracker summary…" rows={4} />;
  else if (load.kind !== "ok") {
    body = <CardProblem load={load} what="your Tracker summary" onRetry={reload} busy={reloading} />;
  } else {
    const { total, applied_last_7_days: applied } = load.data;
    body = (
      <>
        <p className="flex animate-fade items-center gap-2 text-sm" data-testid="dashboard-applied-week">
          <Send className="size-4 text-accent-foreground" aria-hidden="true" />
          <span className="font-medium">{appliedThisWeekText(applied)}</span>
        </p>
        {total === 0 ? (
          <p className="text-sm text-muted-foreground">
            Nothing tracked yet. Save a Listing from your feed to start.
          </p>
        ) : null}
        <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {summaryLinks(load.data).map((link, index) => (
            <li
              key={link.status}
              className="animate-enter"
              style={enterDelayStyle(staggerDelay(index)) as CSSProperties}
            >
              <Link
                href={link.href}
                className="flex items-center justify-between gap-2 rounded-lg border bg-background px-3 py-2 text-sm outline-none transition-colors duration-(--duration-fast) hover:border-primary/40 hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/40 motion-safe:active:scale-[0.98]"
                data-testid={`dashboard-count-${link.status}`}
              >
                <StatusBadge status={link.status} />
                <span className="font-semibold tabular-nums">
                  {link.count}
                  <span className="sr-only"> {link.label}, open its board column</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </>
    );
  }

  return (
    <DashboardCard
      title="Tracker"
      icon={KanbanSquare}
      testId="dashboard-tracker"
      action={
        <Button asChild variant="ghost" size="sm">
          <Link href={trackerViewHref(EMPTY_FILTERS, "board")}>
            Open board
            <ArrowRight aria-hidden="true" />
          </Link>
        </Button>
      }
    >
      {body}
    </DashboardCard>
  );
}
