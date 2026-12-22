"use client";

import { useEffect, useRef, useState } from "react";
import { redirectToLogin } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import { previewKind, TEXT_PREVIEW_LIMIT } from "@/lib/preview";
import { Dialog } from "./Dialog";
import { IconDownload } from "./Icons";
import styles from "./PreviewDialog.module.css";

export interface PreviewTarget {
  name: string;
  mime?: string | null;
  size?: number | null;
  /** URL serving the bytes inline. */
  inlineUrl: string;
  /** URL serving the bytes as an attachment. */
  downloadUrl: string;
}

type TextState =
  | { status: "loading" }
  | { status: "ok"; text: string; truncated: boolean }
  | { status: "error"; message: string };

async function fetchText(url: string, signal: AbortSignal): Promise<{ text: string; truncated: boolean }> {
  const res = await fetch(url, { credentials: "same-origin", signal, cache: "no-store" });
  if (res.status === 401) {
    redirectToLogin();
    throw new Error("Session expired.");
  }
  if (!res.ok) {
    throw new Error(res.status === 503 ? "No copy of this file is reachable right now." : `Could not load file (${res.status}).`);
  }
  if (!res.body) return { text: await res.text(), truncated: false };
  const reader = res.body.getReader();
  const chunks: Uint8Array[] = [];
  let received = 0;
  let truncated = false;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    received += value.byteLength;
    if (received >= TEXT_PREVIEW_LIMIT) {
      truncated = true;
      await reader.cancel();
      break;
    }
  }
  const all = new Uint8Array(Math.min(received, TEXT_PREVIEW_LIMIT));
  let offset = 0;
  for (const c of chunks) {
    const take = Math.min(c.byteLength, all.byteLength - offset);
    if (take <= 0) break;
    all.set(c.subarray(0, take), offset);
    offset += take;
  }
  return { text: new TextDecoder("utf-8", { fatal: false }).decode(all), truncated };
}

/**
 * Ask the server why a file cannot be shown (or confirm it can), fetching at
 * most one byte. Returns null when the content is reachable.
 */
async function probe(url: string, signal: AbortSignal): Promise<string | null> {
  let res: Response;
  try {
    res = await fetch(url, { credentials: "same-origin", signal, cache: "no-store", headers: { Range: "bytes=0-0" } });
  } catch (e) {
    if (signal.aborted) throw e;
    return "Cannot reach the HomeCloud server.";
  }
  void res.body?.cancel().catch(() => {});
  if (res.ok) return null;
  if (res.status === 401) {
    redirectToLogin();
    return "Your session has expired.";
  }
  if (res.status === 503) return "No copy of this file is reachable right now. Try again later.";
  if (res.status === 404) return "This file no longer exists.";
  if (res.status === 403) return "You are not allowed to open this file.";
  return `Could not load the file (${res.status}).`;
}

function PreviewFailed({ message, downloadUrl }: { message: string; downloadUrl: string }) {
  return (
    <div className="state" role="alert">
      <p>{message}</p>
      <a className="btn" href={downloadUrl} download>
        <IconDownload /> Download instead
      </a>
    </div>
  );
}

type MediaKind = "image" | "video" | "audio";
type LoadState = { status: "checking" } | { status: "ok" } | { status: "error"; message: string };

/** Image/video/audio preview that turns load/decode errors into a friendly message. */
function MediaPreview({ kind, target }: { kind: MediaKind; target: PreviewTarget }) {
  const [state, setState] = useState<LoadState>({ status: "ok" });
  const ctrlRef = useRef<AbortController | null>(null);
  useEffect(() => () => ctrlRef.current?.abort(), []);

  const unsupported =
    kind === "image"
      ? "This image could not be displayed. Its format may not be supported by your browser."
      : `Your browser cannot play this ${kind === "video" ? "video" : "audio"} file.`;

  const onError = () => {
    if (ctrlRef.current) return; // already diagnosing
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setState({ status: "checking" });
    probe(target.inlineUrl, ctrl.signal)
      .then((reason) => setState({ status: "error", message: reason ?? unsupported }))
      .catch(() => {});
  };

  if (state.status === "checking") {
    return (
      <div className="state" role="status">
        <div className="spinner" aria-hidden="true" />
        Loading…
      </div>
    );
  }
  if (state.status === "error") return <PreviewFailed message={state.message} downloadUrl={target.downloadUrl} />;
  if (kind === "image") {
    return (
      // eslint-disable-next-line @next/next/no-img-element -- user content served by the backend
      <img className={styles.media} src={target.inlineUrl} alt={target.name} onError={onError} />
    );
  }
  if (kind === "video") {
    return (
      <video className={styles.media} src={target.inlineUrl} controls preload="metadata" onError={onError}>
        Your browser cannot play this video. Download it instead.
      </video>
    );
  }
  return (
    <audio className={styles.audio} src={target.inlineUrl} controls preload="metadata" onError={onError}>
      Your browser cannot play this audio file. Download it instead.
    </audio>
  );
}

/**
 * PDF preview. The backend serves user content with `Content-Security-Policy: sandbox`,
 * which makes some built-in PDF viewers refuse to render inside a frame, so a
 * prominent "open in new tab / download" fallback is always shown.
 */
function PdfPreview({ target }: { target: PreviewTarget }) {
  const [state, setState] = useState<LoadState>({ status: "checking" });
  useEffect(() => {
    const ctrl = new AbortController();
    probe(target.inlineUrl, ctrl.signal)
      .then((reason) => setState(reason ? { status: "error", message: reason } : { status: "ok" }))
      .catch(() => {});
    return () => ctrl.abort();
  }, [target.inlineUrl]);

  if (state.status === "checking") {
    return (
      <div className="state" role="status">
        <div className="spinner" aria-hidden="true" />
        Loading…
      </div>
    );
  }
  if (state.status === "error") return <PreviewFailed message={state.message} downloadUrl={target.downloadUrl} />;
  return (
    <div className={styles.pdf}>
      <div className={`alert alert-info ${styles.pdfBar}`}>
        <span>PDF not showing? Your browser may block embedded PDFs here.</span>
        <span className={styles.pdfLinks}>
          <a className="btn btn-sm" href={target.inlineUrl} target="_blank" rel="noopener noreferrer">
            Open in new tab
          </a>
          <a className="btn btn-sm" href={target.downloadUrl} download>
            <IconDownload /> Download
          </a>
        </span>
      </div>
      <iframe className={styles.frame} src={target.inlineUrl} title={`Preview of ${target.name}`} />
    </div>
  );
}

function TextPreview({ url }: { url: string }) {
  const [state, setState] = useState<TextState>({ status: "loading" });
  useEffect(() => {
    const ctrl = new AbortController();
    fetchText(url, ctrl.signal)
      .then((r) => setState({ status: "ok", ...r }))
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setState({ status: "error", message: e instanceof Error ? e.message : "Could not load file." });
      });
    return () => ctrl.abort();
  }, [url]);

  if (state.status === "loading") {
    return (
      <div className="state" role="status">
        <div className="spinner" aria-hidden="true" />
        Loading…
      </div>
    );
  }
  if (state.status === "error") {
    return (
      <div className="alert alert-error" role="alert">
        {state.message}
      </div>
    );
  }
  return (
    <>
      {state.truncated && (
        <div className="alert alert-info">Showing the first {formatBytes(TEXT_PREVIEW_LIMIT)}. Download the file to see all of it.</div>
      )}
      <pre className={styles.text}>{state.text}</pre>
    </>
  );
}

export function PreviewDialog({ target, onClose }: { target: PreviewTarget | null; onClose: () => void }) {
  const kind = target ? previewKind(target.name, target.mime) : null;
  const tooBigForText = kind === "text" && target?.size != null && target.size > TEXT_PREVIEW_LIMIT * 20;

  let body: React.ReactNode = null;
  if (target) {
    switch (kind) {
      case "image":
      case "video":
      case "audio":
        body = <MediaPreview key={target.inlineUrl} kind={kind} target={target} />;
        break;
      case "pdf":
        body = <PdfPreview key={target.inlineUrl} target={target} />;
        break;
      case "text":
        body = tooBigForText ? (
          <div className="alert alert-info">This file is too large to preview. Download it instead.</div>
        ) : (
          <TextPreview key={target.inlineUrl} url={target.inlineUrl} />
        );
        break;
      default:
        body = (
          <div className="state">
            <p>No preview is available for this file type.</p>
          </div>
        );
    }
  }

  return (
    <Dialog
      open={target !== null}
      title={target?.name ?? ""}
      onClose={onClose}
      wide
      footer={
        target && (
          <>
            {target.size != null && <span className="muted small" style={{ marginRight: "auto" }}>{formatBytes(target.size)}</span>}
            <a className="btn" href={target.downloadUrl} download>
              <IconDownload /> Download
            </a>
            <button type="button" className="btn btn-primary" onClick={onClose}>
              Close
            </button>
          </>
        )
      }
    >
      <div className={styles.body}>{body}</div>
    </Dialog>
  );
}
