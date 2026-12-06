import type { NextConfig } from "next";

import {
  ALL_ROUTES,
  assertProductionEnv,
  PRODUCTION_BUILD_PHASE,
  SECURITY_HEADERS,
} from "./src/lib/next-config.ts";

export const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  // No X-Powered-By: Next.js header.
  poweredByHeader: false,
  async headers() {
    return [{ source: ALL_ROUTES, headers: [...SECURITY_HEADERS] }];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default function config(phase: string): NextConfig {
  // Only the production build checks the env: `next dev`, `next start` and the server
  // runtime never fail here.
  if (phase === PRODUCTION_BUILD_PHASE) assertProductionEnv(process.env);
  return nextConfig;
}
