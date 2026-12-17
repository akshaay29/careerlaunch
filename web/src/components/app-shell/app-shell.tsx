"use client";

import { cn } from "cn";
import {
  CircleUser,
  Compass,
  KanbanSquare,
  LayoutDashboard,
  LayoutList,
  LogOut,
  Menu,
  Settings,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useEffect, useRef, useState, type ReactNode } from "react";

import { useSignOut } from "@/components/auth/sign-out-button";
import { Logo } from "@/components/brand/logo";
import { SpatialAurora } from "@/components/visuals/spatial-aurora";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  DASHBOARD_PATH,
  FEED_PATH,
  LISTINGS_PATH,
  SETTINGS_PATH,
  TRACKER_PATH,
} from "@/lib/auth-paths";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";
import { TOUR_LABEL, TOUR_REPLAY_EVENT, TOUR_REPLAY_HREF } from "@/lib/tour";

const NAV: ReadonlyArray<{ href: string; label: string; icon: LucideIcon }> = [
  { href: DASHBOARD_PATH, label: "Dashboard", icon: LayoutDashboard },
  { href: FEED_PATH, label: "Feed", icon: Sparkles },
  { href: LISTINGS_PATH, label: "Listings", icon: LayoutList },
  { href: TRACKER_PATH, label: "Tracker", icon: KanbanSquare },
];

function isActive(pathname: string | null, href: string): boolean {
  return pathname !== null && (pathname === href || pathname.startsWith(`${href}/`));
}

/** The signed-in email, read from the local session (display only; the API checks auth). */
function useSessionEmail(): string | null {
  const [email, setEmail] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    try {
      getSupabaseBrowserClient()
        .auth.getSession()
        .then(({ data }) => {
          if (active) setEmail(data.session?.user.email ?? null);
        })
        .catch(() => {});
    } catch {
      // No Supabase env (local build): no email to show.
    }
    return () => {
      active = false;
    };
  }, []);
  return email;
}

function DesktopLinks({ pathname }: { pathname: string | null }) {
  return (
    <ul className="hidden items-center gap-1 md:flex">
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = isActive(pathname, href);
        return (
          <li key={href}>
            <Link
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "group relative flex h-8 items-center gap-1.5 rounded-md px-3 text-sm font-medium text-muted-foreground outline-none transition-colors duration-(--duration-fast) hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/40",
                active && "bg-accent text-accent-foreground hover:bg-accent hover:text-accent-foreground",
              )}
              data-tour={href === TRACKER_PATH ? "nav-tracker" : undefined}
            >
              <Icon className="size-4" aria-hidden="true" />
              {label}
              {/* The active indicator: a bar on the header's bottom border that grows in. */}
              <span
                aria-hidden="true"
                className="pointer-events-none absolute inset-x-3 -bottom-3 h-0.5 scale-x-0 rounded-full bg-primary opacity-0 motion-safe:transition-[scale,opacity] motion-safe:duration-(--duration-base) motion-safe:ease-standard group-aria-[current=page]:scale-x-100 group-aria-[current=page]:opacity-100"
              />
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

function ActiveDesktopLinks() {
  return <DesktopLinks pathname={usePathname()} />;
}

function MenuItems({
  email,
  pathname,
  includeNav,
  signOut,
  onTour,
}: {
  email: string | null;
  pathname: string | null;
  includeNav: boolean;
  signOut: ReturnType<typeof useSignOut>;
  /** "Take the tour" was chosen (it starts once the menu has closed). */
  onTour: () => void;
}) {
  return (
    <>
      <DropdownMenuLabel className="truncate">
        {email ? (
          <>
            <span className="block text-[11px] uppercase tracking-wide">Signed in as</span>
            <span className="block truncate text-sm font-medium text-foreground">{email}</span>
          </>
        ) : (
          "Your account"
        )}
      </DropdownMenuLabel>
      <DropdownMenuSeparator />
      {includeNav
        ? NAV.map(({ href, label, icon: Icon }) => (
            <DropdownMenuItem key={href} asChild>
              <Link
                href={href}
                aria-current={isActive(pathname, href) ? "page" : undefined}
                className="aria-[current=page]:bg-accent aria-[current=page]:text-accent-foreground"
              >
                <Icon aria-hidden="true" />
                {label}
              </Link>
            </DropdownMenuItem>
          ))
        : null}
      <DropdownMenuItem asChild>
        <Link
          href={SETTINGS_PATH}
          aria-current={isActive(pathname, SETTINGS_PATH) ? "page" : undefined}
          className="aria-[current=page]:bg-accent aria-[current=page]:text-accent-foreground"
        >
          <Settings aria-hidden="true" />
          Settings
        </Link>
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={onTour} data-testid="take-the-tour">
        <Compass aria-hidden="true" />
        {TOUR_LABEL}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem
        disabled={signOut.pending}
        onSelect={(event) => {
          // Keep the menu open so a failure message stays visible.
          event.preventDefault();
          void signOut.signOut();
        }}
      >
        <LogOut aria-hidden="true" />
        Log out
      </DropdownMenuItem>
      {signOut.error ? (
        <p role="alert" className="px-2 py-1.5 text-sm text-destructive">
          {signOut.error}
        </p>
      ) : null}
    </>
  );
}

function AccountMenus({ pathname }: { pathname: string | null }) {
  const email = useSessionEmail();
  const signOut = useSignOut();
  const router = useRouter();
  // "Take the tour" waits for the menu to close and hand focus back to its trigger, so the
  // tour opens last (and returns focus there when it ends).
  const tourRequested = useRef(false);
  const onTour = () => {
    tourRequested.current = true;
  };
  const onCloseAutoFocus = () => {
    if (!tourRequested.current) return;
    tourRequested.current = false;
    window.setTimeout(() => {
      if (window.location.pathname === DASHBOARD_PATH) {
        window.dispatchEvent(new Event(TOUR_REPLAY_EVENT));
      } else {
        router.push(TOUR_REPLAY_HREF);
      }
    }, 0);
  };
  return (
    <div className="ml-auto flex items-center gap-2">
      <div className="hidden md:block">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="sm"
              className="max-w-56"
              aria-label={email ? `Account menu, ${email}` : "Account menu"}
              data-tour="account-menu"
            >
              <CircleUser aria-hidden="true" />
              <span className="truncate">{email ?? "Account"}</span>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" onCloseAutoFocus={onCloseAutoFocus}>
            <MenuItems
              email={email}
              pathname={pathname}
              includeNav={false}
              signOut={signOut}
              onTour={onTour}
            />
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <div className="md:hidden">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="icon-sm" aria-label="Open menu" data-tour="nav-menu">
              <Menu aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end"
            className="w-[min(18rem,calc(100vw-2rem))]"
            onCloseAutoFocus={onCloseAutoFocus}
          >
            <MenuItems
              email={email}
              pathname={pathname}
              includeNav
              signOut={signOut}
              onTour={onTour}
            />
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  );
}

function ActiveAccountMenus() {
  return <AccountMenus pathname={usePathname()} />;
}

/**
 * The signed-in layout: a sticky top bar (logo, Dashboard / Feed / Listings / Tracker, account menu with
 * Settings and Log out; a compact menu on mobile) and a max-width content container.
 * `usePathname` is read inside <Suspense> so routes with dynamic params still prerender.
 */
export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="relative flex min-h-full flex-1 flex-col bg-background">
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-x-0 top-0 z-0 h-[440px] [mask-image:linear-gradient(to_bottom,black_25%,transparent_100%)]"
      >
        <SpatialAurora variant="ambient" />
      </div>
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-background px-3 py-2 text-sm focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:ring-3 focus:ring-ring/40"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-40 border-b border-border/60 bg-background/65 backdrop-blur-2xl backdrop-saturate-150">
        <nav
          aria-label="Main"
          className="mx-auto flex h-14 w-full max-w-[1140px] items-center gap-4 px-4 sm:gap-6 sm:px-6"
        >
          <Logo href={DASHBOARD_PATH} />
          <Suspense fallback={<DesktopLinks pathname={null} />}>
            <ActiveDesktopLinks />
          </Suspense>
          <Suspense fallback={<AccountMenus pathname={null} />}>
            <ActiveAccountMenus />
          </Suspense>
        </nav>
      </header>
      <main
        id="main"
        className="relative z-10 mx-auto flex w-full max-w-[1140px] min-w-0 flex-1 flex-col gap-8 px-4 py-8 sm:px-6 sm:py-10"
      >
        {children}
      </main>
      <footer className="relative z-10 border-t border-border/60">
        <div className="mx-auto w-full max-w-[1140px] px-4 py-6 text-xs text-muted-foreground sm:px-6">
          CareerLaunch · Find, score and track internships and jobs.
        </div>
      </footer>
    </div>
  );
}
