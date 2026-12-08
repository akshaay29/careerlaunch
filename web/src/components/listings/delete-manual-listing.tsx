"use client";

import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { deleteManualListing } from "@/api";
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
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import { TRACKER_PATH } from "@/lib/auth-paths";
import {
  DELETE_MANUAL_LISTING_FAILED,
  deleteManualListingText,
  manualListingDeletedToast,
} from "@/lib/manual-listing";

/**
 * Delete a job the Student added from another site (a manual Listing: only its owner can open
 * it). The API deletes its Application too, so the confirmation says so when it is tracked
 * (`tracked` null: not known, so the cautious wording). On success it shows a toast and goes
 * to the Tracker (a 404, already gone, goes there too); a 401 offers to log in again.
 */
export function DeleteManualListing({
  listingId,
  tracked,
}: {
  listingId: string;
  tracked: boolean | null;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function remove() {
    setBusy(true);
    setMessage(null);
    setSignedOut(false);
    try {
      const { response } = await deleteManualListing({ path: { listing_id: listingId } });
      if (response?.ok) toast(manualListingDeletedToast(tracked));
      if (!mounted.current) return;
      if (response?.ok || response?.status === 404) {
        router.push(TRACKER_PATH);
        return;
      }
      if (response?.status === 401) setSignedOut(true);
      else setMessage(DELETE_MANUAL_LISTING_FAILED);
    } catch {
      if (mounted.current) setMessage(DELETE_MANUAL_LISTING_FAILED);
    }
    if (mounted.current) setBusy(false);
  }

  const text = deleteManualListingText(tracked);
  return (
    <div className="flex flex-col gap-1.5">
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button
            type="button"
            variant="outline"
            className="text-destructive hover:text-destructive"
            disabled={busy}
            data-testid="delete-manual-listing"
          >
            {busy ? <Spinner /> : <Trash2 aria-hidden="true" />}
            Delete job
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this job?</AlertDialogTitle>
            <AlertDialogDescription>{text}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={() => void remove()}>Delete</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {signedOut ? (
        <p role="alert" className="text-sm">
          Your session has ended. <LogInAgainLink />
        </p>
      ) : null}
      {message ? (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      ) : null}
    </div>
  );
}
