// Build-time pieces of next.config.ts, kept here (plain TypeScript, no Next imports) so
// `npm test` can check them.

/** The Next.js build phase (`PHASE_PRODUCTION_BUILD` in next/constants). */
export const PRODUCTION_BUILD_PHASE = "phase-production-build";

/**
 * Security headers sent on every route. The CSP has no `script-src` on purpose: Next's
 * runtime uses inline scripts, which a script policy without nonces would block.
 */
export const SECURITY_HEADERS: ReadonlyArray<{ key: string; value: string }> = [
  {
    key: "Content-Security-Policy",
    value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'",
  },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

/** Every path, the root included. */
export const ALL_ROUTES = "/:path*";

/** Public env values a production (Vercel) build inlines; without them the app cannot work. */
export const REQUIRED_PRODUCTION_ENV = [
  "NEXT_PUBLIC_API_URL",
  "NEXT_PUBLIC_SUPABASE_URL",
  "NEXT_PUBLIC_SUPABASE_ANON_KEY",
] as const;

type Env = Readonly<Record<string, string | undefined>>;

/** Public URLs a production build must point at a real https host (never localhost). */
export const HTTPS_PRODUCTION_ENV = ["NEXT_PUBLIC_API_URL", "NEXT_PUBLIC_SUPABASE_URL"] as const;

/** The required keys that are unset or blank, only when `VERCEL_ENV` is `production`. */
export function missingProductionEnv(env: Env): string[] {
  if (env.VERCEL_ENV !== "production") return [];
  return REQUIRED_PRODUCTION_ENV.filter((key) => !env[key]?.trim());
}

function isLocalHost(host: string): boolean {
  const h = host.replace(/^\[|\]$/g, "").toLowerCase();
  return (
    h === "localhost" || h.endsWith(".localhost") || h === "::1" || h === "0.0.0.0" ||
    /^127\./.test(h)
  );
}

/** The URL keys that are set but not https or point at localhost (production only). */
export function insecureProductionEnv(env: Env): string[] {
  if (env.VERCEL_ENV !== "production") return [];
  return HTTPS_PRODUCTION_ENV.filter((key) => {
    const value = env[key]?.trim();
    if (!value) return false; // reported as missing
    try {
      const url = new URL(value);
      return url.protocol !== "https:" || isLocalHost(url.hostname);
    } catch {
      return true;
    }
  });
}

/**
 * Fail a Vercel production build that is missing a required public env value. Local builds
 * and CI (no `VERCEL_ENV=production`) are never affected.
 */
export function assertProductionEnv(env: Env): void {
  const missing = missingProductionEnv(env);
  const insecure = insecureProductionEnv(env);
  const problems = [
    ...(missing.length ? [`is missing ${missing.join(", ")}`] : []),
    ...(insecure.length
      ? [`needs https:// URLs that are not localhost for ${insecure.join(", ")}`]
      : []),
  ];
  if (problems.length > 0) {
    throw new Error(
      `Production build (VERCEL_ENV=production) ${problems.join(" and ")}. ` +
        "Set them in the Vercel project (Settings > Environment Variables > Production) " +
        "and deploy again.",
    );
  }
}
