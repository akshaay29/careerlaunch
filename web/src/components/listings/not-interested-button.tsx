"use client";

import { EyeOff } from "lucide-react";
import { useState } from "react";

import { hideJob, unhideJob } from "@/api";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import {
  HIDE_FAILED_MESSAGE,
  HIDDEN_MESSAGE,
  NOT_INTERESTED_LABEL,
  RESTORED_MESSAGE,
  UNDO_FAILED_MESSAGE,
  UNDO_LABEL,
} from "@/lib/hidden-jobs";

/**
 * "Not interested" (spec-fresher-polish): hides the Listing from my feed, its counts and my top
 * matches (only for me; the job itself is unchanged), with an Undo in the toast. `onHidden`
 * runs once it is hidden (the feed drops the card); `onRestored` after Undo.
 */
export function NotInterestedButton({
  listingId,
  onHidden,
  onRestored,
  size = "sm",
}: {
  listingId: string;
  onHidden?: () => void;
  onRestored?: () => void;
  size?: "sm" | "default";
}) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);

  async function undo() {
    try {
      const { response } = await unhideJob({ path: { listing_id: listingId } });
      if (response?.ok) {
        toast(RESTORED_MESSAGE);
        onRestored?.();
        return;
      }
    } catch {
      // reported below
    }
    toast(UNDO_FAILED_MESSAGE, "error");
  }

  async function hide() {
    setBusy(true);
    let ok = false;
    try {
      const { response } = await hideJob({ path: { listing_id: listingId } });
      ok = response?.ok ?? false;
    } catch {
      ok = false;
    }
    setBusy(false);
    if (!ok) {
      toast(HIDE_FAILED_MESSAGE, "error");
      return;
    }
    toast(HIDDEN_MESSAGE, "success", {
      label: UNDO_LABEL,
      onClick: () => void undo(),
      testId: "not-interested-undo",
    });
    onHidden?.();
  }

  return (
    <Button
      type="button"
      variant="ghost"
      size={size}
      disabled={busy}
      onClick={hide}
      className="text-muted-foreground"
      data-testid="not-interested"
    >
      {busy ? <Spinner /> : <EyeOff aria-hidden="true" />}
      {NOT_INTERESTED_LABEL}
    </Button>
  );
}
