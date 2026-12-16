"use client";

import { Plus } from "lucide-react";
import { type FormEvent, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { precheckToken } from "@/lib/provider-key";
import { KEY_TERMS_NOTE, LABEL_MAX_LENGTH, precheckLabel } from "@/lib/provider-keys";

export type AddFormResult = { field: "token" | "label" | null; message: string } | null;

/**
 * The "Add a key" form: a label (optional) and the token. The token is a password field, sent
 * once and cleared on success; it is never shown again or kept anywhere else.
 */
export function ProviderKeyAddForm({
  onAdd,
  pending,
  hasKeys,
  onCancel,
}: {
  /** Resolves with an error to show, or null when the key was added. */
  onAdd: (label: string, token: string) => Promise<AddFormResult>;
  pending: boolean;
  hasKeys: boolean;
  onCancel?: () => void;
}) {
  const labelId = useId();
  const tokenId = useId();
  const labelErrorId = `${labelId}-error`;
  const tokenErrorId = `${tokenId}-error`;
  const [label, setLabel] = useState("");
  const [token, setToken] = useState("");
  const [labelError, setLabelError] = useState<string | null>(null);
  const [tokenError, setTokenError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    setFormError(null);
    const labelProblem = precheckLabel(label);
    const tokenProblem = precheckToken(token);
    setLabelError(labelProblem);
    setTokenError(tokenProblem);
    if (labelProblem || tokenProblem) return;
    const failure = await onAdd(label, token.trim());
    if (!failure) {
      setLabel("");
      setToken("");
      return;
    }
    if (failure.field === "label") setLabelError(failure.message);
    else if (failure.field === "token") setTokenError(failure.message);
    else setFormError(failure.message);
  }

  return (
    <form
      className="flex flex-col gap-3 rounded-lg border p-4"
      onSubmit={submit}
      noValidate
      data-testid="provider-key-add-form"
      aria-label={hasKeys ? "Add another Apify key" : "Add your Apify key"}
    >
      <div className="flex flex-col gap-1.5">
        <label htmlFor={labelId} className="text-sm font-medium">
          Label <span className="font-normal text-muted-foreground">(optional)</span>
        </label>
        <Input
          id={labelId}
          type="text"
          autoComplete="off"
          maxLength={LABEL_MAX_LENGTH * 2}
          value={label}
          placeholder="For example, My second account"
          onChange={(e) => {
            setLabel(e.target.value);
            setLabelError(null);
          }}
          aria-invalid={labelError ? true : undefined}
          aria-describedby={labelError ? labelErrorId : undefined}
          disabled={pending}
          data-testid="provider-key-add-label"
        />
        {labelError ? (
          <p id={labelErrorId} role="alert" className="text-sm text-destructive">
            {labelError}
          </p>
        ) : null}
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={tokenId} className="text-sm font-medium">
          Apify token
        </label>
        <Input
          id={tokenId}
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={token}
          onChange={(e) => {
            setToken(e.target.value);
            setTokenError(null);
          }}
          aria-invalid={tokenError ? true : undefined}
          aria-describedby={tokenError ? tokenErrorId : undefined}
          disabled={pending}
          className="font-mono"
          data-testid="provider-key-add-token"
        />
        {tokenError ? (
          <p id={tokenErrorId} role="alert" className="text-sm text-destructive">
            {tokenError}
          </p>
        ) : null}
      </div>
      <p className="text-xs text-muted-foreground" data-testid="provider-key-terms-note">
        {KEY_TERMS_NOTE}
      </p>
      {formError ? (
        <p role="alert" className="text-sm text-destructive">
          {formError}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={pending} data-testid="provider-key-add-submit">
          {pending ? <Spinner /> : <Plus aria-hidden="true" />}
          {pending ? "Checking with Apify…" : hasKeys ? "Add key" : "Save"}
        </Button>
        {onCancel ? (
          <Button type="button" variant="ghost" disabled={pending} onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
  );
}
