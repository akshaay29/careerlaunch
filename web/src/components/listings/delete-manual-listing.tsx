"use client";

import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { deleteManualListing } from "@/api";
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
import { TRACKER_PATH } from "@/lib/auth-paths";
import { DELETE_MANUAL_LISTING_FAILED, deleteManualListingText } from "@/lib/manual-listing";

/**
 * Delete a job the Student added from another site (a manual Listing: only its owner can open
 * it). The API deletes its Application too, so the confirmation says so when it is tracked.
 * On success (or a 404: already gone) it goes to the Tracker.
 */
export function DeleteManualListing({
  listingId,
  tracked,
}: {
  listingId: string;
  tracked: boolean;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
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
    try {
      const { response } = await deleteManualListing({ path: { listing_id: listingId } });
      if (!mounted.current) return;
      if (response?.ok || response?.status === 404) {
        router.push(TRACKER_PATH);
        return;
      }
      setMessage(DELETE_MANUAL_LISTING_FAILED);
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
      {message ? (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      ) : null}
    </div>
  );
}
