"use client";

import { CircleCheck, RotateCw, Scale } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  type ConsentOverview,
  type ConsentPurpose,
  type ConsentStatus,
  grantConsent,
  listConsents,
  revokeConsent,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  canAgree,
  canWithdraw,
  type ConsentReturn,
  consentStatusLabel,
  shouldReturnAfterGrant,
} from "@/lib/consent";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; overview: ConsentOverview }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchOverview(): Promise<Load> {
  try {
    const { data, response } = await listConsents();
    if (data) return { kind: "ok", overview: data };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

function formatTime(iso: string | null): string | null {
  return iso ? new Date(iso).toLocaleString() : null;
}

/**
 * The consent texts, the Student's status on each, and the DPDP rights notice.
 * Used by /onboarding (agree only) and /settings/consent (agree and withdraw).
 * All text is rendered as plain text. With `returnTo` (an already validated local path and
 * purpose), granting THAT purpose navigates to the path.
 */
export function ConsentPanel({
  allowWithdraw = false,
  returnTo = null,
}: {
  allowWithdraw?: boolean;
  returnTo?: ConsentReturn | null;
}) {
  const router = useRouter();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState<ConsentPurpose | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(async () => setLoad(await fetchOverview()), []);

  useEffect(() => {
    let active = true;
    fetchOverview().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, []);

  async function agree(item: ConsentStatus) {
    if (busy !== null) return;
    setBusy(item.purpose);
    setMessage(null);
    try {
      const { data, response } = await grantConsent({
        path: { purpose: item.purpose },
        body: { version: item.version },
      });
      if (data) {
        if (returnTo && shouldReturnAfterGrant(returnTo, data)) {
          router.push(returnTo.path);
          return;
        }
        setLoad((prev) =>
          prev.kind === "ok"
            ? {
                kind: "ok",
                overview: {
                  ...prev.overview,
                  purposes: prev.overview.purposes.map((p) =>
                    p.purpose === data.purpose ? data : p,
                  ),
                },
              }
            : prev,
        );
      } else if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      } else if (response?.status === 409) {
        setMessage("This text has just been updated. Please read the new version and agree again.");
        await refresh();
      } else {
        setMessage("Could not save your choice. Try again.");
      }
    } catch {
      setMessage("Could not save your choice. Try again.");
    } finally {
      setBusy(null);
    }
  }

  async function withdraw(item: ConsentStatus) {
    if (busy !== null) return;
    setBusy(item.purpose);
    setMessage(null);
    try {
      const { response } = await revokeConsent({ path: { purpose: item.purpose } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (response?.ok) await refresh();
      else setMessage("Could not withdraw your consent. Try again.");
    } catch {
      setMessage("Could not withdraw your consent. Try again.");
    } finally {
      setBusy(null);
    }
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading consent options…" count={2} />;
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
      <Alert variant="destructive" role="alert">
        <AlertDescription className="text-destructive">
          Could not load your consent options ({load.message}).
        </AlertDescription>
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setMessage(null);
              setLoad({ kind: "loading" });
              fetchOverview().then(setLoad);
            }}
          >
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        </div>
      </Alert>
    );
  }

  const { overview } = load;
  return (
    <div className="flex flex-col gap-6">
      {message ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription className="text-destructive">{message}</AlertDescription>
        </Alert>
      ) : null}

      {overview.purposes.map((item) => {
        const grantedAt = formatTime(item.granted_at);
        const revokedAt = formatTime(item.revoked_at);
        const pending = busy === item.purpose;
        return (
          <Card key={item.purpose} data-testid={`consent-${item.purpose}`}>
            <CardHeader className="grid-cols-[1fr_auto] gap-x-3">
              <CardTitle>{item.title}</CardTitle>
              <Badge
                variant={
                  item.status === "granted"
                    ? "success"
                    : item.status === "revoked"
                      ? "warning"
                      : "outline"
                }
                className="col-start-2 row-start-1 self-start"
                data-testid={`consent-status-${item.purpose}`}
              >
                {item.status === "granted" ? <CircleCheck aria-hidden="true" /> : null}
                {consentStatusLabel(item.status)}
              </Badge>
              <CardDescription className="col-span-2 text-xs">
                Version {item.version}
                {item.status === "granted" && grantedAt ? ` · agreed ${grantedAt}` : null}
                {item.status === "revoked" && revokedAt ? ` · withdrawn ${revokedAt}` : null}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {item.body.map((paragraph, i) => (
                <p key={i} className="text-sm leading-relaxed text-foreground/90">
                  {paragraph}
                </p>
              ))}
            </CardContent>
            {canAgree(item.status) || (allowWithdraw && canWithdraw(item.status)) ? (
              <CardFooter className="border-t pt-5">
                {canAgree(item.status) ? (
                  <Button type="button" onClick={() => agree(item)} disabled={busy !== null}>
                    {pending ? <Spinner /> : null}
                    I agree
                  </Button>
                ) : null}
                {allowWithdraw && canWithdraw(item.status) ? (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button type="button" variant="destructive" disabled={busy !== null}>
                        {pending ? <Spinner /> : null}
                        Withdraw consent
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>Withdraw this consent?</AlertDialogTitle>
                        <AlertDialogDescription>
                          {`You are withdrawing consent for "${item.title}". Work that depends on it will stop. You can agree again later.`}
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction onClick={() => withdraw(item)}>Withdraw</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                ) : null}
              </CardFooter>
            ) : null}
          </Card>
        );
      })}

      <section
        className="flex flex-col gap-3 rounded-xl border bg-muted/40 p-5"
        data-testid="rights-notice"
      >
        <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight">
          <Scale className="size-4 text-muted-foreground" aria-hidden="true" />
          {overview.rights.title}
        </h2>
        <ul className="flex list-disc flex-col gap-1.5 pl-5 text-sm marker:text-muted-foreground">
          {overview.rights.body.map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">Notice version {overview.notice_version}</p>
      </section>
    </div>
  );
}
