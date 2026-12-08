// Next 16 proxy (formerly middleware): refreshes the Supabase session cookie on every page
// request and applies the auth redirects. Authorization itself is enforced by the API.
import { createServerClient } from "@supabase/ssr";
import { type NextRequest, NextResponse } from "next/server";

import { isProtectedPath, LOGIN_PATH, signedInRedirect } from "@/lib/auth-paths";
import { hasSupabaseEnv, supabaseEnv } from "@/lib/supabase/env";

export async function proxy(request: NextRequest) {
  let response = NextResponse.next({ request });
  if (!hasSupabaseEnv()) return response;

  const { url, anonKey } = supabaseEnv();
  const supabase = createServerClient(url, anonKey, {
    cookies: {
      getAll() {
        return request.cookies.getAll();
      },
      setAll(cookiesToSet, headers) {
        cookiesToSet.forEach(({ name, value }) => request.cookies.set(name, value));
        response = NextResponse.next({ request });
        cookiesToSet.forEach(({ name, value, options }) =>
          response.cookies.set(name, value, options),
        );
        Object.entries(headers ?? {}).forEach(([key, value]) => response.headers.set(key, value));
      },
    },
  });

  // Verifies the access token (refreshing it if needed). Do not run code between creating the
  // client and this call.
  const { data } = await supabase.auth.getClaims();
  const signedIn = Boolean(data?.claims?.sub);
  const { pathname, search } = request.nextUrl;

  const redirectTo = (target: URL) => {
    const redirect = NextResponse.redirect(target);
    // Keep any refreshed session cookies.
    response.cookies.getAll().forEach((cookie) => redirect.cookies.set(cookie));
    return redirect;
  };

  if (!signedIn && isProtectedPath(pathname)) {
    const target = request.nextUrl.clone();
    target.pathname = LOGIN_PATH;
    target.search = `?next=${encodeURIComponent(pathname + search)}`;
    return redirectTo(target);
  }
  // The landing page and the guest-only pages send a signed-in user on (home, or a safe
  // `?next=` from /login and /signup).
  const destination = signedIn ? signedInRedirect(pathname, search) : null;
  if (destination !== null) {
    // `destination` is a same-origin path (safeNextPath), resolved against this request.
    return redirectTo(new URL(destination, request.nextUrl.origin));
  }
  return response;
}

export const config = {
  matcher: [
    // Every page except Next internals and static files.
    "/((?!_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)",
  ],
};
