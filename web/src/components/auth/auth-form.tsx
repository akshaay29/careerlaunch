"use client";

import { MailCheck } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { FORGOT_PASSWORD_PATH, LOGIN_PATH, SIGNUP_PATH } from "@/lib/auth-paths";
import { GOOGLE_AUTH_ENABLED } from "@/lib/google-auth";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

import { authRedirects } from "./auth-redirects";
import { GoogleButton } from "./google-button";
import { ResendConfirmation } from "./resend-confirmation";

type Mode = "login" | "signup";
type State =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "error"; message: string; unconfirmed?: boolean }
  | { kind: "check-email"; email: string };

export function AuthForm({ mode }: { mode: Mode }) {
  const router = useRouter();
  const next = useSearchParams().get("next");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [state, setState] = useState<State>({ kind: "idle" });

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setState({ kind: "pending" });
    try {
      await submit();
    } catch {
      setState({ kind: "error", message: "Something went wrong. Try again in a moment." });
    }
  }

  async function submit() {
    const supabase = getSupabaseBrowserClient();
    const redirects = authRedirects(next);
    const address = email.trim();

    if (mode === "signup") {
      const { data, error } = await supabase.auth.signUp({
        email: address,
        password,
        options: { emailRedirectTo: redirects.callback },
      });
      if (error) {
        setState({ kind: "error", message: error.message });
        return;
      }
      if (!data.session) {
        // Email confirmation is required: no session until the link is clicked.
        setState({ kind: "check-email", email: address });
        return;
      }
    } else {
      const { error } = await supabase.auth.signInWithPassword({ email: address, password });
      if (error) {
        const unconfirmed = error.code === "email_not_confirmed";
        setState({
          kind: "error",
          unconfirmed,
          message: unconfirmed
            ? "Confirm your email first. Use the link we sent you, or send a new one."
            : "Wrong email or password.",
        });
        return;
      }
    }
    router.replace(redirects.next);
    router.refresh();
  }

  if (state.kind === "check-email") {
    return (
      <section className="flex flex-col gap-4" aria-live="polite">
        <div className="flex flex-col items-center gap-3 rounded-lg border border-success/25 bg-success/5 px-4 py-6 text-center">
          <span className="flex size-10 items-center justify-center rounded-full bg-success/15 text-success">
            <MailCheck className="size-5" aria-hidden="true" />
          </span>
          <h2 className="text-lg font-semibold tracking-tight">Check your email</h2>
          <p className="text-sm text-muted-foreground">
            We sent a confirmation link to{" "}
            <span className="font-medium break-all text-foreground">{state.email}</span>. Open it
            to finish signing up.
          </p>
        </div>
        <ResendConfirmation initialEmail={state.email} />
      </section>
    );
  }

  const pending = state.kind === "pending";
  const failed = state.kind === "error";
  return (
    <div className="flex flex-col gap-6">
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${mode}-email`}>Email</Label>
          <Input
            id={`${mode}-email`}
            type="email"
            name="email"
            required
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            aria-invalid={failed || undefined}
            aria-describedby={failed ? `${mode}-error` : undefined}
          />
        </div>
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <Label htmlFor={`${mode}-password`}>Password</Label>
            {mode === "login" ? (
              <Link
                href={FORGOT_PASSWORD_PATH}
                className="text-xs font-medium text-primary underline-offset-4 hover:underline"
              >
                Forgot password?
              </Link>
            ) : null}
          </div>
          <Input
            id={`${mode}-password`}
            type="password"
            name="password"
            required
            minLength={mode === "signup" ? 8 : undefined}
            autoComplete={mode === "signup" ? "new-password" : "current-password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-invalid={failed || undefined}
            aria-describedby={
              failed ? `${mode}-error` : mode === "signup" ? `${mode}-password-hint` : undefined
            }
          />
          {mode === "signup" ? (
            <p id={`${mode}-password-hint`} className="text-xs text-muted-foreground">
              At least 8 characters.
            </p>
          ) : null}
        </div>
        {state.kind === "error" ? (
          <Alert variant="destructive" role="alert" id={`${mode}-error`} className="py-2.5">
            <AlertDescription className="text-destructive">{state.message}</AlertDescription>
          </Alert>
        ) : null}
        <Button
          type="submit"
          size="lg"
          className="w-full rounded-full bg-foreground text-background shadow-sm hover:bg-foreground/90"
          disabled={pending}
        >
          {pending ? <Spinner /> : null}
          {mode === "signup" ? "Sign up" : "Log in"}
        </Button>
      </form>
      {state.kind === "error" && state.unconfirmed ? (
        <ResendConfirmation initialEmail={email.trim()} />
      ) : null}
      {GOOGLE_AUTH_ENABLED ? (
        <>
          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            <span className="h-px flex-1 bg-border" />
            or
            <span className="h-px flex-1 bg-border" />
          </div>
          <GoogleButton next={next} />
        </>
      ) : null}
      <p className="text-center text-sm text-muted-foreground">
        {mode === "signup" ? (
          <>
            Already have an account?{" "}
            <Link
              className="font-medium text-primary underline-offset-4 hover:underline"
              href={LOGIN_PATH}
            >
              Log in
            </Link>
          </>
        ) : (
          <>
            New to CareerLaunch?{" "}
            <Link
              className="font-medium text-primary underline-offset-4 hover:underline"
              href={SIGNUP_PATH}
            >
              Sign up
            </Link>
          </>
        )}
      </p>
    </div>
  );
}
