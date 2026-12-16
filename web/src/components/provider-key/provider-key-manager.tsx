"use client";

import { KeyRound, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  addProviderKey,
  getSpendCaps,
  listConsents,
  listProviderKeys,
  type ProviderKeyPool,
  removeProviderKey,
  replaceProviderKeyToken,
  updateProviderKey,
  validateProviderKey,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { SkeletonList } from "@/components/ui/skeleton";
import { ChangeGuard, addFormError, followUp, outcomeOf, outcomeOfNoContent, rowMessage } from "@/lib/key-changes";
import { PROVIDER_KEY_CONSENT_REDIRECT } from "@/lib/provider-key";
import {
  CONSENT_CHECK_FAILED_MESSAGE,
  type ConsentState,
  KEYS_SPREAD_NOTE,
  addFailure,
  canAddKey,
  consentStateOf,
  keyCountText,
  nextKeyLabel,
  normalizeLabel,
  poolSummary,
  updateFailure,
  validateFailure,
  validateResult,
} from "@/lib/provider-keys";
import { ProviderKeyAddForm, type AddFormResult } from "./provider-key-add-form";
import { ProviderKeyRow, type RowActions, type RowResult } from "./provider-key-row";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; pool: ProviderKeyPool; consent: ConsentState; perRun: number | null }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchPool(): Promise<Load> {
  try {
    // The keys, the consent status and the per-run cap are read independently: a failed consent
    // read never hides the keys (it only pauses the add form, where consent matters), and the
    // cap only sets the floor of a key's monthly cap.
    const [keys, consents, caps] = await Promise.all([
      listProviderKeys(),
      listConsents().catch(() => null),
      getSpendCaps().catch(() => null),
    ]);
    if (keys.response?.status === 401 || consents?.response?.status === 401) {
      return { kind: "signed-out" };
    }
    if (!keys.data) return { kind: "error", message: `HTTP ${keys.response?.status ?? "?"}` };
    return {
      kind: "ok",
      pool: keys.data,
      consent: consents ? consentStateOf(consents) : "unknown",
      perRun: caps?.data?.per_run_usd ?? null,
    };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/**
 * The Student's Apify keys (up to 5; spec-apify-key-pool): the list with each key's status,
 * spend and actions, and the "Add a key" form. A token is sent once, on add or replace, and
 * never shown again: only the masked last-4 hint is displayed. `onChanged` runs after every
 * change; `onKeyState` gets whether any key is saved, once loaded and after every change.
 */
export function ProviderKeyManager({
  onChanged,
  onKeyState,
  consentHref = PROVIDER_KEY_CONSENT_REDIRECT,
}: {
  onChanged?: () => void;
  onKeyState?: (hasKey: boolean) => void;
  /** The consent page link (returning to the page this manager is on). */
  consentHref?: string;
} = {}) {
  const router = useRouter();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    let active = true;
    fetchPool().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, []);

  // The latest callback, so the effect below runs only when the key status changes.
  const keyStateRef = useRef(onKeyState);
  useEffect(() => {
    keyStateRef.current = onKeyState;
  });
  const hasKey = load.kind === "ok" ? load.pool.keys.length > 0 : null;
  useEffect(() => {
    if (hasKey !== null) keyStateRef.current?.(hasKey);
  }, [hasKey]);

  const guard = useRef(new ChangeGuard());

  /** One change at a time: run it, report it, then read the list again when it worked or the
   * list was stale (404, conflict). Returns what the caller shows where it belongs. */
  const change = useCallback(
    async (work: Parameters<ChangeGuard["run"]>[0]) => {
      setNotice(null);
      const settled = await guard.current.run(work, setPending);
      const next = followUp(settled);
      if (next.signedOut) setLoad({ kind: "signed-out" });
      if (next.redirect) router.push(consentHref);
      if (next.notice) setNotice(next.notice);
      if (next.reload) {
        // If the read fails, keep the list already shown.
        const fresh = await fetchPool();
        if (fresh.kind === "ok" || fresh.kind === "signed-out") setLoad(fresh);
        if (settled.kind === "done") onChanged?.(); // a change can clear a pause: usage refetches
      }
      return settled;
    },
    [router, consentHref, onChanged],
  );

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your Apify keys…" count={1} />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          Your session has ended. <LogInAgainLink />
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
          <span role="alert" className="text-destructive">
            Could not load your Apify keys ({load.message}).
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setLoad({ kind: "loading" });
              fetchPool().then(setLoad);
            }}
          >
            Try again
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  const { pool, consent, perRun } = load;
  const consented = consent === "granted";
  const hasKeys = pool.keys.length > 0;
  const mayAdd = canAddKey(pool.keys.length, pool.max_keys);
  const showForm = consented && mayAdd && (!hasKeys || adding);
  const nextLabel = nextKeyLabel(pool);
  const labelOf = (id: string) => pool.keys.find((k) => k.id === id)?.label ?? "Key";

  const toRow = async (work: Parameters<ChangeGuard["run"]>[0]): Promise<RowResult> =>
    rowMessage(await change(work));

  const actions: RowActions = {
    rename: (id, label) =>
      toRow(async () =>
        outcomeOf(
          await updateProviderKey({ path: { key_id: id }, body: { label: normalizeLabel(label) } }),
          (k) => `Renamed to ${k.label}.`,
          updateFailure,
        ),
      ),
    setEnabled: (id, enabled) =>
      toRow(async () =>
        outcomeOf(
          await updateProviderKey({ path: { key_id: id }, body: { enabled } }),
          (k) => `${k.label} is ${enabled ? "on: it can be used again" : "off: it won't be used"}.`,
          updateFailure,
        ),
      ),
    setCap: (id, cap) =>
      toRow(async () =>
        outcomeOf(
          await updateProviderKey({ path: { key_id: id }, body: { monthly_cap_usd: cap } }),
          (k) => (cap === null ? `${k.label} uses your default cap.` : `Monthly cap of ${k.label} saved.`),
          updateFailure,
        ),
      ),
    recheck: (id) =>
      toRow(async () =>
        outcomeOf(await validateProviderKey({ path: { key_id: id } }), validateResult, validateFailure),
      ),
    replaceToken: (id, token) =>
      toRow(async () =>
        outcomeOf(
          await replaceProviderKeyToken({ path: { key_id: id }, body: { token } }),
          (k) => `${k.label}: the new token was checked with Apify and saved.`,
          addFailure,
        ),
      ),
    remove: (id) => {
      const label = labelOf(id);
      const last = pool.keys.length === 1;
      return toRow(async () =>
        outcomeOfNoContent(
          await removeProviderKey({ path: { key_id: id } }),
          `${label} was removed.${last ? " Collection under your keys has stopped." : ""}`,
          updateFailure,
        ),
      );
    },
  };

  async function onAdd(label: string, token: string): Promise<AddFormResult> {
    const settled = await change(async () => {
      const out = outcomeOf(
        await addProviderKey({ body: { token, label: normalizeLabel(label) || null } }),
        (k) => `${k.label} was checked with Apify and added.`,
        addFailure,
      );
      if (out.ok) setAdding(false);
      return out;
    });
    return addFormError(settled);
  }

  return (
    <Card data-testid="provider-key">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="size-4 text-muted-foreground" aria-hidden="true" />
          Your Apify keys
        </CardTitle>
        <CardDescription>
          Stored encrypted. Only the last four characters are shown. {keyCountText(pool.keys.length, pool.max_keys)} added.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {/* Always mounted, so screen readers announce what an add, change or removal did. */}
        <div role="status" aria-live="polite" data-testid="provider-keys-notice">
          {notice ? (
            <Alert variant="success">
              <AlertDescription className="text-foreground">{notice}</AlertDescription>
            </Alert>
          ) : null}
        </div>

        {hasKeys ? (
          <>
            <p className="text-sm" data-testid="provider-keys-summary">
              {poolSummary(pool)}
              {nextLabel && pool.keys.length > 1 ? ` · Next run uses ${nextLabel}` : ""}
            </p>
            {pool.keys.length > 1 ? (
              <p className="-mt-2 text-xs text-muted-foreground">{KEYS_SPREAD_NOTE}</p>
            ) : null}
            <ul className="flex flex-col gap-3" data-testid="provider-keys-list" aria-label="Your Apify keys">
              {pool.keys.map((k) => (
                <ProviderKeyRow
                  key={k.id}
                  keyInfo={k}
                  actions={actions}
                  busy={pending}
                  isNext={pool.keys.length > 1 && k.id === pool.next_key_id}
                  perRunCap={perRun}
                />
              ))}
            </ul>
          </>
        ) : (
          <p className="text-sm text-muted-foreground" data-testid="provider-keys-empty">
            No token saved yet.
          </p>
        )}

        {consent === "unknown" && mayAdd ? (
          <Alert variant="warning">
            <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
              <span role="alert" className="text-foreground" data-testid="provider-key-consent-unknown">
                {CONSENT_CHECK_FAILED_MESSAGE}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  fetchPool().then((fresh) => {
                    if (fresh.kind === "ok") setLoad(fresh);
                  });
                }}
              >
                Try again
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        {consent === "missing" && mayAdd ? (
          <Alert variant="info">
            <AlertDescription className="text-foreground">
              <p data-testid="provider-key-consent-first">
                Agree to provider runs first: CareerLaunch needs your consent before it can run
                Apify for you.{" "}
                <Link
                  className="font-medium text-primary underline underline-offset-4"
                  href={consentHref}
                >
                  Review the provider runs consent
                </Link>
              </p>
            </AlertDescription>
          </Alert>
        ) : null}

        {showForm ? (
          <ProviderKeyAddForm
            onAdd={onAdd}
            pending={pending}
            hasKeys={hasKeys}
            onCancel={hasKeys ? () => setAdding(false) : undefined}
          />
        ) : null}

        {consented && hasKeys && !adding ? (
          mayAdd ? (
            <div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={pending}
                onClick={() => setAdding(true)}
                data-testid="provider-key-add-open"
              >
                <Plus aria-hidden="true" />
                Add another key
              </Button>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground" data-testid="provider-key-limit">
              You have the maximum of {pool.max_keys} keys. Remove one to add another.
            </p>
          )
        ) : null}
      </CardContent>
    </Card>
  );
}
