// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import config, { nextConfig } from "../../next.config.ts";
import {
  assertProductionEnv,
  insecureProductionEnv,
  missingProductionEnv,
  PRODUCTION_BUILD_PHASE,
  SECURITY_HEADERS,
} from "./next-config.ts";

const FULL_ENV = {
  VERCEL_ENV: "production",
  NEXT_PUBLIC_API_URL: "https://api.example.test",
  NEXT_PUBLIC_SUPABASE_URL: "https://project.supabase.test",
  NEXT_PUBLIC_SUPABASE_ANON_KEY: "anon-key-placeholder", // ggignore -- not a real key
};

test("every route gets the security headers and no X-Powered-By", async () => {
  assert.equal(nextConfig.poweredByHeader, false);
  assert.ok(nextConfig.headers, "headers() is configured");
  const rules = await nextConfig.headers();
  assert.equal(rules.length, 1);
  const [rule] = rules;
  assert.equal(rule.source, "/:path*");
  const headers = Object.fromEntries(rule.headers.map(({ key, value }) => [key, value]));
  assert.deepEqual(headers, {
    "Content-Security-Policy":
      "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
  });
});

test("the CSP never restricts scripts (Next's inline runtime must keep working)", () => {
  for (const { value } of SECURITY_HEADERS) {
    assert.doesNotMatch(value, /script-src|default-src/);
  }
});

test("a Vercel production build needs the public API and Supabase values", () => {
  assert.deepEqual(missingProductionEnv(FULL_ENV), []);
  assert.doesNotThrow(() => assertProductionEnv(FULL_ENV));

  const missing = { ...FULL_ENV, NEXT_PUBLIC_API_URL: undefined, NEXT_PUBLIC_SUPABASE_ANON_KEY: " " };
  assert.deepEqual(missingProductionEnv(missing), [
    "NEXT_PUBLIC_API_URL",
    "NEXT_PUBLIC_SUPABASE_ANON_KEY",
  ]);
  assert.throws(
    () => assertProductionEnv(missing),
    /VERCEL_ENV=production.*NEXT_PUBLIC_API_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY/,
  );
});

test("next.config runs the check in the production build phase only", () => {
  const keys = Object.keys(FULL_ENV) as (keyof typeof FULL_ENV)[];
  const saved = Object.fromEntries(keys.map((key) => [key, process.env[key]]));
  try {
    for (const key of keys) process.env[key] = FULL_ENV[key];
    delete process.env.NEXT_PUBLIC_API_URL;
    assert.throws(() => config(PRODUCTION_BUILD_PHASE), /NEXT_PUBLIC_API_URL/);
    assert.equal(config("phase-development-server"), nextConfig);
    assert.equal(config("phase-production-server"), nextConfig);

    process.env.NEXT_PUBLIC_API_URL = FULL_ENV.NEXT_PUBLIC_API_URL;
    assert.equal(config(PRODUCTION_BUILD_PHASE), nextConfig);
  } finally {
    for (const key of keys) {
      if (saved[key] === undefined) delete process.env[key];
      else process.env[key] = saved[key];
    }
  }
});

test("local builds, CI and preview builds are not checked", () => {
  assert.deepEqual(missingProductionEnv({}), []);
  assert.deepEqual(missingProductionEnv({ VERCEL_ENV: "preview" }), []);
  assert.deepEqual(missingProductionEnv({ NEXT_PUBLIC_API_URL: "http://localhost:8000" }), []);
});

test("a Vercel production build needs https API and Supabase URLs that are not localhost", () => {
  assert.deepEqual(insecureProductionEnv(FULL_ENV), []);
  for (const bad of [
    "http://api.example.test",
    "https://localhost:8000",
    "https://127.0.0.1",
    "https://[::1]:8000",
    "not a url",
  ]) {
    const env = { ...FULL_ENV, NEXT_PUBLIC_API_URL: bad, NEXT_PUBLIC_SUPABASE_URL: bad };
    assert.deepEqual(insecureProductionEnv(env), ["NEXT_PUBLIC_API_URL", "NEXT_PUBLIC_SUPABASE_URL"], bad);
    assert.throws(() => assertProductionEnv(env), /https:\/\/ URLs that are not localhost/);
  }
  // Outside a Vercel production build, local URLs are fine (local builds and CI).
  assert.deepEqual(
    insecureProductionEnv({ NEXT_PUBLIC_API_URL: "http://localhost:8000" }),
    [],
  );
});
