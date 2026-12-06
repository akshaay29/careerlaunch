"use client";

import { cn } from "cn";
import { ArrowLeft, ArrowRight, Check, LayoutList, PartyPopper, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PreferencesEditor } from "@/components/preferences/preferences-editor";
import { ResumeManager } from "@/components/resumes/resume-manager";
import { SkillProfileEditor } from "@/components/skills/skill-profile-editor";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FEED_PATH, LISTINGS_PATH, SETTINGS_PATH } from "@/lib/auth-paths";
import { SETTINGS_CONSENT_PATH } from "@/lib/consent";
import { SETTINGS_PREFERENCES_PATH } from "@/lib/preferences";
import { SETTINGS_RESUMES_PATH } from "@/lib/resumes";
import { SETTINGS_SKILLS_PATH } from "@/lib/skill-profile";

import { ConsentPanel } from "./consent-panel";

type Step = "consent" | "resume" | "skills" | "preferences" | "done";

const STEPS: ReadonlyArray<{ step: Step; label: string }> = [
  { step: "consent", label: "Consent" },
  { step: "resume", label: "Resume" },
  { step: "skills", label: "Skills" },
  { step: "preferences", label: "Preferences" },
  { step: "done", label: "Done" },
];

const linkClass = "font-medium text-primary underline-offset-4 hover:underline";

/** Consent → Resume → Skills → Preferences → Done, with the current step marked. */
function StepIndicator({ current }: { current: Step }) {
  const currentIndex = STEPS.findIndex((s) => s.step === current);
  return (
    <nav aria-label="Onboarding progress">
      <ol className="flex items-center gap-1.5 sm:gap-2">
        {STEPS.map(({ step, label }, index) => {
          const state =
            index < currentIndex ? "complete" : index === currentIndex ? "current" : "upcoming";
          return (
            <li
              key={step}
              className="flex min-w-0 flex-1 items-center gap-1.5 sm:gap-2"
              aria-current={state === "current" ? "step" : undefined}
            >
              <span
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold",
                  state === "complete" && "border-primary bg-primary text-primary-foreground",
                  state === "current" && "border-primary bg-accent text-accent-foreground",
                  state === "upcoming" && "bg-background text-muted-foreground",
                )}
              >
                {state === "complete" ? <Check className="size-3.5" aria-hidden="true" /> : index + 1}
              </span>
              <span
                className={cn(
                  "truncate text-xs font-medium sm:text-sm",
                  state === "current" ? "text-foreground" : "text-muted-foreground",
                  state !== "current" && "sr-only sm:not-sr-only",
                )}
              >
                {label}
                <span className="sr-only">
                  {state === "complete" ? " (done)" : state === "current" ? " (current step)" : ""}
                </span>
              </span>
              {index < STEPS.length - 1 ? (
                <span
                  aria-hidden="true"
                  className={cn(
                    "h-px min-w-3 flex-1",
                    index < currentIndex ? "bg-primary" : "bg-border",
                  )}
                />
              ) : null}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

function StepHeading({
  eyebrow,
  title,
  children,
}: {
  eyebrow?: string;
  title: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      {eyebrow ? (
        <p className="text-xs font-medium tracking-wide text-accent-foreground uppercase">
          {eyebrow}
        </p>
      ) : null}
      <h2 className="text-lg font-semibold tracking-tight sm:text-xl">{title}</h2>
      {children ? <p className="text-sm text-muted-foreground">{children}</p> : null}
    </div>
  );
}

/**
 * Onboarding: step 1 consent, step 2 Resume, step 3 Skill Profile, step 4 Preferences, then
 * the "You're set up" screen. Consent is optional here (the gate blocks the work itself, not
 * the UI), so "Continue" always proceeds; Preferences start pre-filled with the defaults, so
 * "Save and finish" needs no input. The step state lives here.
 */
export function OnboardingConsentStep() {
  const [step, setStep] = useState<Step>("consent");
  return (
    <div className="flex flex-col gap-8">
      <StepIndicator current={step} />
      <StepBody step={step} setStep={setStep} />
    </div>
  );
}

function StepBody({ step, setStep }: { step: Step; setStep: (step: Step) => void }) {

  if (step === "done") {
    return (
      <div className="flex flex-col gap-6" data-testid="onboarding-done">
        <div className="flex items-start gap-4">
          <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-success/15 text-success">
            <PartyPopper className="size-5" aria-hidden="true" />
          </span>
          <StepHeading title={"You're set up"}>
            Your Resume, skills and Preferences are saved.
          </StepHeading>
        </div>
        <Card>
          <CardHeader>
            <CardTitle as="h3">Your ranked feed is ready</CardTitle>
            <CardDescription>
              See Listings ranked by how well they match your skills and Preferences.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Button asChild>
              <Link href={FEED_PATH} data-testid="onboarding-open-feed">
                <Sparkles aria-hidden="true" />
                Open my feed
              </Link>
            </Button>
            <Button asChild variant="outline">
              <Link href={LISTINGS_PATH} data-testid="onboarding-browse-listings">
                <LayoutList aria-hidden="true" />
                Browse Listings
              </Link>
            </Button>
          </CardContent>
        </Card>
        <div className="flex flex-col gap-1 text-sm text-muted-foreground">
          <p>Adding your own Apify Provider Key comes later, and it is optional.</p>
          <p>
            You can change anything in{" "}
            <Link className={linkClass} href={SETTINGS_PATH}>
              Settings
            </Link>
            .
          </p>
        </div>
      </div>
    );
  }

  if (step === "preferences") {
    return (
      <div className="flex flex-col gap-6" data-testid="onboarding-preferences">
        <StepHeading eyebrow="Step 4 · Preferences" title={"Tell us what you're looking for"}>
            Everything here is optional and the defaults are filled in, so you can finish
            right away. You can change these later in{" "}
            <Link className={linkClass} href={SETTINGS_PREFERENCES_PATH}>
              Settings › Preferences
            </Link>
            .
        </StepHeading>
        <PreferencesEditor submitLabel="Save and finish" onSaved={() => setStep("done")} />
        <div>
          <Button type="button" variant="ghost" onClick={() => setStep("skills")}>
            <ArrowLeft aria-hidden="true" />
            Back to skills
          </Button>
        </div>
      </div>
    );
  }

  if (step === "skills") {
    return (
      <div className="flex flex-col gap-6" data-testid="onboarding-skills">
        <StepHeading eyebrow="Step 3 · Skill Profile" title="Check your skills">
            These skills were read from your active Resume. Remove any that are wrong and add
            any that are missing. You can change them later in{" "}
            <Link className={linkClass} href={SETTINGS_SKILLS_PATH}>
              Settings › Skills
            </Link>
            .
        </StepHeading>
        <SkillProfileEditor />
        <div className="flex flex-wrap justify-between gap-2 border-t pt-6">
          <Button type="button" variant="ghost" onClick={() => setStep("resume")}>
            <ArrowLeft aria-hidden="true" />
            Back to Resume
          </Button>
          <Button
            type="button"
            onClick={() => setStep("preferences")}
            data-testid="onboarding-continue-preferences"
          >
            Continue
            <ArrowRight aria-hidden="true" />
          </Button>
        </div>
      </div>
    );
  }

  if (step === "resume") {
    return (
      <div className="flex flex-col gap-6" data-testid="onboarding-resume">
        <StepHeading eyebrow="Step 2 · Resume" title="Add your Resume">
            Upload the Resume you want CareerLaunch to use. You can add more versions and change
            the active one later in{" "}
            <Link className={linkClass} href={SETTINGS_RESUMES_PATH}>
              Settings › Resumes
            </Link>
            .
        </StepHeading>
        <ResumeManager />
        <div className="flex flex-wrap justify-between gap-2 border-t pt-6">
          <Button type="button" variant="ghost" onClick={() => setStep("consent")}>
            <ArrowLeft aria-hidden="true" />
            Back to consent
          </Button>
          <Button
            type="button"
            onClick={() => setStep("skills")}
            data-testid="onboarding-continue-skills"
          >
            Continue
            <ArrowRight aria-hidden="true" />
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <StepHeading eyebrow="Step 1 · Consent" title="How CareerLaunch may use your data">
        Read each item and choose &ldquo;I agree&rdquo; for the ones you accept. Both are
        optional, and you can change them later in{" "}
        <Link className={linkClass} href={SETTINGS_CONSENT_PATH}>
          Settings › Consent
        </Link>
        .
      </StepHeading>
      <ConsentPanel />
      <div className="flex justify-end border-t pt-6">
        <Button type="button" onClick={() => setStep("resume")} data-testid="onboarding-continue">
          Continue
          <ArrowRight aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}
