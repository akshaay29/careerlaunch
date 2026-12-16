// The state machine behind the key list's changes (add, rename, enable or disable, cap, replace
// the token, remove, re-check): one change at a time, where each failure is shown, and what
// the page does next (sign-in, consent, read the list again). Pure, so it is tested with
// node --test against a fake client. Relative imports: node --test cannot resolve "@/".
import { type KeyFailure } from "./provider-keys.ts";
import { PROVIDER_KEY_CONSENT_REDIRECT } from "./provider-key.ts";

/** The part of a generated-client result that is used. */
export type ApiResult<T> = { data?: T; error?: unknown; response?: { status: number } };

export type Outcome = { ok: true; notice: string } | { ok: false; failure: KeyFailure };

/** A change that answers with the changed key. */
export function outcomeOf<T>(
  result: ApiResult<T>,
  notice: (data: T) => string,
  fail: (status: number | undefined, problem: unknown) => KeyFailure,
): Outcome {
  if (result.data !== undefined && result.data !== null) {
    return { ok: true, notice: notice(result.data) };
  }
  return { ok: false, failure: fail(result.response?.status, result.error) };
}

/** A change that answers 204 with nothing (remove). */
export function outcomeOfNoContent(
  result: ApiResult<unknown>,
  notice: string,
  fail: (status: number | undefined, problem: unknown) => KeyFailure,
): Outcome {
  if (result.response?.status === 204) return { ok: true, notice };
  return { ok: false, failure: fail(result.response?.status, result.error) };
}

export type Settled =
  /** Another change is running: nothing was started. */
  | { kind: "busy" }
  | { kind: "done"; notice: string }
  /** Shown by the caller (row, field or form); `refresh` says the list is stale. */
  | { kind: "failed"; failure: Exclude<KeyFailure, { kind: "signed-out" } | { kind: "consent-required" }>; refresh: boolean }
  | { kind: "signed-out" }
  | { kind: "consent"; redirect: string }
  | { kind: "network" };

export const BUSY_MESSAGE = "Wait for the current change to finish.";
export const NETWORK_MESSAGE = "Could not reach the server. Try again.";

/** Runs one change at a time. `run` never throws. */
export class ChangeGuard {
  private busy = false;

  get isBusy(): boolean {
    return this.busy;
  }

  async run(work: () => Promise<Outcome>, onBusy?: (busy: boolean) => void): Promise<Settled> {
    if (this.busy) return { kind: "busy" };
    this.busy = true;
    onBusy?.(true);
    try {
      const out = await work();
      if (out.ok) return { kind: "done", notice: out.notice };
      const { failure } = out;
      if (failure.kind === "signed-out") return { kind: "signed-out" };
      if (failure.kind === "consent-required") {
        return { kind: "consent", redirect: failure.redirect || PROVIDER_KEY_CONSENT_REDIRECT };
      }
      return {
        kind: "failed",
        failure,
        refresh: failure.kind === "form" && failure.refresh === true,
      };
    } catch {
      return { kind: "network" };
    } finally {
      this.busy = false;
      onBusy?.(false);
    }
  }
}

/** A row's error to show, or null when the change worked (or the page took over). */
export function rowMessage(settled: Settled): { message: string } | null {
  switch (settled.kind) {
    case "done":
    case "signed-out":
    case "consent":
      return null;
    case "busy":
      return { message: BUSY_MESSAGE };
    case "network":
      return { message: NETWORK_MESSAGE };
    case "failed":
      return { message: settled.failure.message };
  }
}

/** The add form's error: on the field it belongs to, or on the form. Null when it worked. */
export function addFormError(
  settled: Settled,
): { field: "token" | "label" | null; message: string } | null {
  if (settled.kind === "failed") {
    const f = settled.failure;
    return { field: f.kind === "field" && f.field !== "cap" ? f.field : null, message: f.message };
  }
  const row = rowMessage(settled);
  return row ? { field: null, message: row.message } : null;
}

/** What the page does after a settled change. */
export function followUp(settled: Settled): {
  reload: boolean;
  notice: string | null;
  signedOut: boolean;
  redirect: string | null;
} {
  return {
    reload: settled.kind === "done" || (settled.kind === "failed" && settled.refresh),
    notice: settled.kind === "done" ? settled.notice : null,
    signedOut: settled.kind === "signed-out",
    redirect: settled.kind === "consent" ? settled.redirect : null,
  };
}
