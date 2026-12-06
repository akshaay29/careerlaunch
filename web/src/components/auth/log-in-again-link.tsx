"use client";

import type { MouseEvent, ReactNode } from "react";

import { LOGIN_PATH, loginAgainHref } from "@/lib/auth-paths";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

/**
 * "Log in again", shown when the API answered 401. The browser may still hold a session cookie
 * the API no longer accepts, and the proxy sends a signed-in browser away from /login, so the
 * click first signs out locally (cookies only, no server call), then loads
 * `/login?next=<this page>` (or `next`) with a full page load.
 */
export function LogInAgainLink({
  next,
  className = "underline",
  children = "Log in again",
}: {
  /** Where to come back to after logging in; defaults to the current page. */
  next?: string;
  className?: string;
  children?: ReactNode;
}) {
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
    <a className={className} href={next ? loginAgainHref(next) : LOGIN_PATH} onClick={onClick}>
      {children}
    </a>
  );
}
