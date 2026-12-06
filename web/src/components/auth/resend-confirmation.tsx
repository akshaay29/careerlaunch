"use client";

import { useId, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { getSupabaseBrowserClient } from "@/lib/supabase/client";

import { authRedirects } from "./auth-redirects";

type State = "idle" | "sending" | "sent" | "error";

/** "Resend the confirmation email" for an email/password sign-up. */
export function ResendConfirmation({ initialEmail = "" }: { initialEmail?: string }) {
  const [email, setEmail] = useState(initialEmail);
  const [state, setState] = useState<State>("idle");
  const id = useId();

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setState("sending");
    try {
      const { error } = await getSupabaseBrowserClient().auth.resend({
        type: "signup",
        email: email.trim(),
        options: { emailRedirectTo: authRedirects().callback },
      });
      setState(error ? "error" : "sent");
    } catch {
      setState("error");
    }
  }

  return (
    <form
      onSubmit={onSubmit}
      className="flex flex-col gap-3 rounded-lg border bg-muted/30 p-4"
      aria-label="Resend confirmation email"
    >
      <div className="flex flex-col gap-2">
        <Label htmlFor={`${id}-email`}>Email</Label>
        <Input
          id={`${id}-email`}
          type="email"
          required
          autoComplete="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </div>
      <Button type="submit" variant="secondary" className="w-full" disabled={state === "sending"}>
        {state === "sending" ? <Spinner /> : null}
        Resend confirmation email
      </Button>
      {state === "sent" ? (
        <Alert variant="success" role="status" className="py-2.5">
          <AlertDescription>
            If that address has a pending sign-up, a new link is on its way.
          </AlertDescription>
        </Alert>
      ) : null}
      {state === "error" ? (
        <Alert variant="destructive" role="alert" className="py-2.5">
          <AlertDescription className="text-destructive">
            Could not send the email. Wait a minute and try again.
          </AlertDescription>
        </Alert>
      ) : null}
    </form>
  );
}
