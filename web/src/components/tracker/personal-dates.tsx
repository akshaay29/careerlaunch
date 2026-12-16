"use client";

import { useId, useState } from "react";

import { type ApplicationOut, updateApplication } from "@/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import {
  FOLLOW_UP_LABEL,
  MIN_APPLIED_ON,
  PERSONAL_DEADLINE_LABEL,
  maxPersonalDate,
  personalDatesChanged,
  personalDatesPayload,
} from "@/lib/tracker";

type Dates = Pick<ApplicationOut, "id" | "personal_deadline" | "follow_up_on" | "today">;

/**
 * My own deadline and follow-up date for a saved job (spec-fresher-polish): two date boxes
 * and Save. Both show in the dashboard's Upcoming deadlines. An empty box clears the date.
 * `onSaved` gets the updated Application; `onSignedOut` a 401.
 */
export function PersonalDates({
  application,
  onSaved,
  onSignedOut,
  compact = false,
}: {
  application: Dates;
  onSaved: (updated: ApplicationOut) => void;
  onSignedOut?: () => void;
  compact?: boolean;
}) {
  const deadlineId = useId();
  const followUpId = useId();
  const [deadline, setDeadline] = useState(application.personal_deadline ?? "");
  const [followUp, setFollowUp] = useState(application.follow_up_on ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const changed = personalDatesChanged(application, deadline, followUp);
  const max = maxPersonalDate(application.today) || undefined;

  async function save() {
    setBusy(true);
    setMessage(null);
    try {
      const { data, response } = await updateApplication({
        path: { application_id: application.id },
        body: personalDatesPayload(deadline, followUp),
      });
      if (data) {
        setDeadline(data.personal_deadline ?? "");
        setFollowUp(data.follow_up_on ?? "");
        onSaved(data);
      } else if (response?.status === 401) {
        onSignedOut?.();
      } else {
        setMessage("Could not save the dates. Use dates from 2000 up to 5 years ahead.");
      }
    } catch {
      setMessage("Could not save the dates. Try again.");
    }
    setBusy(false);
  }

  return (
    <div className="flex flex-col gap-2" data-testid={`personal-dates-${application.id}`}>
      <div className={compact ? "flex flex-wrap items-end gap-3" : "grid gap-4 sm:grid-cols-2"}>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={deadlineId} className="text-sm font-medium">
            {PERSONAL_DEADLINE_LABEL}
          </label>
          <Input
            id={deadlineId}
            type="date"
            value={deadline}
            min={MIN_APPLIED_ON}
            max={max}
            disabled={busy}
            onChange={(e) => setDeadline(e.target.value)}
            className="w-auto"
            data-testid="personal-deadline"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={followUpId} className="text-sm font-medium">
            {FOLLOW_UP_LABEL}
          </label>
          <Input
            id={followUpId}
            type="date"
            value={followUp}
            min={MIN_APPLIED_ON}
            max={max}
            disabled={busy}
            onChange={(e) => setFollowUp(e.target.value)}
            className="w-auto"
            data-testid="follow-up-on"
          />
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy || !changed}
          onClick={() => void save()}
          data-testid="personal-dates-save"
        >
          {busy ? <Spinner /> : null}
          {busy ? "Saving…" : "Save dates"}
        </Button>
        <p className="text-xs text-muted-foreground">Shown in your Upcoming deadlines.</p>
      </div>
      {message ? (
        <p role="alert" className="text-xs text-destructive">
          {message}
        </p>
      ) : null}
    </div>
  );
}
