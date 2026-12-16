// Where the suite keeps its local state (all under e2e/.auth/, which is gitignored).
import path from "node:path";

export const AUTH_DIR = path.join(__dirname, "..", ".auth");
/** The signed-in session (cookies) every authenticated test starts from. */
export const AUTH_FILE = path.join(AUTH_DIR, "user.json");
/** Preferences as they were before the run (restored by the global teardown). */
export const PREFS_BEFORE_FILE = path.join(AUTH_DIR, "prefs-before.json");
/** Applications the suite created (deleted by the tests and again by the teardown). */
export const CREATED_APPS_FILE = path.join(AUTH_DIR, "created-apps.json");
/** Listings the suite pressed Save on (each was unsaved before): their Applications are deleted
 * by the teardown even when the test failed before it could read the Application id. */
export const SAVED_LISTINGS_FILE = path.join(AUTH_DIR, "saved-listings.json");
/** Listings the suite marked "Not interested" (spec-fresher-polish): recorded BEFORE the
 * click, shown again by the test and again (DELETE /api/v1/feed/hidden/{id}) by the teardown. */
export const HIDDEN_JOBS_FILE = path.join(AUTH_DIR, "hidden-jobs.json");
/** What the teardown did (read when writing the test log). */
export const CLEANUP_REPORT_FILE = path.join(AUTH_DIR, "cleanup-report.json");

export const API_URL = (
  process.env.E2E_API_URL || "https://careerlaunch-api-dzmj.onrender.com"
).replace(/\/+$/, "");

/** Throwaway Applications are recognised by these (and only these are ever deleted). */
export const THROWAWAY_COMPANY = "E2E Test Co";
export const THROWAWAY_TITLE_PREFIX = "E2E test job";
