import { FileText, KeyRound, ListChecks, Sparkles, type LucideIcon } from "lucide-react";

import type { CSSProperties } from "react";

import { Logo } from "@/components/brand/logo";
import {
  ApifyFeatureLink,
  LandingHeroActions,
  LandingNavActions,
} from "@/components/landing/landing-actions";
import { RevealList } from "@/components/motion/reveal-list";
import { Badge } from "@/components/ui/badge";
import { NOT_AFFILIATED_NOTICE } from "@/lib/listings";
import { enterDelayStyle, staggerDelay } from "@/lib/motion";

/** The hero's pieces rise in one after the other on load. The heading and lead (the LCP
 * candidates) only move, never fade, so they paint at once; the badge and the buttons also fade
 * in. Under reduced motion the text does not animate at all and the rest only fades. */
function heroDelay(index: number): CSSProperties {
  return enterDelayStyle(staggerDelay(index, 70)) as CSSProperties;
}

const FEATURES: ReadonlyArray<{
  icon: LucideIcon;
  title: string;
  description: string;
  apify?: boolean;
}> = [
  {
    icon: Sparkles,
    title: "Ranked feed with explained Match Scores",
    description:
      "Every Listing gets a 0–100 Match Score against your skills and Preferences, with a clear breakdown of why.",
  },
  {
    icon: FileText,
    title: "Skill Profile from your Resume",
    description:
      "Upload your Resume and we read your skills for you. Review them, add what's missing, remove what isn't you.",
  },
  {
    icon: ListChecks,
    title: "Track every application",
    description:
      "Save Listings or add external jobs, move them through each Status and never miss an upcoming deadline.",
  },
  {
    icon: KeyRound,
    title: "Bring your own Apify key",
    description:
      "Add your own Apify key to collect fresh LinkedIn Listings, with per-run and monthly cost caps you set.",
    apify: true,
  },
];

const STEPS: ReadonlyArray<{ title: string; description: string }> = [
  {
    title: "Create your account",
    description: "Sign up with your email and agree to how your data is used.",
  },
  {
    title: "Add your Resume",
    description: "We build your Skill Profile; set roles, locations and a Match Score threshold.",
  },
  {
    title: "Apply to your best matches",
    description: "Open your ranked feed, save the roles you like and track them to an offer.",
  },
];

export default function Home() {
  return (
    <div className="flex min-h-full flex-1 flex-col">
      <header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/70">
        <nav
          aria-label="Main"
          className="mx-auto flex h-14 w-full max-w-[1100px] items-center justify-between gap-4 px-4 sm:px-6"
        >
          <Logo />
          <LandingNavActions />
        </nav>
      </header>

      <main className="flex flex-1 flex-col">
        <section className="relative overflow-hidden border-b">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-[radial-gradient(60%_50%_at_50%_0%,color-mix(in_oklch,var(--primary)_14%,transparent),transparent)]"
          />
          <div className="relative mx-auto flex w-full max-w-[1100px] flex-col items-center gap-6 px-4 py-20 text-center sm:px-6 sm:py-28">
            <Badge variant="brand" className="animate-enter rounded-full px-3 py-1" style={heroDelay(0)}>
              <Sparkles aria-hidden="true" />
              Internships and early-career jobs
            </Badge>
            <h1
              className="max-w-3xl animate-rise text-4xl font-semibold tracking-tight text-balance sm:text-6xl"
              style={heroDelay(1)}
            >
              Land your first role, faster.
            </h1>
            <p
              className="max-w-2xl animate-rise text-base text-pretty text-muted-foreground sm:text-lg"
              style={heroDelay(2)}
            >
              CareerLaunch ranks internships and jobs by how well they match your skills, explains
              every Match Score, and keeps your applications and deadlines in one place.
            </p>
            <div className="w-full animate-enter sm:w-auto" style={heroDelay(3)}>
              <LandingHeroActions />
            </div>
          </div>
        </section>

        <section aria-labelledby="features-title" className="border-b">
          <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-10 px-4 py-16 sm:px-6 sm:py-20">
            <div className="flex flex-col gap-2 text-center">
              <h2 id="features-title" className="text-2xl font-semibold tracking-tight sm:text-3xl">
                Everything you need for the search
              </h2>
              <p className="text-muted-foreground">
                From the first Resume upload to the offer, without the spreadsheet.
              </p>
            </div>
            <RevealList className="grid gap-4 sm:grid-cols-2">
              {FEATURES.map(({ icon: Icon, title, description, apify }, index) => (
                <li
                  key={title}
                  className="card-lift flex flex-col gap-3 rounded-xl border bg-card p-6 shadow-xs hover:border-primary/25 hover:shadow-md has-focus-visible:shadow-md"
                  style={enterDelayStyle(staggerDelay(index, 80)) as CSSProperties}
                >
                  <span className="flex size-10 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                    <Icon className="size-5" aria-hidden="true" />
                  </span>
                  <h3 className="text-lg font-semibold tracking-tight">{title}</h3>
                  <p className="text-sm text-muted-foreground">{description}</p>
                  {apify ? <ApifyFeatureLink /> : null}
                </li>
              ))}
            </RevealList>
          </div>
        </section>

        <section aria-labelledby="how-title" className="border-b bg-muted/40">
          <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-10 px-4 py-16 sm:px-6 sm:py-20">
            <h2 id="how-title" className="text-center text-2xl font-semibold tracking-tight sm:text-3xl">
              How it works
            </h2>
            <ol className="grid gap-6 md:grid-cols-3">
              {STEPS.map((step, index) => (
                <li key={step.title} className="flex gap-4 md:flex-col">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-full border bg-background text-sm font-semibold text-accent-foreground shadow-xs">
                    {index + 1}
                  </span>
                  <div className="flex flex-col gap-1">
                    <h3 className="font-semibold tracking-tight">{step.title}</h3>
                    <p className="text-sm text-muted-foreground">{step.description}</p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
        </section>
      </main>

      <footer>
        <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-3 px-4 py-8 text-sm text-muted-foreground sm:flex-row sm:items-start sm:justify-between sm:px-6">
          <Logo className="text-foreground" />
          <div className="flex max-w-xl flex-col gap-1 sm:text-right">
            <p>{NOT_AFFILIATED_NOTICE}</p>
            <p>
              Privacy: you choose what CareerLaunch may use. Withdraw consent, or delete your
              account and all of its data, at any time from Settings.
            </p>
          </div>
        </div>
      </footer>
    </div>
  );
}
