"use client";

import { ArrowLeft, MailCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { LOGIN_PATH, RESET_PASSWORD_PATH } from "@/lib/auth-paths";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

type State =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "error"; message: string }
  | { kind: "sent"; email: string };

/** Asks Supabase to email a password-reset link that returns through /auth/callback. */
export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [state, setState] = useState<State>({ kind: "idle" });

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setState({ kind: "pending" });
    const address = email.trim();
    try {
      const redirectTo = `${window.location.origin}/auth/callback?next=${encodeURIComponent(
        RESET_PASSWORD_PATH,
      )}`;
      const { error } = await getSupabaseBrowserClient().auth.resetPasswordForEmail(address, {
        redirectTo,
      });
      // Supabase answers the same whether or not the address has an account, so this page
      // never reveals which emails are registered. Only rate limits and outages are errors.
      if (error) {
        setState({
          kind: "error",
          message:
            error.status === 429
              ? "Too many requests. Wait a minute and try again."
              : "Could not send the email. Try again in a moment.",
        });
        return;
      }
      setState({ kind: "sent", email: address });
    } catch {
      setState({ kind: "error", message: "Something went wrong. Try again in a moment." });
    }
  }

  if (state.kind === "sent") {
    return (
      <section className="flex flex-col gap-4" aria-live="polite">
        <div className="flex flex-col items-center gap-3 rounded-lg border border-success/25 bg-success/5 px-4 py-6 text-center">
          <span className="flex size-10 items-center justify-center rounded-full bg-success/15 text-success">
            <MailCheck className="size-5" aria-hidden="true" />
          </span>
          <h2 className="text-lg font-semibold tracking-tight">Check your email</h2>
          <p className="text-sm text-muted-foreground">
            If <span className="font-medium break-all text-foreground">{state.email}</span> has a
            CareerLaunch account, a link to reset your password is on its way. Open it in this
            browser. It works once and expires after a while.
          </p>
        </div>
        <p className="text-xs text-muted-foreground">
          Signed up with Google? There is no password to reset: use Continue with Google on the
          log in page.
        </p>
        <BackToLogin />
      </section>
    );
  }

  const pending = state.kind === "pending";
  const failed = state.kind === "error";
  return (
    <div className="flex flex-col gap-6">
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor="forgot-email">Email</Label>
          <Input
            id="forgot-email"
            type="email"
            name="email"
            required
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            aria-invalid={failed || undefined}
            aria-describedby={failed ? "forgot-error" : undefined}
          />
        </div>
        {state.kind === "error" ? (
          <Alert variant="destructive" role="alert" id="forgot-error" className="py-2.5">
            <AlertDescription className="text-destructive">{state.message}</AlertDescription>
          </Alert>
        ) : null}
        <Button type="submit" size="lg" className="w-full" disabled={pending}>
          {pending ? <Spinner /> : null}
          Send reset link
        </Button>
      </form>
      <BackToLogin />
    </div>
  );
}

function BackToLogin() {
  return (
    <Button asChild variant="ghost" className="self-start">
      <Link href={LOGIN_PATH}>
        <ArrowLeft aria-hidden="true" />
        Back to log in
      </Link>
    </Button>
  );
}
