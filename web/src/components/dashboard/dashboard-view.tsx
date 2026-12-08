"use client";

import { CalendarClock, KanbanSquare, ListChecks, RefreshCw, Sparkles } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";

import { type PreferencesOut, getPreferences } from "@/api";
import { FeedRefreshProvider } from "@/components/feed/feed-refresh-context";
import { DashboardTour } from "@/components/tour/dashboard-tour";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { ONBOARDING_PATH } from "@/lib/auth-paths";
import { greeting, needsOnboarding } from "@/lib/dashboard";

import { CardErrorBoundary } from "./dashboard-card";
import { DeadlinesCard } from "./deadlines-card";
import { RefreshCard } from "./refresh-card";
import { SetupChecklistCard } from "./setup-checklist-card";
import { TopMatchesCard } from "./top-matches-card";
import { TrackerSummaryCard } from "./tracker-summary-card";

const noSubscribe = () => () => {};

/** "Good morning" in the browser's clock; a neutral line while rendering on the server. */
function useGreeting(): string {
  return useSyncExternalStore(
    noSubscribe,
    () => greeting(new Date().getHours()),
    () => "Welcome back",
  );
}

/** Preferences, read once: null when the read failed (the setup checklist reads them again
 * on its Try again). */
type Gate = { kind: "checking" } | { kind: "ready"; preferences: PreferencesOut | null };

/**
 * The signed-in home. A Student who never saved Preferences has not finished onboarding and
 * is sent there; otherwise (or when Preferences can't be read) the cards render, each loading
 * on its own so one failure never blanks the page.
 */
export function DashboardView() {
  const router = useRouter();
  const hello = useGreeting();
  const [gate, setGate] = useState<Gate>({ kind: "checking" });

  useEffect(() => {
    let active = true;
    getPreferences()
      .then(({ data }) => data ?? null)
      .catch(() => null)
      .then((preferences) => {
        if (!active) return;
        if (needsOnboarding(preferences)) router.replace(ONBOARDING_PATH);
        else setGate({ kind: "ready", preferences });
      });
    return () => {
      active = false;
    };
  }, [router]);

  return (
    <FeedRefreshProvider>
      <PageHeader
        title={hello}
        description="Your matches, fresh jobs, applications and deadlines at a glance."
      />
      {gate.kind === "checking" ? (
        <div role="status" className="grid gap-4 md:grid-cols-2" data-testid="dashboard-loading">
          <p className="sr-only">Loading your dashboard…</p>
          {Array.from({ length: 4 }, (_, i) => (
            <div key={i} className="flex flex-col gap-3 rounded-xl border bg-card p-5" aria-hidden="true">
              <Skeleton className="h-4 w-1/3" />
              <Skeleton className="h-4 w-3/4" />
              <Skeleton className="h-4 w-1/2" />
            </div>
          ))}
        </div>
      ) : (
        <div className="grid animate-fade items-start gap-4 md:grid-cols-2" data-testid="dashboard">
          <CardErrorBoundary
            title="Finish setting up"
            icon={ListChecks}
            testId="dashboard-setup"
            what="your setup"
            className="md:col-span-2"
          >
            <SetupChecklistCard preferences={gate.preferences} />
          </CardErrorBoundary>
          <CardErrorBoundary title="Top matches" icon={Sparkles} testId="dashboard-matches" what="your top matches">
            <TopMatchesCard />
          </CardErrorBoundary>
          <div className="flex flex-col gap-4">
            <CardErrorBoundary title="Fresh jobs" icon={RefreshCw} testId="dashboard-refresh" what="your refresh status">
              <RefreshCard />
            </CardErrorBoundary>
            <CardErrorBoundary title="Tracker" icon={KanbanSquare} testId="dashboard-tracker" what="your Tracker summary">
              <TrackerSummaryCard />
            </CardErrorBoundary>
          </div>
          <CardErrorBoundary
            title="Upcoming deadlines"
            icon={CalendarClock}
            testId="dashboard-deadlines"
            what="your deadlines"
          >
            <DeadlinesCard />
          </CardErrorBoundary>
        </div>
      )}
      {/* The tour starts by itself only when Preferences were actually read (it also waits out
          a card showing an error or "session ended": see CardProblem's data-card-problem). */}
      <DashboardTour
        ready={gate.kind === "ready"}
        canAutoStart={gate.kind === "ready" && gate.preferences !== null}
      />
    </FeedRefreshProvider>
  );
}
