// Always runs after the suite: restores the Preferences recorded by auth.setup.ts and deletes
// every Application the suite created (and any leftover throwaway, matched by its company AND
// title prefix), then any leftover manual Listing of those throwaways (found in the owner's
// own list of manual Listings, expired ones too) through DELETE /api/v1/listings/{id}, and shows
// again every job the suite marked "Not interested" (DELETE /api/v1/feed/hidden/{id}), checking
// none is still hidden. Logs in afresh (the suite's own session may have been logged out). Writes
// what it did to CLEANUP_REPORT_FILE.
import fs from "node:fs";

import { type APIRequestContext, type FullConfig, chromium } from "@playwright/test";

import { accessTokenFrom, apiWithToken, uiLogin } from "./support/auth";
import {
  CLEANUP_REPORT_FILE,
  HIDDEN_JOBS_FILE,
  PREFS_BEFORE_FILE,
  SAVED_LISTINGS_FILE,
  THROWAWAY_COMPANY,
  THROWAWAY_TITLE_PREFIX,
} from "./support/paths";
import { readCreated, readHiddenJobs, readSavedListings } from "./support/throwaway";

const PREF_FIELDS = [
  "role_titles",
  "locations",
  "job_types",
  "batch_year",
  "cgpa",
  "degree",
  "degree_other",
  "work_authorisation",
  "threshold",
  "alert_frequency",
  "timezone",
  "experience_max_years",
  "hide_unstated_experience",
  "batch_filter",
] as const;

type Prefs = Record<(typeof PREF_FIELDS)[number], unknown> & { saved?: boolean };

function pick(prefs: Prefs) {
  return Object.fromEntries(PREF_FIELDS.map((k) => [k, prefs[k]]));
}

type ManualPage = {
  items: { id: string; source: string; title: string; company: string | null }[];
  next_cursor: string | null;
};

/** Finds the suite's leftover manual Listings in the owner's own list of them (expired ones
 * too: `GET /api/v1/listings/manual?include_expired=true`) and deletes each through
 * `DELETE /api/v1/listings/{id}`; returns `{id: status}`. Only the suite's throwaways are
 * deleted: source manual, and company AND title prefix both match. */
async function deleteThrowawayListings(api: APIRequestContext): Promise<Record<string, number | string>> {
  const results: Record<string, number | string> = {};
  const found: string[] = [];
  let cursor: string | null = null;
  // At most 10 pages of 100 (the suite makes a handful per run).
  for (let page = 0; page < 10; page += 1) {
    const params: Record<string, string | number | boolean> = { include_expired: true, limit: 100 };
    if (cursor) params.cursor = cursor;
    const res = await api.get("/api/v1/listings/manual", { params });
    if (!res.ok()) {
      results.list = `list ${res.status()}`;
      break;
    }
    const body = (await res.json()) as ManualPage;
    for (const item of body.items) {
      if (
        item.source === "manual" &&
        item.company === THROWAWAY_COMPANY &&
        item.title.startsWith(THROWAWAY_TITLE_PREFIX)
      ) {
        found.push(item.id);
      }
    }
    cursor = body.next_cursor;
    if (!cursor) break;
  }
  for (const id of found) {
    results[id] = (await api.delete(`/api/v1/listings/${id}`)).status();
  }
  return results;
}

export default async function globalTeardown(config: FullConfig) {
  const baseURL = config.projects.find((p) => p.name === "chromium")?.use.baseURL;
  const report: Record<string, unknown> = { at: new Date().toISOString() };
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ baseURL });
    const page = await context.newPage();
    await uiLogin(page);
    const api = await apiWithToken(accessTokenFrom(await context.cookies()));
    try {
      // ---- Preferences
      if (fs.existsSync(PREFS_BEFORE_FILE)) {
        const before = JSON.parse(fs.readFileSync(PREFS_BEFORE_FILE, "utf8")) as Prefs;
        const current = (await (await api.get("/api/v1/preferences")).json()) as Prefs;
        const same = JSON.stringify(pick(before)) === JSON.stringify(pick(current));
        report.thresholdBefore = before.threshold;
        report.thresholdAtEndOfRun = current.threshold;
        if (!same && before.saved) {
          const res = await api.put("/api/v1/preferences", { data: pick(before) });
          report.preferencesRestoreStatus = res.status();
        } else {
          report.preferencesRestoreStatus = same ? "unchanged" : "skipped (never saved)";
        }
        const after = (await (await api.get("/api/v1/preferences")).json()) as Prefs;
        report.thresholdAfterRestore = after.threshold;
        report.preferencesMatchBefore = JSON.stringify(pick(before)) === JSON.stringify(pick(after));
        if (report.preferencesMatchBefore) fs.rmSync(PREFS_BEFORE_FILE);
      } else {
        report.preferences = "no snapshot (setup did not run)";
      }

      // ---- Applications the suite created
      const deleted: Record<string, number> = {};
      for (const { id } of readCreated()) {
        deleted[id] = (await api.delete(`/api/v1/applications/${id}`)).status();
      }
      // Listings the suite pressed Save on (each was unsaved before the press).
      const savedListings: Record<string, string> = {};
      for (const listingId of readSavedListings()) {
        const r = await api.get(`/api/v1/applications/by-listing/${listingId}`);
        const appId = r.ok() ? ((await r.json()) as { application_id: string | null }).application_id : null;
        if (appId) {
          deleted[appId] = (await api.delete(`/api/v1/applications/${appId}`)).status();
          savedListings[listingId] = `deleted ${appId}`;
        } else {
          savedListings[listingId] = r.ok() ? "not saved (nothing to delete)" : `lookup ${r.status()}`;
        }
      }
      report.savedListingsCleanup = savedListings;
      if (Object.values(savedListings).every((v) => !v.startsWith("lookup"))) {
        fs.rmSync(SAVED_LISTINGS_FILE, { force: true });
      }
      // Leftover throwaways (company AND title prefix both match).
      const res = await api.get("/api/v1/applications", {
        params: { company: THROWAWAY_COMPANY, limit: 50 },
      });
      const leftovers: string[] = [];
      if (res.ok()) {
        const body = (await res.json()) as { items: { id: string; title: string; company: string | null }[] };
        for (const item of body.items) {
          if (item.company === THROWAWAY_COMPANY && item.title.startsWith(THROWAWAY_TITLE_PREFIX)) {
            deleted[item.id] = (await api.delete(`/api/v1/applications/${item.id}`)).status();
            leftovers.push(item.id);
          }
        }
      }
      report.deletedApplications = deleted;
      report.leftoverThrowawaysFound = leftovers;
      const check = await api.get("/api/v1/applications", {
        params: { company: THROWAWAY_COMPANY, limit: 50 },
      });
      const remaining = check.ok()
        ? ((await check.json()) as { items: { title: string }[] }).items.filter((i) =>
            i.title.startsWith(THROWAWAY_TITLE_PREFIX),
          ).length
        : -1;
      report.throwawaysRemaining = remaining;
      const stillThere: string[] = [];
      for (const { id } of readCreated()) {
        const r = await api.get(`/api/v1/applications/${id}`);
        if (r.status() !== 404) stillThere.push(`${id}:${r.status()}`);
      }
      report.createdStillPresent = stillThere;
      report.createdApplications = readCreated();

      // ---- Jobs the suite marked "Not interested": shown again, then checked.
      const hiddenJobs = readHiddenJobs();
      const unhidden: Record<string, number> = {};
      for (const id of hiddenJobs) {
        unhidden[id] = (await api.delete(`/api/v1/feed/hidden/${id}`)).status();
      }
      report.hiddenJobsUnhidden = unhidden;
      const hiddenNow = await api.get("/api/v1/feed/hidden");
      if (hiddenNow.ok()) {
        const items = ((await hiddenNow.json()) as { items: { listing_id: string }[] }).items;
        const left = items.map((i) => i.listing_id).filter((id) => hiddenJobs.includes(id));
        report.hiddenJobsStillHidden = left;
        if (left.length === 0) fs.rmSync(HIDDEN_JOBS_FILE, { force: true });
      } else {
        report.hiddenJobsStillHidden = `list ${hiddenNow.status()}`;
      }

      // ---- Leftover manual Listings ("Add external job" entries with no Application left).
      // Deleting an Application deletes its manual Listing, so this normally finds nothing.
      // Only the suite's own throwaways (manual source, company AND title prefix) are deleted,
      // one by one; the Student's other manual Listings are never touched.
      report.manualListingsDeleted = await deleteThrowawayListings(api);
    } finally {
      await api.dispose();
    }
  } catch (error) {
    report.error = String(error);
  } finally {
    await browser.close();
    const previous = fs.existsSync(CLEANUP_REPORT_FILE)
      ? (JSON.parse(fs.readFileSync(CLEANUP_REPORT_FILE, "utf8")) as unknown[])
      : [];
    fs.writeFileSync(CLEANUP_REPORT_FILE, JSON.stringify([...(Array.isArray(previous) ? previous : []), report], null, 2));
  }
}
