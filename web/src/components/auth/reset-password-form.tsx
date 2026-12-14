"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { FORGOT_PASSWORD_PATH, HOME_PATH } from "@/lib/auth-paths";
import { MIN_PASSWORD_LENGTH, passwordProblem } from "@/lib/password";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

type State =
  | { kind: "checking" }
  | { kind: "no-session" }
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "error"; message: string };

/** Sets a new password for the recovery session that /auth/callback established. */
export function ResetPasswordForm() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [state, setState] = useState<State>({ kind: "checking" });

  useEffect(() => {
    let cancelled = false;
    getSupabaseBrowserClient()
      .auth.getUser()
      .then(({ data }) => {
        if (!cancelled) setState({ kind: data.user ? "idle" : "no-session" });
      })
      .catch(() => {
        if (!cancelled) setState({ kind: "no-session" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const problem = passwordProblem(password, confirm);
    if (problem) {
      setState({ kind: "error", message: problem });
      return;
    }
    setState({ kind: "pending" });
    try {
      const { error } = await getSupabaseBrowserClient().auth.updateUser({ password });
      if (error) {
        setState({
          kind: "error",
          message:
            error.code === "same_password"
              ? "Choose a password you have not used before."
              : error.code === "weak_password"
                ? "That password is too weak. Use a longer or less common one."
                : "Could not change the password. Request a new reset link and try again.",
        });
        return;
      }
      router.replace(HOME_PATH);
      router.refresh();
    } catch {
      setState({ kind: "error", message: "Something went wrong. Try again in a moment." });
    }
  }

  if (state.kind === "checking") {
    return <p className="text-sm text-muted-foreground">Checking your link…</p>;
  }
  if (state.kind === "no-session") {
    return (
      <div className="flex flex-col gap-4">
        <Alert variant="warning">
          <AlertDescription>
            This reset link is invalid or has expired. Reset links work once, and only in the
            browser that asked for them.
          </AlertDescription>
        </Alert>
        <Button asChild>
          <Link href={FORGOT_PASSWORD_PATH}>Send a new reset link</Link>
        </Button>
      </div>
    );
  }

  const pending = state.kind === "pending";
  const failed = state.kind === "error";
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <Label htmlFor="reset-password">New password</Label>
        <Input
          id="reset-password"
          type="password"
          name="password"
          required
          minLength={MIN_PASSWORD_LENGTH}
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          aria-invalid={failed || undefined}
          aria-describedby={failed ? "reset-error" : "reset-hint"}
        />
        <p id="reset-hint" className="text-xs text-muted-foreground">
          At least {MIN_PASSWORD_LENGTH} characters.
        </p>
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="reset-confirm">Confirm new password</Label>
        <Input
          id="reset-confirm"
          type="password"
          name="confirm"
          required
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          aria-invalid={failed || undefined}
        />
      </div>
      {state.kind === "error" ? (
        <Alert variant="destructive" role="alert" id="reset-error" className="py-2.5">
          <AlertDescription className="text-destructive">{state.message}</AlertDescription>
        </Alert>
      ) : null}
      <Button type="submit" size="lg" className="w-full" disabled={pending}>
        {pending ? <Spinner /> : null}
        Set new password
      </Button>
    </form>
  );
}
