"use client";

import { Pencil, Power, RefreshCw, ShieldCheck, Trash2, Wallet } from "lucide-react";
import { type FormEvent, type ReactNode, useId, useState } from "react";

import type { ProviderKeyOut } from "@/api";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Spinner } from "@/components/ui/spinner";
import { maskedHint, precheckToken } from "@/lib/provider-key";
import {
  capInputValue,
  keyBadges,
  keyDetail,
  keySpendLine,
  precheckKeyCap,
  precheckLabel,
  spendFraction,
} from "@/lib/provider-keys";

/** What a row's action reports: an error to show in the row, or null when it worked. */
export type RowResult = { message: string } | null;

export type RowActions = {
  rename: (id: string, label: string) => Promise<RowResult>;
  setEnabled: (id: string, enabled: boolean) => Promise<RowResult>;
  setCap: (id: string, cap: number | null) => Promise<RowResult>;
  recheck: (id: string) => Promise<RowResult>;
  replaceToken: (id: string, token: string) => Promise<RowResult>;
  remove: (id: string) => Promise<RowResult>;
};

type Editing = "rename" | "cap" | "token" | null;

function Editor({
  label,
  children,
  onSubmit,
  onCancel,
  pending,
  submitText,
  error,
  errorId,
  testId,
}: {
  label: ReactNode;
  children: ReactNode;
  onSubmit: () => void;
  onCancel: () => void;
  pending: boolean;
  submitText: string;
  error: string | null;
  errorId: string;
  testId: string;
}) {
  return (
    <form
      className="flex flex-col gap-2 rounded-md border bg-background p-3"
      noValidate
      data-testid={testId}
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      {label}
      {children}
      {error ? (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" size="sm" disabled={pending}>
          {pending ? <Spinner /> : null}
          {submitText}
        </Button>
        <Button type="button" size="sm" variant="ghost" disabled={pending} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** One key of the pool: label, status, spend, and its actions (rename, switch on or off,
 * re-check, change the cap, replace the token, remove). The component only holds the open
 * editor and its text; every rule is in `@/lib/provider-keys`. */
export function ProviderKeyRow({
  keyInfo: key,
  actions,
  busy,
  isNext,
  perRunCap,
}: {
  keyInfo: ProviderKeyOut;
  actions: RowActions;
  /** Another action is running (every button waits). */
  busy: boolean;
  /** The key the next run will use. */
  isNext: boolean;
  perRunCap?: number | null;
}) {
  const uid = useId();
  const [editing, setEditing] = useState<Editing>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState<string | null>(null);

  const badges = keyBadges(key);
  const detail = keyDetail(key);
  const errorId = `${uid}-error`;

  function open(kind: Exclude<Editing, null>) {
    setError(null);
    setEditing(kind);
    setText(kind === "rename" ? key.label : kind === "cap" ? capInputValue(key) : "");
  }
  function close() {
    setEditing(null);
    setText("");
    setError(null);
  }

  async function run(name: string, work: () => Promise<RowResult>): Promise<boolean> {
    setError(null);
    setWorking(name);
    const result = await work();
    setWorking(null);
    if (result) {
      setError(result.message);
      return false;
    }
    return true;
  }

  async function submitEditor() {
    if (editing === "rename") {
      const problem = precheckLabel(text, true);
      if (problem) return setError(problem);
      if (await run("rename", () => actions.rename(key.id, text))) close();
    } else if (editing === "cap") {
      const check = precheckKeyCap(text, perRunCap);
      if (!check.ok) return setError(check.message);
      if (await run("cap", () => actions.setCap(key.id, check.value))) close();
    } else if (editing === "token") {
      const problem = precheckToken(text);
      if (problem) return setError(problem);
      if (await run("token", () => actions.replaceToken(key.id, text.trim()))) close();
    }
  }

  const disabled = busy || working !== null;
  const inputId = `${uid}-input`;
  const describedBy = error ? errorId : undefined;

  return (
    <li
      className="flex flex-col gap-3 rounded-lg border bg-muted/30 px-4 py-3"
      data-testid="provider-key-row"
      data-key-id={key.id}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="flex min-w-0 flex-col gap-0.5">
          <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
            <span className="min-w-0 break-words" data-testid="provider-key-label">
              {key.label}
            </span>
            {isNext ? (
              <Badge variant="brand" data-testid="provider-key-next">
                Used next
              </Badge>
            ) : null}
          </p>
          <p className="text-xs text-muted-foreground">
            Token{" "}
            <span
              className="font-mono"
              data-testid={key.is_primary ? "provider-key-hint" : undefined}
            >
              {maskedHint(key.last4)}
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5" data-testid="provider-key-status">
          {badges.map((b) => (
            <Badge key={b.text} variant={b.tone}>
              {b.text}
            </Badge>
          ))}
        </div>
      </div>

      <div className="flex flex-col gap-1.5">
        <p className="text-xs text-muted-foreground" data-testid="provider-key-spend">
          {keySpendLine(key)}
        </p>
        <Progress
          value={spendFraction(key)}
          max={1}
          role="progressbar"
          aria-label={`${key.label}: share of the monthly cap spent`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(spendFraction(key) * 100)}
        />
        {detail ? <p className="text-xs text-foreground">{detail}</p> : null}
      </div>

      {editing === "rename" ? (
        <Editor
          testId="provider-key-rename-form"
          label={
            <label htmlFor={inputId} className="text-sm font-medium">
              Label
            </label>
          }
          onSubmit={submitEditor}
          onCancel={close}
          pending={working === "rename"}
          submitText="Save label"
          error={error}
          errorId={errorId}
        >
          <Input
            id={inputId}
            autoFocus
            autoComplete="off"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setError(null);
            }}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy}
          />
        </Editor>
      ) : null}

      {editing === "cap" ? (
        <Editor
          testId="provider-key-cap-form"
          label={
            <label htmlFor={inputId} className="text-sm font-medium">
              Monthly cap for this key (USD)
            </label>
          }
          onSubmit={submitEditor}
          onCancel={close}
          pending={working === "cap"}
          submitText="Save cap"
          error={error}
          errorId={errorId}
        >
          <Input
            id={inputId}
            autoFocus
            inputMode="decimal"
            autoComplete="off"
            value={text}
            placeholder="Blank uses your default cap"
            onChange={(e) => {
              setText(e.target.value);
              setError(null);
            }}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy}
            className="w-44 tabular-nums"
          />
        </Editor>
      ) : null}

      {editing === "token" ? (
        <Editor
          testId="provider-key-token-form"
          label={
            <label htmlFor={inputId} className="text-sm font-medium">
              New Apify token
            </label>
          }
          onSubmit={submitEditor}
          onCancel={close}
          pending={working === "token"}
          submitText="Check and replace"
          error={error}
          errorId={errorId}
        >
          <Input
            id={inputId}
            type="password"
            autoFocus
            autoComplete="off"
            spellCheck={false}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setError(null);
            }}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy}
            className="font-mono"
          />
        </Editor>
      ) : null}

      {editing === null && error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => open("rename")}
          aria-label={`Rename ${key.label}`}
        >
          <Pencil aria-hidden="true" />
          Rename
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => void run("enable", () => actions.setEnabled(key.id, !key.enabled))}
          aria-label={`${key.enabled ? "Disable" : "Enable"} ${key.label}`}
        >
          {working === "enable" ? <Spinner /> : <Power aria-hidden="true" />}
          {key.enabled ? "Disable" : "Enable"}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => void run("recheck", () => actions.recheck(key.id))}
          aria-label={`Re-check ${key.label} with Apify`}
        >
          {working === "recheck" ? <Spinner /> : <ShieldCheck aria-hidden="true" />}
          Re-check
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => open("cap")}
          aria-label={`Change the monthly cap of ${key.label}`}
        >
          <Wallet aria-hidden="true" />
          Cap
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => open("token")}
          aria-label={`Replace the token of ${key.label}`}
        >
          <RefreshCw aria-hidden="true" />
          Replace token
        </Button>
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              disabled={disabled}
              aria-label={`Remove ${key.label}`}
              data-testid="provider-key-remove"
            >
              <Trash2 aria-hidden="true" />
              Remove
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Remove {key.label}?</AlertDialogTitle>
              <AlertDialogDescription>
                CareerLaunch will stop collecting Listings with this key. Its past runs stay in
                your usage. You can add it again later.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <AlertDialogAction onClick={() => void run("remove", () => actions.remove(key.id))}>
                Remove
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </li>
  );
}
