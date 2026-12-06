"use client";

import { Download, FileText, RotateCw, Star, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  type ResumeVersion,
  activateResume,
  deleteResume,
  getResumeDownload,
  listResumes,
  uploadResume,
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  RESUME_ACCEPT,
  formatBytes,
  mergeResumePages,
  precheckResumeFile,
  problemDetail,
  resumeTypeLabel,
} from "@/lib/resumes";

const PAGE_SIZE = 20;

type Load =
  | { kind: "loading" }
  | { kind: "ok"; items: ResumeVersion[]; nextCursor: string | null }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchPage(cursor?: string): Promise<Load> {
  try {
    const { data, response } = await listResumes({
      query: cursor ? { limit: PAGE_SIZE, cursor } : { limit: PAGE_SIZE },
    });
    if (data) return { kind: "ok", items: data.items, nextCursor: data.next_cursor ?? null };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString();
}

/**
 * Upload Resume versions and manage them: make one active, download (short-lived signed
 * link), delete (confirmed). Used by onboarding step 2 and /settings/resumes. Filenames and
 * server messages are rendered as plain text.
 */
export function ResumeManager() {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => setLoad(await fetchPage()), []);

  useEffect(() => {
    let active = true;
    fetchPage().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, []);

  function start(id: string) {
    setBusy(id);
    setMessage(null);
    setNotice(null);
  }

  async function upload(file: File) {
    const precheck = precheckResumeFile(file);
    if (precheck) {
      setMessage(precheck);
      // Clear the input so choosing the same file again fires onChange.
      if (fileInput.current) fileInput.current.value = "";
      return;
    }
    start("upload");
    try {
      const { data, error, response } = await uploadResume({ body: { file } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (data) {
        setNotice(
          data.is_active
            ? `Uploaded "${data.filename}". It is your active Resume.`
            : `Uploaded "${data.filename}". Choose "Make active" to use it instead.`,
        );
        await refresh();
      } else {
        setMessage(problemDetail(error, "Could not upload your Resume. Try again.", response?.status));
      }
    } catch {
      setMessage("Could not upload your Resume. Try again.");
    } finally {
      setBusy(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function makeActive(item: ResumeVersion) {
    start(item.id);
    try {
      const { data, error, response } = await activateResume({ path: { resume_id: item.id } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (data) await refresh();
      else setMessage(problemDetail(error, "Could not change your active Resume. Try again.", response?.status));
    } catch {
      setMessage("Could not change your active Resume. Try again.");
    } finally {
      setBusy(null);
    }
  }

  async function download(item: ResumeVersion) {
    start(item.id);
    try {
      const { data, error, response } = await getResumeDownload({ path: { resume_id: item.id } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      // The signed link is short-lived and downloads as an attachment; open it right away.
      if (data) window.location.assign(data.url);
      else setMessage(problemDetail(error, "Could not prepare the download. Try again.", response?.status));
    } catch {
      setMessage("Could not prepare the download. Try again.");
    } finally {
      setBusy(null);
    }
  }

  async function remove(item: ResumeVersion) {
    start(item.id);
    try {
      const { error, response } = await deleteResume({ path: { resume_id: item.id } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (response?.ok) {
        setNotice(
          item.is_active
            ? `Deleted "${item.filename}". You have no active Resume now: make another version active or upload one.`
            : `Deleted "${item.filename}".`,
        );
        await refresh();
      } else {
        setMessage(problemDetail(error, "Could not delete this version. Try again.", response?.status));
      }
    } catch {
      setMessage("Could not delete this version. Try again.");
    } finally {
      setBusy(null);
    }
  }

  async function loadMore(cursor: string) {
    start("more");
    const next = await fetchPage(cursor);
    setBusy(null);
    if (next.kind === "ok") {
      setLoad((prev) =>
        prev.kind === "ok"
          ? { kind: "ok", items: mergeResumePages(prev.items, next.items), nextCursor: next.nextCursor }
          : next,
      );
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more versions. Try again.");
    }
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your Resumes…" count={2} />;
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
          Could not load your Resumes ({load.message}).
        </AlertDescription>
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setMessage(null);
              setLoad({ kind: "loading" });
              fetchPage().then(setLoad);
            }}
          >
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        </div>
      </Alert>
    );
  }

  const { items, nextCursor } = load;
  return (
    <div className="flex flex-col gap-6" data-testid="resume-manager">
      <Card>
        <CardHeader>
          <CardTitle>Upload a Resume</CardTitle>
          <CardDescription>
            PDF or DOCX, 5 MB or smaller. You can keep several versions; one of them is active.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed bg-muted/30 px-4 py-6 text-center">
            <span className="flex size-10 items-center justify-center rounded-full bg-accent text-accent-foreground">
              <Upload className="size-5" aria-hidden="true" />
            </span>
            <input
              ref={fileInput}
              type="file"
              accept={RESUME_ACCEPT}
              className="sr-only"
              id="resume-file"
              data-testid="resume-file"
              disabled={busy !== null}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void upload(file);
              }}
            />
            <Button
              type="button"
              disabled={busy !== null}
              onClick={() => fileInput.current?.click()}
            >
              {busy === "upload" ? <Spinner /> : null}
              {busy === "upload" ? "Uploading…" : "Choose a file"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {message ? (
        <Alert variant="destructive" role="alert" data-testid="resume-error">
          <AlertDescription className="text-destructive">{message}</AlertDescription>
        </Alert>
      ) : null}
      {notice ? (
        <Alert variant="success" role="status" data-testid="resume-notice">
          <AlertDescription className="text-foreground">{notice}</AlertDescription>
        </Alert>
      ) : null}

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-semibold tracking-tight">Your versions</h2>
        {items.length === 0 ? (
          <EmptyState icon={FileText} description="You have not uploaded a Resume yet." />
        ) : (
          <ul className="flex flex-col divide-y overflow-hidden rounded-xl border bg-card shadow-xs">
            {items.map((item) => (
              <li
                key={item.id}
                className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
                data-testid={`resume-${item.id}`}
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
                    <FileText className="size-4" aria-hidden="true" />
                  </span>
                  <div className="flex min-w-0 flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="font-medium break-all">{item.filename}</p>
                      {item.is_active ? (
                        <Badge variant="success" data-testid="resume-active">
                          Active
                        </Badge>
                      ) : null}
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {resumeTypeLabel(item.content_type)} · {formatBytes(item.size_bytes)} ·
                      uploaded {formatTime(item.created_at)}
                    </p>
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
                  {!item.is_active ? (
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => makeActive(item)}
                      disabled={busy !== null}
                    >
                      <Star aria-hidden="true" />
                      Make active
                    </Button>
                  ) : null}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => download(item)}
                    disabled={busy !== null}
                  >
                    <Download aria-hidden="true" />
                    Download
                  </Button>
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button type="button" variant="destructive" size="sm" disabled={busy !== null}>
                        <Trash2 aria-hidden="true" />
                        Delete
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>Delete this version?</AlertDialogTitle>
                        <AlertDialogDescription>
                          {item.is_active
                            ? `"${item.filename}" is your active Resume. After deleting it, no version will be active until you choose one or upload another. This cannot be undone.`
                            : `"${item.filename}" will be deleted. This cannot be undone.`}
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction onClick={() => remove(item)}>Delete</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                </div>
              </li>
            ))}
          </ul>
        )}
        {nextCursor ? (
          <div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy !== null}
              onClick={() => loadMore(nextCursor)}
            >
              {busy === "more" ? <Spinner /> : null}
              Show older versions
            </Button>
          </div>
        ) : null}
      </section>
    </div>
  );
}
