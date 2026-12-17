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
import { HeroGlassPrism } from "@/components/visuals/hero-glass-prism";
import { MatchScoreRing } from "@/components/visuals/match-score-ring";
import { SpatialAurora } from "@/components/visuals/spatial-aurora";
import { SpotlightCard } from "@/components/visuals/spotlight-card";
import { NOT_AFFILIATED_NOTICE } from "@/lib/listings";
import { enterDelayStyle, staggerDelay } from "@/lib/motion";

/** The hero's pieces rise in one after the other on load. The heading and lead (the LCP
 * candidates) only move, never fade, so they paint at once; the badge and the buttons also fade
 * in. Under reduced motion the text does not animate at all and the rest only fades. */
function heroDelay(index: number): CSSProperties {
  return enterDelayStyle(staggerDelay(index, 70)) as CSSProperties;
}

type FeaturePreviewKind = "score" | "skills" | "tracker" | "apify";

const FEATURES: ReadonlyArray<{
  icon: LucideIcon;
  title: string;
  description: string;
  preview: FeaturePreviewKind;
  apify?: boolean;
}> = [
  {
    icon: Sparkles,
    title: "Ranked feed with explained Match Scores",
    description:
      "Every Listing gets a 0–100 Match Score against your skills and Preferences, with a clear breakdown of why.",
    preview: "score",
  },
  {
    icon: FileText,
    title: "Skill Profile from your Resume",
    description:
      "Upload your Resume and we read your skills for you. Review them, add what's missing, remove what isn't you.",
    preview: "skills",
  },
  {
    icon: ListChecks,
    title: "Track every application",
    description:
      "Save Listings or add external jobs, move them through each Status and never miss an upcoming deadline.",
    preview: "tracker",
  },
  {
    icon: KeyRound,
    title: "Bring your own Apify key",
    description:
      "Add your own Apify key to collect fresh LinkedIn Listings, with per-run and monthly cost caps you set.",
    preview: "apify",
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

function FeaturePreview({ kind }: { kind: FeaturePreviewKind }) {
  if (kind === "score") {
    return (
      <div
        aria-hidden="true"
        className="mt-2 flex items-center gap-4 rounded-xl border border-border/70 bg-background/45 p-3.5"
      >
        <MatchScoreRing score={92} size={54} strokeWidth={4.5} />
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium text-foreground">Skills overlap</span>
            <span className="tabular-nums text-muted-foreground">48 / 50</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-foreground/10">
            <div className="h-full w-[94%] rounded-full bg-gradient-to-r from-primary to-info" />
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium text-foreground">Location &amp; level</span>
            <span className="tabular-nums text-muted-foreground">44 / 50</span>
          </div>
        </div>
      </div>
    );
  }
  if (kind === "skills") {
    return (
      <div
        aria-hidden="true"
        className="mt-2 flex flex-wrap gap-1.5 rounded-xl border border-border/70 bg-background/45 p-3.5"
      >
        {["TypeScript", "React", "Python", "PostgreSQL", "System Design"].map((skill) => (
          <span
            key={skill}
            className="rounded-full border border-border/80 bg-card/80 px-2.5 py-0.5 text-xs font-medium text-foreground/90"
          >
            {skill}
          </span>
        ))}
      </div>
    );
  }
  if (kind === "tracker") {
    return (
      <div
        aria-hidden="true"
        className="mt-2 grid grid-cols-3 gap-2 rounded-xl border border-border/70 bg-background/45 p-3.5 text-xs"
      >
        <div className="flex flex-col gap-0.5 rounded-lg bg-card/75 px-2.5 py-1.5">
          <span className="text-muted-foreground">Applied</span>
          <span className="font-semibold tabular-nums text-foreground">6</span>
        </div>
        <div className="flex flex-col gap-0.5 rounded-lg bg-card/75 px-2.5 py-1.5">
          <span className="text-muted-foreground">Interview</span>
          <span className="font-semibold tabular-nums text-info">2</span>
        </div>
        <div className="flex flex-col gap-0.5 rounded-lg bg-card/75 px-2.5 py-1.5">
          <span className="text-muted-foreground">Offer</span>
          <span className="font-semibold tabular-nums text-success">1</span>
        </div>
      </div>
    );
  }
  return (
    <div
      aria-hidden="true"
      className="mt-2 flex items-center justify-between rounded-xl border border-border/70 bg-background/45 px-3.5 py-2.5 text-xs"
    >
      <span className="text-muted-foreground">Monthly spend cap</span>
      <span className="font-medium tabular-nums text-foreground">$5.00 max · Encrypted</span>
    </div>
  );
}

export default function Home() {
  return (
    <div className="flex min-h-full flex-1 flex-col">
      <header className="sticky top-0 z-40 border-b border-border/60 bg-background/65 backdrop-blur-2xl backdrop-saturate-150">
        <nav
          aria-label="Main"
          className="mx-auto flex h-14 w-full max-w-[1140px] items-center justify-between gap-4 px-4 sm:px-6"
        >
          <Logo />
          <LandingNavActions />
        </nav>
      </header>

      <main className="flex flex-1 flex-col">
        <section className="relative overflow-hidden border-b border-border/60">
          <SpatialAurora variant="hero" />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-background to-transparent"
          />

          <div className="relative mx-auto grid w-full max-w-[1140px] items-center gap-10 px-4 py-16 sm:px-6 sm:py-24 lg:grid-cols-[1.12fr_0.88fr] lg:py-28">
            <div className="flex flex-col items-center gap-6 text-center lg:items-start lg:text-left">
              <Badge
                variant="brand"
                className="animate-enter rounded-full border-border/80 bg-card/70 px-3.5 py-1 backdrop-blur-md"
                style={heroDelay(0)}
              >
                <Sparkles aria-hidden="true" />
                Internships and early-career jobs
              </Badge>
              <h1
                className="text-apple-display max-w-2xl animate-rise text-4xl font-semibold text-balance sm:text-6xl lg:text-[4rem] lg:leading-[1.05]"
                style={heroDelay(1)}
              >
                Land your first role, faster.
              </h1>
              <p
                className="max-w-xl animate-rise text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg"
                style={heroDelay(2)}
              >
                CareerLaunch ranks internships and jobs by how well they match your skills, explains
                every Match Score, and keeps your applications and deadlines in one place.
              </p>
              <div className="w-full animate-enter sm:w-auto" style={heroDelay(3)}>
                <LandingHeroActions />
              </div>
              <p
                className="animate-enter text-xs tracking-wide text-muted-foreground/80"
                style={heroDelay(4)}
              >
                Interactive glass prism · Drag to inspect
              </p>
            </div>

            <div className="relative mx-auto flex h-[290px] w-full max-w-[440px] items-center justify-center sm:h-[360px] lg:h-[430px]">
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-6 rounded-full bg-[radial-gradient(circle,color-mix(in_oklch,var(--primary)_22%,transparent),transparent_68%)] blur-2xl"
              />
              <HeroGlassPrism className="h-full w-full" />
            </div>
          </div>
        </section>

        <section aria-labelledby="features-title" className="border-b border-border/60">
          <div className="mx-auto flex w-full max-w-[1140px] flex-col gap-12 px-4 py-18 sm:px-6 sm:py-24">
            <div className="mx-auto flex max-w-2xl flex-col gap-3 text-center">
              <h2
                id="features-title"
                className="text-apple-display text-3xl font-semibold sm:text-4xl"
              >
                Everything you need for the search
              </h2>
              <p className="text-base text-muted-foreground sm:text-lg">
                From the first Resume upload to the offer, without the spreadsheet.
              </p>
            </div>
            <RevealList className="grid gap-5 sm:grid-cols-2">
              {FEATURES.map(({ icon: Icon, title, description, preview, apify }, index) => (
                <SpotlightCard
                  as="li"
                  key={title}
                  className="card-lift glass-panel flex flex-col gap-3.5 rounded-2xl border bg-card p-6 hover:border-foreground/20 has-focus-visible:border-foreground/20 sm:p-7"
                  style={enterDelayStyle(staggerDelay(index, 80)) as CSSProperties}
                >
                  <span className="flex size-10 items-center justify-center rounded-xl border border-border/80 bg-background/60 text-foreground shadow-xs">
                    <Icon className="size-4.5" aria-hidden="true" />
                  </span>
                  <div className="flex flex-col gap-1.5">
                    <h3 className="text-lg font-semibold tracking-tight">{title}</h3>
                    <p className="text-sm leading-relaxed text-muted-foreground">{description}</p>
                  </div>
                  <FeaturePreview kind={preview} />
                  {apify ? <ApifyFeatureLink /> : null}
                </SpotlightCard>
              ))}
            </RevealList>
          </div>
        </section>

        <section aria-labelledby="how-title" className="border-b border-border/60 bg-muted/25">
          <div className="mx-auto flex w-full max-w-[1140px] flex-col gap-12 px-4 py-18 sm:px-6 sm:py-24">
            <h2
              id="how-title"
              className="text-apple-display text-center text-3xl font-semibold sm:text-4xl"
            >
              How it works
            </h2>
            <ol className="grid gap-5 md:grid-cols-3">
              {STEPS.map((step, index) => (
                <SpotlightCard
                  as="li"
                  key={step.title}
                  className="glass-panel flex gap-4 rounded-2xl border bg-card p-6 md:flex-col"
                >
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-full border border-border/80 bg-background/70 text-sm font-semibold tabular-nums text-foreground shadow-xs">
                    {index + 1}
                  </span>
                  <div className="flex flex-col gap-1.5">
                    <h3 className="font-semibold tracking-tight">{step.title}</h3>
                    <p className="text-sm leading-relaxed text-muted-foreground">
                      {step.description}
                    </p>
                  </div>
                </SpotlightCard>
              ))}
            </ol>
          </div>
        </section>
      </main>

      <footer>
        <div className="mx-auto flex w-full max-w-[1140px] flex-col gap-3 px-4 py-10 text-sm text-muted-foreground sm:flex-row sm:items-start sm:justify-between sm:px-6">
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
