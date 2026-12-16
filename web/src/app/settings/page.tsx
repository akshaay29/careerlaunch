import type { Metadata } from "next";
import {
  BriefcaseBusiness,
  ChevronRight,
  EyeOff,
  FileText,
  Files,
  KanbanSquare,
  KeyRound,
  LayoutList,
  Radar,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  UserRound,
  Wrench,
} from "lucide-react";
import Link from "next/link";

import { SignOutButton } from "@/components/auth/sign-out-button";
import { PageHeader } from "@/components/ui/page-header";
import { SETTINGS_ACCOUNT_PATH } from "@/lib/account-deletion";
import { FEED_PATH, LISTINGS_PATH, ONBOARDING_PATH, TRACKER_PATH } from "@/lib/auth-paths";
import { SETTINGS_CONSENT_PATH } from "@/lib/consent";
import { SETTINGS_DOCUMENTS_PATH } from "@/lib/documents";
import { SETTINGS_HIDDEN_JOBS_PATH } from "@/lib/hidden-jobs";
import { SETTINGS_ADDED_JOBS_PATH } from "@/lib/manual-listing";
import { SETTINGS_JOB_SOURCES_PATH } from "@/lib/personal-sources";
import { SETTINGS_PREFERENCES_PATH } from "@/lib/preferences";
import { SETTINGS_PROVIDER_KEY_PATH } from "@/lib/provider-key";
import { SETTINGS_RESUMES_PATH } from "@/lib/resumes";
import { SETTINGS_SKILLS_PATH } from "@/lib/skill-profile";

export const metadata: Metadata = { title: "Settings · CareerLaunch" };

const PAGES = [
  {
    href: FEED_PATH,
    icon: Sparkles,
    title: "My feed",
    description: "Listings ranked by how well they match your skills and Preferences.",
  },
  {
    href: LISTINGS_PATH,
    icon: LayoutList,
    title: "Listings",
    description: "Browse jobs and internships from the shared pool.",
  },
  {
    href: TRACKER_PATH,
    icon: KanbanSquare,
    title: "My Tracker",
    description: "Your saved Listings, their Status and upcoming deadlines.",
  },
  {
    href: SETTINGS_ADDED_JOBS_PATH,
    icon: BriefcaseBusiness,
    title: "Jobs you added",
    description: "Delete jobs you added from another site that are not in your Tracker.",
  },
  {
    href: SETTINGS_HIDDEN_JOBS_PATH,
    icon: EyeOff,
    title: "Hidden jobs",
    description: "Jobs you marked “Not interested”. Unhide one to see it in your feed again.",
  },
  {
    href: SETTINGS_CONSENT_PATH,
    icon: ShieldCheck,
    title: "Consent",
    description: "Agree to or withdraw consent for provider runs and the shared pool.",
  },
  {
    href: SETTINGS_PROVIDER_KEY_PATH,
    icon: KeyRound,
    title: "Apify connection",
    description: "Collect fresh LinkedIn jobs with your own Apify account.",
  },
  {
    href: SETTINGS_JOB_SOURCES_PATH,
    icon: Radar,
    title: "Job sources",
    description: "Add Naukri, Wellfound, Indeed or Unstop to your own search. Off until you turn them on.",
  },
  {
    href: SETTINGS_RESUMES_PATH,
    icon: FileText,
    title: "Resumes",
    description: "Upload Resume versions and choose the active one.",
  },
  {
    href: SETTINGS_DOCUMENTS_PATH,
    icon: Files,
    title: "Documents",
    description: "Store cover letters, transcripts and certificates, and download them.",
  },
  {
    href: SETTINGS_SKILLS_PATH,
    icon: Wrench,
    title: "Skill Profile",
    description: "Check the skills read from your Resume and add or remove skills.",
  },
  {
    href: SETTINGS_PREFERENCES_PATH,
    icon: SlidersHorizontal,
    title: "Preferences",
    description: "Roles, locations, eligibility, Match Score threshold, alerts and time zone.",
  },
  {
    href: SETTINGS_ACCOUNT_PATH,
    icon: UserRound,
    title: "Account",
    description: "Delete your account and all of your data.",
  },
];

// Protected by the proxy (signed-out visitors go to /login). Every settings page's "Back"
// link comes here.
export default function SettingsPage() {
  return (
    <>
      <PageHeader
        eyebrow={
          <Link
            className="rounded-md text-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/40"
            href={ONBOARDING_PATH}
          >
            ‹ Onboarding
          </Link>
        }
        title="Settings"
        description="Your profile, consents, files and account."
        actions={<SignOutButton />}
      />
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" data-testid="settings-hub">
        {PAGES.map(({ href, icon: Icon, title, description }) => (
          <li key={href} className="flex">
            <Link
              href={href}
              className="group flex w-full items-start gap-4 rounded-xl border bg-card p-5 shadow-xs outline-none transition-[box-shadow,border-color] hover:border-primary/30 hover:shadow-md focus-visible:ring-3 focus-visible:ring-ring/40"
            >
              <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                <Icon className="size-5" aria-hidden="true" />
              </span>
              <span className="flex min-w-0 flex-1 flex-col gap-1">
                <span className="flex items-center gap-1 font-medium">
                  {title}
                  <ChevronRight
                    className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5"
                    aria-hidden="true"
                  />
                </span>
                <span className="text-sm text-muted-foreground">{description}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}
