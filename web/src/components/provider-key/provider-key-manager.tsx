"use client";

import { KeyRound, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  addProviderKey,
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
import { hasProviderRunsConsent, PROVIDER_KEY_CONSENT_REDIRECT } from "@/lib/provider-key";
import {
  addFailure,
  canAddKey,
  type KeyFailure,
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
  | { kind: "ok"; pool: ProviderKeyPool; consented: boolean }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchPool(): Promise<Load> {
  try {
    // The consent status decides whether the add form is offered at all, so a token is never
    // typed only to be lost on the redirect to the consent page.
    const [keys, consents] = await Promise.all([listProviderKeys(), listConsents()]);
    if (keys.response?.status === 401 || consents.response?.status === 401) {
      return { kind: "signed-out" };
    }
    if (keys.data && consents.data) {
      return {
        kind: "ok",
        pool: keys.data,
        consented: hasProviderRunsConsent(consents.data.purposes),
      };
    }
    const status = keys.data ? consents.response?.status : keys.response?.status;
    return { kind: "error", message: `HTTP ${status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

type Outcome = { ok: true; notice: string } | { ok: false; failure: KeyFailure };

const NETWORK_FAILURE: KeyFailure = {
  kind: "form",
  message: "Could not reach the server. Try again.",
};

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
  perRunCap,
}: {
  onChanged?: () => void;
  onKeyState?: (hasKey: boolean) => void;
  /** The consent page link (returning to the page this manager is on). */
  consentHref?: string;
  /** The Student's per-run cap, when known: the floor of a key's monthly cap. */
  perRunCap?: number | null;
} = {}) {
  const router = useRouter();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [pending, setPending] = useState(false);
  // Synchronous guard: a second click can arrive before `pending` re-renders.
  const busy = useRef(false);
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

  /** One change at a time: run it, report it, then read the pool again. A failure comes back
   * for the caller to show where it belongs; null when it worked (or the page took over). */
  const guarded = useCallback(
    async (work: () => Promise<Outcome>): Promise<KeyFailure | null> => {
      if (busy.current) return { kind: "form", message: "Wait for the current change to finish." };
      busy.current = true;
      setPending(true);
      setNotice(null);
      try {
        const out = await work();
        if (!out.ok) {
          const { failure } = out;
          if (failure.kind === "signed-out") {
            setLoad({ kind: "signed-out" });
            return null;
          }
          if (failure.kind === "consent-required") {
            router.push(consentHref);
            return null;
          }
          return failure;
        }
        setNotice(out.notice);
        // Refresh the figures; if that fails, keep the list already shown.
        const next = await fetchPool();
        if (next.kind === "ok" || next.kind === "signed-out") setLoad(next);
        onChanged?.(); // a change can clear a pause: the usage section must refetch
        return null;
      } catch {
        return NETWORK_FAILURE;
      } finally {
        busy.current = false;
        setPending(false);
      }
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

  const { pool, consented } = load;
  const hasKeys = pool.keys.length > 0;
  const mayAdd = canAddKey(pool.keys.length, pool.max_keys);
  const showForm = consented && mayAdd && (!hasKeys || adding);
  const nextLabel = nextKeyLabel(pool);
  const labelOf = (id: string) => pool.keys.find((k) => k.id === id)?.label ?? "Key";

  const actions: RowActions = {
    rename: async (id, label) => {
      const failure = await guarded(async () => {
        const { data, error, response } = await updateProviderKey({
          path: { key_id: id },
          body: { label: normalizeLabel(label) },
        });
        if (data) return { ok: true, notice: `Renamed to ${data.label}.` };
        return { ok: false, failure: updateFailure(response?.status, error) };
      });
      return toRowResult(failure);
    },
    setEnabled: async (id, enabled) => {
      const failure = await guarded(async () => {
        const { data, error, response } = await updateProviderKey({
          path: { key_id: id },
          body: { enabled },
        });
        if (data) {
          return {
            ok: true,
            notice: `${data.label} is ${enabled ? "on: it can be used again" : "off: it won't be used"}.`,
          };
        }
        return { ok: false, failure: updateFailure(response?.status, error) };
      });
      return toRowResult(failure);
    },
    setCap: async (id, cap) => {
      const failure = await guarded(async () => {
        const { data, error, response } = await updateProviderKey({
          path: { key_id: id },
          body: { monthly_cap_usd: cap },
        });
        if (data) {
          return {
            ok: true,
            notice: cap === null ? `${data.label} uses your default cap.` : `Monthly cap of ${data.label} saved.`,
          };
        }
        return { ok: false, failure: updateFailure(response?.status, error) };
      });
      return toRowResult(failure);
    },
    recheck: async (id) => {
      const failure = await guarded(async () => {
        const { data, error, response } = await validateProviderKey({ path: { key_id: id } });
        if (data) return { ok: true, notice: validateResult(data) };
        return { ok: false, failure: validateFailure(response?.status, error) };
      });
      return toRowResult(failure);
    },
    replaceToken: async (id, token) => {
      const failure = await guarded(async () => {
        const { data, error, response } = await replaceProviderKeyToken({
          path: { key_id: id },
          body: { token },
        });
        if (data) return { ok: true, notice: `${data.label}: the new token was checked with Apify and saved.` };
        return { ok: false, failure: addFailure(response?.status, error) };
      });
      return toRowResult(failure);
    },
    remove: async (id) => {
      const label = labelOf(id);
      const failure = await guarded(async () => {
        const { error, response } = await removeProviderKey({ path: { key_id: id } });
        if (response?.status === 204) {
          return {
            ok: true,
            notice: `${label} was removed.${pool.keys.length === 1 ? " Collection under your keys has stopped." : ""}`,
          };
        }
        return { ok: false, failure: updateFailure(response?.status, error) };
      });
      return toRowResult(failure);
    },
  };

  async function onAdd(label: string, token: string): Promise<AddFormResult> {
    const failure = await guarded(async () => {
      const { data, error, response } = await addProviderKey({
        body: { token, label: normalizeLabel(label) || null },
      });
      if (data) {
        setAdding(false);
        return { ok: true, notice: `${data.label} was checked with Apify and added.` };
      }
      return { ok: false, failure: addFailure(response?.status, error) };
    });
    if (!failure) return null;
    if (failure.kind === "field") return { field: failure.field === "label" ? "label" : "token", message: failure.message };
    return { field: null, message: failure.kind === "form" ? failure.message : "" };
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
            <ul className="flex flex-col gap-3" data-testid="provider-keys-list" aria-label="Your Apify keys">
              {pool.keys.map((k) => (
                <ProviderKeyRow
                  key={k.id}
                  keyInfo={k}
                  actions={actions}
                  busy={pending}
                  isNext={pool.keys.length > 1 && k.id === pool.next_key_id}
                  perRunCap={perRunCap}
                />
              ))}
            </ul>
          </>
        ) : (
          <p className="text-sm text-muted-foreground" data-testid="provider-keys-empty">
            No token saved yet.
          </p>
        )}

        {!consented && mayAdd ? (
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

function toRowResult(failure: KeyFailure | null): RowResult {
  if (!failure) return null;
  return { message: "message" in failure ? failure.message : "Something went wrong. Try again." };
}
