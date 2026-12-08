"use client";

import { Bookmark, BookmarkCheck } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { saveListing } from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import {
  SAVED_LABEL,
  SAVED_TOAST,
  SAVE_LABEL,
  SAVING_LABEL,
  trackerPath,
} from "@/lib/tracker";

/**
 * "Save" for a Listing. Saving is idempotent on the API, so a card does not need to know the
 * saved state first: once saved (or when `applicationId` is given) it becomes "Saved · Open",
 * a link to the Application. `applicationId` is read once: remount (key) to change it.
 * Saving shows a success toast; a failure shows an error toast as well as the inline message.
 * `onChange` is told the Application id once saved (so a parent can keep its own saved state).
 */
export function SaveListingButton({
  listingId,
  applicationId = null,
  onChange,
}: {
  listingId: string;
  applicationId?: string | null;
  onChange?: (applicationId: string) => void;
}) {
  const [saved, setSaved] = useState<string | null>(applicationId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const mounted = useRef(true);
  const { toast } = useToast();

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function onSave() {
    setBusy(true);
    setError(null);
    let message: string | null = null;
    let id: string | null = null;
    let ended = false;
    try {
      const { data, response } = await saveListing({ body: { listing_id: listingId } });
      if (data) id = data.id;
      else if (response?.status === 401) ended = true;
      else if (response?.status === 404) message = "This Listing is no longer available.";
      else message = "Could not save. Try again.";
    } catch {
      message = "Could not save. Try again.";
    }
    if (id) toast(SAVED_TOAST);
    else if (message) toast(message, "error");
    if (id) onChange?.(id);
    if (!mounted.current) return;
    setBusy(false);
    if (id) setSaved(id);
    setSignedOut(ended);
    setError(message);
  }

  if (saved) {
    return (
      <Button asChild size="sm" variant="secondary">
        <Link href={trackerPath(saved)} data-testid="listing-saved">
          <BookmarkCheck className="text-primary" aria-hidden="true" />
          {SAVED_LABEL}
        </Link>
      </Button>
    );
  }
  return (
    <span className="flex flex-col items-end gap-1">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={onSave}
        data-testid="listing-save"
      >
        {busy ? <Spinner /> : <Bookmark aria-hidden="true" />}
        {busy ? SAVING_LABEL : SAVE_LABEL}
      </Button>
      {signedOut ? (
        <span role="alert" className="max-w-56 text-right text-xs">
          Your session has ended.{" "}
          <LogInAgainLink />
        </span>
      ) : null}
      {error ? (
        <span role="alert" className="max-w-56 text-right text-xs text-destructive">
          {error}
        </span>
      ) : null}
    </span>
  );
}
