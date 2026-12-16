"use client";

import { CalendarClock } from "lucide-react";
import Link from "next/link";

import { type UpcomingDeadlines, listUpcomingDeadlines } from "@/api";
import { Badge } from "@/components/ui/badge";
import { DASHBOARD_DEADLINES, relativeDue } from "@/lib/dashboard";
import { formatDate } from "@/lib/listings";
import {
  DEADLINE_DAYS,
  NO_DEADLINES_MESSAGE,
  deadlineKindLabel,
  trackerPath,
} from "@/lib/tracker";

import { CardProblem, CardSkeleton, DashboardCard, loadFrom, useCardLoad } from "./dashboard-card";

const fetchDeadlines = () =>
  loadFrom<UpcomingDeadlines>(() => listUpcomingDeadlines({ query: { days: DEADLINE_DAYS } }));

/** The next 5 open Applications due within 30 days, soonest first, with relative dates. */
export function DeadlinesCard() {
  const { load, reload, reloading } = useCardLoad(fetchDeadlines);

  let body;
  if (load.kind === "loading") body = <CardSkeleton label="Loading deadlines…" rows={4} />;
  else if (load.kind !== "ok") {
    body = <CardProblem load={load} what="upcoming deadlines" onRetry={reload} busy={reloading} />;
  } else if (load.data.items.length === 0) {
    body = (
      <p className="animate-fade text-sm text-muted-foreground" data-testid="dashboard-deadlines-empty">
        {NO_DEADLINES_MESSAGE}
      </p>
    );
  } else {
    body = (
      <ul className="-my-1 flex animate-fade flex-col divide-y">
        {load.data.items.slice(0, DASHBOARD_DEADLINES).map((item) => (
          <li
            key={`${item.id}-${item.kind}`}
            className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 py-2.5 text-sm"
            data-testid={`dashboard-deadline-${item.kind}`}
          >
            <span className="min-w-0 break-words">
              <Link
                className="font-medium underline-offset-4 hover:text-primary hover:underline"
                href={trackerPath(item.id)}
              >
                {item.title}
              </Link>
              {item.company ? <span className="text-muted-foreground"> · {item.company}</span> : null}
            </span>
            <span className="flex items-center gap-2 text-muted-foreground tabular-nums">
              <span className="text-xs">{deadlineKindLabel(item.kind)}</span>
              {formatDate(item.deadline) ?? item.deadline}
              <Badge variant={item.days_left <= 3 ? "warning" : "muted"}>
                {relativeDue(item.days_left)}
              </Badge>
            </span>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <DashboardCard title="Upcoming deadlines" icon={CalendarClock} testId="dashboard-deadlines">
      {body}
    </DashboardCard>
  );
}
