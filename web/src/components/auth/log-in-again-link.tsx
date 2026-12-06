"use client";

import { usePathname } from "next/navigation";
import type { MouseEvent, ReactNode } from "react";

import { loginAgainHref } from "@/lib/auth-paths";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

/**
 * "Log in again", shown when the API answered 401. The browser may still hold a session cookie
 * the API no longer accepts, and the proxy sends a signed-in browser away from /login, so the
 * click first signs out locally (cookies only, no server call), then loads
 * `/login?next=<this page>` (or `next`) with a full page load.
 *
 * It deliberately does NOT clear the add-external-job draft (sessionStorage): this is the same
 * Student logging in again in the same tab, and the form restores the draft afterwards. Only
 * sign-out and account deletion clear it.
 */
export function LogInAgainLink({
  next,
  className = "font-medium text-primary underline underline-offset-4",
  children = "Log in again",
}: {
  /** Where to come back to after logging in; defaults to the current page. */
  next?: string;
  className?: string;
  children?: ReactNode;
}) {
  // The fallback href (new tab, no JS) keeps `next` too: the current path is known on render.
  const pathname = usePathname();
  const href = loginAgainHref(next ?? pathname);

  async function onClick(event: MouseEvent<HTMLAnchorElement>) {
    // Let the browser handle a new tab or window.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    const target = loginAgainHref(
      next ?? `${window.location.pathname}${window.location.search}`,
    );
    try {
      await getSupabaseBrowserClient().auth.signOut({ scope: "local" });
    } catch {
      // No session to clear (or storage blocked): the login page still works.
    }
    window.location.assign(target);
  }

  return (
    <a className={className} href={href} onClick={onClick}>
      {children}
    </a>
  );
}
