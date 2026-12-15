"use client";

import {
  BriefcaseBusiness,
  GraduationCap,
  Plus,
  RotateCcw,
  RotateCw,
  Undo2,
  Wrench,
  X,
} from "lucide-react";
import { type FormEvent, useCallback, useEffect, useId, useRef, useState } from "react";

import {
  type SkillProfileEdit,
  type SkillProfileOut,
  type SkillRef,
  editSkillProfile,
  getSkillProfile,
  resetSkillProfile,
  suggestSkills,
} from "@/api";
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
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { problemDetail } from "@/lib/resumes";
import {
  POLL_INTERVAL_MS,
  SKILL_TERM_MAX_CHARS,
  SUGGEST_MIN_CHARS,
  cleanResumeText,
  cleanSkillTerm,
  hasEdits,
  precheckSkillTerm,
  shouldKeepPolling,
  skillProfileStatusText,
  skillSourceLabel,
  sourceResumeDeleted,
} from "@/lib/skill-profile";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; profile: SkillProfileOut }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchProfile(): Promise<Load> {
  try {
    const { data, response } = await getSkillProfile();
    if (data) return { kind: "ok", profile: data };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

const SUGGEST_DEBOUNCE_MS = 200;

/**
 * The Student's Skill Profile: skills as removable chips (with where each came from), an
 * add-skill input with vocabulary suggestions, custom skills, and Education / Experience as
 * read-only text. Polls while the Resume is being read. Used by onboarding step 3 and
 * /settings/skills. Everything from the server is rendered as plain text.
 */
export function SkillProfileEditor() {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [timedOut, setTimedOut] = useState(false);
  const [term, setTerm] = useState("");
  const [suggestions, setSuggestions] = useState<SkillRef[]>([]);
  const pollStartedAt = useRef<number | null>(null);
  const inputId = useId();
  const listId = useId();

  const refresh = useCallback(async () => setLoad(await fetchProfile()), []);

  useEffect(() => {
    let active = true;
    fetchProfile().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, []);

  // Poll every 2 s while the extraction is pending, for at most 60 s.
  useEffect(() => {
    if (load.kind !== "ok" || load.profile.status !== "pending") {
      pollStartedAt.current = null;
      return;
    }
    if (timedOut) return;
    const startedAt = pollStartedAt.current ?? Date.now();
    pollStartedAt.current = startedAt;
    let active = true;
    const timer = setTimeout(async () => {
      if (!shouldKeepPolling("pending", startedAt, Date.now())) {
        if (active) setTimedOut(true);
        return;
      }
      const next = await fetchProfile();
      if (!active) return;
      if (next.kind === "error") {
        // A failed poll keeps what is shown; retry on the next tick (same start time).
        setLoad((prev) => (prev.kind === "ok" ? { kind: "ok", profile: prev.profile } : next));
        return;
      }
      setLoad(next);
    }, POLL_INTERVAL_MS);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [load, timedOut]);

  // Vocabulary suggestions for the add-skill input (debounced).
  useEffect(() => {
    const q = cleanSkillTerm(term);
    let active = true;
    const timer = setTimeout(async () => {
      if (q.length < SUGGEST_MIN_CHARS || q.length > SKILL_TERM_MAX_CHARS) {
        if (active) setSuggestions([]);
        return;
      }
      try {
        const { data } = await suggestSkills({ query: { q } });
        if (active) setSuggestions(data ?? []);
      } catch {
        if (active) setSuggestions([]);
      }
    }, SUGGEST_DEBOUNCE_MS);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [term]);

  async function edit(body: SkillProfileEdit, failure: string): Promise<boolean> {
    setBusy(true);
    setMessage(null);
    try {
      const { data, error, response } = await editSkillProfile({ body });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return false;
      }
      if (data) {
        setLoad({ kind: "ok", profile: data });
        return true;
      }
      setMessage(problemDetail(error, failure, response?.status));
      return false;
    } catch {
      setMessage(failure);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function add(raw: string) {
    const precheck = precheckSkillTerm(raw);
    if (precheck) {
      setMessage(precheck);
      return;
    }
    if (await edit({ add: [cleanSkillTerm(raw)] }, "Could not add this skill. Try again.")) {
      setTerm("");
      setSuggestions([]);
    }
  }

  async function reset() {
    setBusy(true);
    setMessage(null);
    try {
      const { data, response } = await resetSkillProfile();
      if (response?.status === 401) setLoad({ kind: "signed-out" });
      else if (data) setLoad({ kind: "ok", profile: data });
      else setMessage("Could not reset your skills. Try again.");
    } catch {
      setMessage("Could not reset your skills. Try again.");
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void add(term);
  }

  async function checkAgain() {
    setTimedOut(false);
    pollStartedAt.current = null;
    await refresh();
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your Skill Profile…" count={2} />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          Your session has ended. <LogInAgainLink />
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive" role="alert">
        <AlertDescription className="text-destructive">
          Could not load your Skill Profile ({load.message}).
        </AlertDescription>
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setMessage(null);
              setLoad({ kind: "loading" });
              fetchProfile().then(setLoad);
            }}
          >
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        </div>
      </Alert>
    );
  }

  const { profile } = load;
  const statusText = skillProfileStatusText(profile);
  return (
    <div className="flex min-w-0 flex-col gap-6" data-testid="skill-profile">
      {statusText ? (
        <div
          role="status"
          className="flex items-center gap-2 text-sm text-muted-foreground"
          data-testid="skill-status"
        >
          {profile.status === "pending" && !timedOut ? <Spinner /> : null}
          {statusText}
        </div>
      ) : null}
      {profile.status === "pending" && timedOut ? (
        <Alert variant="warning">
          <AlertDescription className="text-foreground">
            This is taking longer than usual.
          </AlertDescription>
          <div>
            <Button type="button" variant="outline" size="sm" onClick={checkAgain}>
              <RotateCw aria-hidden="true" />
              Check again
            </Button>
          </div>
        </Alert>
      ) : null}
      {profile.message ? (
        <Alert variant="destructive" role="alert" data-testid="skill-message">
          <AlertDescription className="text-destructive">{profile.message}</AlertDescription>
        </Alert>
      ) : null}
      {sourceResumeDeleted(profile) ? (
        <Alert variant="info" data-testid="skill-source-deleted">
          <AlertDescription>
            The Resume these skills came from was deleted. Your skills are kept; making another
            Resume active reads it again.
          </AlertDescription>
        </Alert>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Skills</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-5">
          {profile.skills.length === 0 ? (
            <EmptyState
              icon={Wrench}
              className="py-6"
              description="No skills yet. Add some below."
            />
          ) : (
            <ul className="flex flex-wrap gap-2" data-testid="skill-chips">
              {profile.skills.map((skill) => (
                <li
                  key={skill.id}
                  className="flex max-w-full min-w-0 items-center gap-1.5 rounded-full border bg-secondary py-1 pr-1 pl-3 text-sm text-secondary-foreground"
                  data-testid={`skill-${skill.id}`}
                >
                  <span className="min-w-0 font-medium break-words [overflow-wrap:anywhere]">
                    {skill.label}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {skillSourceLabel(skill.source)}
                  </span>
                  <button
                    type="button"
                    className="flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground outline-none transition-colors hover:bg-background hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/40 disabled:pointer-events-none disabled:opacity-50"
                    aria-label={`Remove ${skill.label}`}
                    disabled={busy}
                    onClick={() =>
                      void edit({ remove: [skill.id] }, "Could not remove this skill. Try again.")
                    }
                  >
                    <X className="size-3.5" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}

          <form className="flex flex-col gap-2 border-t pt-5" onSubmit={onSubmit}>
            <Label htmlFor={inputId}>Add a skill</Label>
            <div className="flex flex-wrap gap-2">
              <Input
                id={inputId}
                className="flex-1 basis-48"
                value={term}
                maxLength={SKILL_TERM_MAX_CHARS}
                autoComplete="off"
                aria-controls={suggestions.length > 0 ? listId : undefined}
                placeholder="e.g. TypeScript"
                data-testid="skill-input"
                disabled={busy}
                onChange={(e) => setTerm(e.target.value)}
              />
              <Button type="submit" disabled={busy || !cleanSkillTerm(term)}>
                <Plus aria-hidden="true" />
                Add
              </Button>
            </div>
            {suggestions.length > 0 ? (
              <ul id={listId} className="flex flex-wrap gap-2" aria-label="Suggestions">
                {suggestions.map((s) => (
                  <li key={s.id}>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="rounded-full"
                      disabled={busy}
                      onClick={() => void add(s.label)}
                    >
                      <Plus aria-hidden="true" />
                      {s.label}
                    </Button>
                  </li>
                ))}
              </ul>
            ) : null}
            <p className="text-xs text-muted-foreground">
              Skills we don&apos;t recognise are kept as custom skills. They are shown on your
              profile but not used for matching.
            </p>
          </form>

          {message ? (
            <Alert variant="destructive" role="alert" data-testid="skill-error">
              <AlertDescription className="text-destructive">{message}</AlertDescription>
            </Alert>
          ) : null}
        </CardContent>
      </Card>

      {profile.custom.length > 0 ? (
        <Card>
          <CardHeader>
            <CardTitle>Custom skills</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="flex flex-col divide-y" data-testid="custom-skills">
              {profile.custom.map((custom) => (
                <li
                  key={custom}
                  className="flex items-center justify-between gap-2 py-2 text-sm first:pt-0 last:pb-0"
                >
                  <span className="min-w-0 break-words [overflow-wrap:anywhere]">{custom}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      void edit(
                        { remove_custom: [custom] },
                        "Could not remove this skill. Try again.",
                      )
                    }
                  >
                    <X aria-hidden="true" />
                    Remove
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      {profile.removed.length > 0 ? (
        <Card>
          <CardHeader>
            <CardTitle>Removed skills</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="flex flex-wrap gap-2" data-testid="removed-skills">
              {profile.removed.map((skill) => (
                <li key={skill.id}>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="rounded-full"
                    disabled={busy}
                    onClick={() => void add(skill.label)}
                  >
                    <Undo2 aria-hidden="true" />
                    Restore {skill.label}
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      <div className="grid min-w-0 grid-cols-1 gap-6 md:grid-cols-2">
        <Card className="min-w-0">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <GraduationCap className="size-4 text-muted-foreground" aria-hidden="true" />
              Education
            </CardTitle>
          </CardHeader>
          <CardContent>
            {profile.education.length === 0 ? (
              <CardDescription>Nothing found in your Resume.</CardDescription>
            ) : (
              <ul className="flex flex-col gap-2" data-testid="education">
                {profile.education.map((entry, i) => (
                  <li
                    key={i}
                    className="min-w-0 rounded-lg border bg-muted/30 p-3 text-sm break-words whitespace-pre-line [overflow-wrap:anywhere]"
                  >
                    {cleanResumeText(entry)}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card className="min-w-0">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <BriefcaseBusiness className="size-4 text-muted-foreground" aria-hidden="true" />
              Experience
            </CardTitle>
          </CardHeader>
          <CardContent>
            {profile.experience.length === 0 ? (
              <CardDescription>Nothing found in your Resume.</CardDescription>
            ) : (
              <ul className="flex flex-col gap-2" data-testid="experience">
                {profile.experience.map((entry, i) => (
                  <li
                    key={i}
                    className="min-w-0 rounded-lg border bg-muted/30 p-3 text-sm break-words whitespace-pre-line [overflow-wrap:anywhere]"
                  >
                    {cleanResumeText(entry)}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      {hasEdits(profile) ? (
        <div>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button type="button" variant="outline" disabled={busy}>
                <RotateCcw aria-hidden="true" />
                Reset to extracted
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Reset your skills?</AlertDialogTitle>
                <AlertDialogDescription>
                  Every skill you added, removed or entered as a custom skill will be dropped,
                  and your skills will be exactly what was read from your Resume.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction onClick={() => void reset()}>Reset</AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      ) : null}
    </div>
  );
}
