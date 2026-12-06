"use client";

import { TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { deleteMe, getMe } from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { confirmationMatches, confirmEmailError } from "@/lib/account-deletion";
import { ACCOUNT_DELETED_PATH } from "@/lib/auth-paths";
import { clearStoredDraft } from "@/lib/manual-listing";
import { problemDetail } from "@/lib/resumes";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; email: string }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

const FAILURE = "Could not delete your account. Try again.";

/**
 * The "Delete my account" danger section (FR-2). The Student types their account email; the
 * button stays disabled until it matches (ignoring case and surrounding spaces), and the
 * server checks it again. On success the browser session is cleared and the Student lands
 * on the public /account-deleted page.
 */
export function DeleteAccount() {
  const inputId = useId();
  const errorId = `${inputId}-error`;
  const titleId = `${inputId}-title`;
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [typed, setTyped] = useState("");
  const [pending, setPending] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    getMe()
      .then(({ data, response }) => {
        if (!active) return;
        if (data) setLoad({ kind: "ok", email: data.email });
        else if (response?.status === 401) setLoad({ kind: "signed-out" });
        else setLoad({ kind: "error", message: `HTTP ${response?.status ?? "?"}` });
      })
      .catch(() => {
        if (active) setLoad({ kind: "error", message: "API unreachable" });
      });
    return () => {
      active = false;
    };
  }, [attempt]);

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your account…" count={1} />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          You are signed out. <LogInAgainLink>Log in</LogInAgainLink>
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
          <span role="alert" className="text-destructive">
            Could not load your account ({load.message}).
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setLoad({ kind: "loading" });
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  const accountEmail = load.email;
  const matches = confirmationMatches(typed, accountEmail);

  async function onDelete() {
    if (!matches || pending) return;
    setPending(true);
    setFieldError(null);
    setFormError(null);
    try {
      const { response, error } = await deleteMe({ body: { confirm_email: typed } });
      if (response?.status === 204) {
        try {
          // The account is gone: clear the cookie session locally (no server call needed).
          await getSupabaseBrowserClient().auth.signOut({ scope: "local" });
        } catch {
          // The API refuses these tokens now anyway; go on to the goodbye page.
        }
        // No kept draft, and a full page load so no rendered page or client cache survives.
        clearStoredDraft();
        window.location.replace(ACCOUNT_DELETED_PATH);
        return;
      }
      if (response?.status === 422) {
        setFieldError(confirmEmailError(error) ?? problemDetail(error, FAILURE));
      } else if (response?.status === 401) {
        setFormError("Your session has ended. Log in again to delete your account.");
      } else {
        setFormError(problemDetail(error, FAILURE, response?.status));
      }
    } catch {
      setFormError("Could not reach the server. Try again.");
    }
    setPending(false);
  }

  return (
    <Card
      aria-labelledby={titleId}
      className="border-destructive/40"
      data-testid="delete-account"
      role="region"
    >
      <CardHeader>
        <CardTitle id={titleId} className="flex items-center gap-2 text-destructive">
          <TriangleAlert className="size-4" aria-hidden="true" />
          Delete my account
        </CardTitle>
        <CardDescription>Danger zone</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        <div className="flex flex-col gap-2 text-sm">
          <p>Deleting your account permanently removes:</p>
          <ul className="list-disc pl-5 text-muted-foreground marker:text-destructive/60">
            <li>your account and your sign-in</li>
            <li>your consents, Preferences and Skill Profile</li>
            <li>every Resume version and every Document you stored</li>
          </ul>
          <p className="text-muted-foreground">
            Stored files and your sign-in are usually removed within minutes. If that fails, we
            retry automatically every day until they are gone.{" "}
            <strong className="text-foreground">This cannot be undone.</strong> There is no grace
            period, and nothing can be restored.
          </p>
        </div>
        <div className="flex flex-col gap-2">
          <label htmlFor={inputId} className="text-sm font-medium">
            To confirm, type your email address:{" "}
            <span className="font-mono break-all">{accountEmail}</span>
          </label>
          <Input
            id={inputId}
            type="email"
            autoComplete="off"
            spellCheck={false}
            value={typed}
            onChange={(e) => {
              setTyped(e.target.value);
              setFieldError(null);
            }}
            aria-invalid={fieldError ? true : undefined}
            aria-describedby={fieldError ? errorId : undefined}
            disabled={pending}
          />
          {fieldError ? (
            <p id={errorId} role="alert" className="text-sm text-destructive">
              {fieldError}
            </p>
          ) : null}
        </div>
        {formError ? (
          <Alert variant="destructive">
            <AlertDescription>
              <span role="alert" className="text-destructive">
                {formError}
              </span>
            </AlertDescription>
          </Alert>
        ) : null}
      </CardContent>
      <CardFooter className="border-t pt-5">
        <Button
          type="button"
          variant="destructive-solid"
          onClick={onDelete}
          disabled={!matches || pending}
        >
          {pending ? <Spinner /> : null}
          {pending ? "Deleting…" : "Delete my account"}
        </Button>
      </CardFooter>
    </Card>
  );
}
