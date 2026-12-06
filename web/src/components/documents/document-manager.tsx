"use client";

import { Download, Files, FileText, RotateCw, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  type DocumentOut,
  deleteDocument,
  getDocumentDownload,
  listDocuments,
  uploadDocument,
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
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  DOCUMENT_ACCEPT,
  documentTypeLabel,
  mergeDocumentPages,
  precheckDocumentFile,
} from "@/lib/documents";
import { formatBytes, problemDetail } from "@/lib/resumes";

const PAGE_SIZE = 20;

type Load =
  | { kind: "loading" }
  | { kind: "ok"; items: DocumentOut[]; nextCursor: string | null }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchPage(cursor?: string): Promise<Load> {
  try {
    const { data, response } = await listDocuments({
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
 * Store other application files (cover letters, transcripts, certificates) and manage them:
 * download (short-lived signed link) and delete (confirmed). Used by /settings/documents.
 * Filenames and server messages are rendered as plain text; contents are never previewed.
 */
export function DocumentManager() {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  // After an upload or delete: a failed reload keeps the current list (with a message)
  // instead of replacing the manager with a load error. A 401 still signs out.
  const refresh = useCallback(async () => {
    const next = await fetchPage();
    if (next.kind === "error") {
      setMessage("Could not refresh your Documents. Reload the page to see the latest list.");
    } else {
      setLoad(next);
    }
  }, []);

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
    const precheck = precheckDocumentFile(file);
    if (precheck) {
      setNotice(null);
      setMessage(precheck);
      // Clear the input so choosing the same file again fires onChange.
      if (fileInput.current) fileInput.current.value = "";
      return;
    }
    start("upload");
    try {
      const { data, error, response } = await uploadDocument({ body: { file } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (data) {
        setNotice(`Uploaded "${data.filename}".`);
        await refresh();
      } else {
        setMessage(problemDetail(error, "Could not upload your Document. Try again.", response?.status));
      }
    } catch {
      setMessage("Could not upload your Document. Try again.");
    } finally {
      setBusy(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function download(item: DocumentOut) {
    start(item.id);
    try {
      const { data, error, response } = await getDocumentDownload({
        path: { document_id: item.id },
      });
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

  async function remove(item: DocumentOut) {
    start(item.id);
    try {
      const { error, response } = await deleteDocument({ path: { document_id: item.id } });
      if (response?.status === 401) {
        setLoad({ kind: "signed-out" });
        return;
      }
      if (response?.ok) {
        setNotice(`Deleted "${item.filename}".`);
        await refresh();
      } else {
        setMessage(problemDetail(error, "Could not delete this Document. Try again.", response?.status));
      }
    } catch {
      setMessage("Could not delete this Document. Try again.");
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
          ? { kind: "ok", items: mergeDocumentPages(prev.items, next.items), nextCursor: next.nextCursor }
          : next,
      );
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more Documents. Try again.");
    }
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your Documents…" count={2} />;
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
          Could not load your Documents ({load.message}).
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
    <div className="flex flex-col gap-6" data-testid="document-manager">
      <Card>
        <CardHeader>
          <CardTitle>Upload a Document</CardTitle>
          <CardDescription>
            PDF, DOCX or UTF-8 plain text, 5 MB or smaller: cover letters, transcripts,
            certificates.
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
              accept={DOCUMENT_ACCEPT}
              className="sr-only"
              id="document-file"
              data-testid="document-file"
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
        <Alert variant="destructive" role="alert" data-testid="document-error">
          <AlertDescription className="text-destructive">{message}</AlertDescription>
        </Alert>
      ) : null}
      {notice ? (
        <Alert variant="success" role="status" data-testid="document-notice">
          <AlertDescription className="text-foreground">{notice}</AlertDescription>
        </Alert>
      ) : null}

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-semibold tracking-tight">Your Documents</h2>
        {items.length === 0 ? (
          <EmptyState icon={Files} description="You have not uploaded a Document yet." />
        ) : (
          <ul className="flex flex-col divide-y overflow-hidden rounded-xl border bg-card shadow-xs">
            {items.map((item) => (
              <li
                key={item.id}
                className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
                data-testid={`document-${item.id}`}
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
                    <FileText className="size-4" aria-hidden="true" />
                  </span>
                  <div className="flex min-w-0 flex-col gap-1">
                    <p className="font-medium break-all">{item.filename}</p>
                    <p className="text-xs text-muted-foreground">
                      {documentTypeLabel(item.content_type)} · {formatBytes(item.size_bytes)} ·
                      uploaded {formatTime(item.created_at)}
                    </p>
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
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
                        <AlertDialogTitle>Delete this Document?</AlertDialogTitle>
                        <AlertDialogDescription>
                          {`"${item.filename}" will be deleted. This cannot be undone.`}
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
              Show older Documents
            </Button>
          </div>
        ) : null}
      </section>
    </div>
  );
}
