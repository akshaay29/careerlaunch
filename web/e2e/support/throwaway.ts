// Throwaway Applications: the only Applications the suite moves, edits or deletes. Each one is
// created through the "Add external job" form, recorded in CREATED_APPS_FILE, and deleted by
// the test that made it and again (if still there) by the global teardown.
import fs from "node:fs";

import { type APIRequestContext, type Page, expect } from "@playwright/test";

import { apiFor } from "./auth";
import {
  AUTH_DIR,
  CREATED_APPS_FILE,
  HIDDEN_JOBS_FILE,
  SAVED_LISTINGS_FILE,
  THROWAWAY_COMPANY,
  THROWAWAY_TITLE_PREFIX,
} from "./paths";

export type Created = { id: string; title: string; kind: "external" | "saved-listing" };

export function readCreated(): Created[] {
  try {
    return JSON.parse(fs.readFileSync(CREATED_APPS_FILE, "utf8")) as Created[];
  } catch {
    return [];
  }
}

export function recordCreated(entry: Created) {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  const all = readCreated().filter((e) => e.id !== entry.id);
  all.push(entry);
  fs.writeFileSync(CREATED_APPS_FILE, JSON.stringify(all, null, 2));
}

export function readSavedListings(): string[] {
  try {
    return JSON.parse(fs.readFileSync(SAVED_LISTINGS_FILE, "utf8")) as string[];
  } catch {
    return [];
  }
}

/** Call BEFORE pressing Save on a Listing that is not saved yet. */
export function recordSavedListing(listingId: string) {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  const all = readSavedListings().filter((id) => id !== listingId);
  all.push(listingId);
  fs.writeFileSync(SAVED_LISTINGS_FILE, JSON.stringify(all, null, 2));
}

export function readHiddenJobs(): string[] {
  try {
    return JSON.parse(fs.readFileSync(HIDDEN_JOBS_FILE, "utf8")) as string[];
  } catch {
    return [];
  }
}

function writeHiddenJobs(ids: string[]) {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  fs.writeFileSync(HIDDEN_JOBS_FILE, JSON.stringify(ids, null, 2));
}

/** Call BEFORE pressing "Not interested" on a real job (the teardown shows it again). */
export function recordHiddenJob(listingId: string) {
  writeHiddenJobs([...readHiddenJobs().filter((id) => id !== listingId), listingId]);
}

/** The job is shown again (its DELETE succeeded): the teardown need not touch it. */
export function forgetHiddenJob(listingId: string) {
  writeHiddenJobs(readHiddenJobs().filter((id) => id !== listingId));
}

export function throwawayTitle(tag: string): string {
  return `${THROWAWAY_TITLE_PREFIX} ${tag} ${Date.now()}`;
}

/** Adds an external job through /tracker/new; returns its Application id (from the URL). */
export async function createThrowaway(
  page: Page,
  tag: string,
  options: { deadline?: string } = {},
): Promise<Created> {
  const title = throwawayTitle(tag);
  await page.goto("/tracker/new");
  const form = page.getByTestId("add-external-job");
  await expect(form).toBeVisible();
  // Wait for hydration before typing (the inputs are controlled).
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="add-external-job"] input');
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  });
  await form.getByLabel("Title", { exact: true }).fill(title);
  await form.getByLabel("Company", { exact: true }).fill(THROWAWAY_COMPANY);
  await form.getByLabel("Location", { exact: true }).fill("Remote");
  if (options.deadline) await form.getByLabel("Deadline", { exact: true }).fill(options.deadline);
  await form.getByRole("button", { name: "Add job" }).click();
  await page.waitForURL(/\/tracker\/[0-9a-f-]{36}/, { timeout: 45_000 });
  const id = /\/tracker\/([0-9a-f-]{36})/.exec(page.url())![1];
  const entry: Created = { id, title, kind: "external" };
  recordCreated(entry);
  await expect(page.getByTestId("application")).toBeVisible();
  return entry;
}

/** Deletes one Application the suite created (404 counts as gone). Returns the HTTP status. */
export async function deleteApplication(api: APIRequestContext, id: string): Promise<number> {
  const res = await api.delete(`/api/v1/applications/${id}`);
  return res.status();
}

/** Deletes a created Application through the API with the page's session (cleanup). */
export async function cleanupApp(page: Page, id: string) {
  const api = await apiFor(page.context());
  try {
    const status = await deleteApplication(api, id);
    if (![200, 204, 404].includes(status)) {
      console.warn(`cleanup: deleting ${id} answered ${status}`);
    }
  } finally {
    await api.dispose();
  }
}
