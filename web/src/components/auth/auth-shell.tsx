import type { ReactNode } from "react";

import { Logo } from "@/components/brand/logo";
import { Skeleton } from "@/components/ui/skeleton";
import { SpatialAurora } from "@/components/visuals/spatial-aurora";
import { SpotlightCard } from "@/components/visuals/spotlight-card";
import { NOT_AFFILIATED_NOTICE } from "@/lib/listings";

/** A centred frosted-glass card over a calm silk-aurora shader, for the public auth pages. */
export function AuthShell({
  title,
  description,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="relative flex min-h-full flex-1 flex-col overflow-hidden bg-background">
      <SpatialAurora variant="auth" />
      <header className="relative z-10 mx-auto flex h-14 w-full max-w-[1140px] items-center px-4 sm:px-6">
        <Logo />
      </header>
      <main className="relative z-10 flex flex-1 items-start justify-center px-4 py-8 sm:items-center sm:py-12">
        <SpotlightCard className="glass-panel flex w-full max-w-[400px] flex-col gap-6 rounded-2xl border bg-card p-6 text-card-foreground sm:p-8">
          <div className="flex flex-col gap-1.5">
            <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
            {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
          </div>
          {children}
        </SpotlightCard>
      </main>
      <footer className="relative z-10 px-4 py-6 text-center text-xs text-muted-foreground">
        {NOT_AFFILIATED_NOTICE}
      </footer>
    </div>
  );
}

/** Placeholder while the auth form (which reads ?next=) streams in. */
export function AuthFormFallback() {
  return (
    <div className="flex flex-col gap-4" aria-hidden="true">
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-10 w-full" />
    </div>
  );
}
