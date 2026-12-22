"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { errorMessage, uploadFile, type FileOut } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import { IconUpload, IconX } from "./Icons";
import styles from "./Uploads.module.css";

export interface UploadItem {
  id: number;
  name: string;
  folder: string;
  size: number;
  /** Request bytes sent so far and the request total (multipart body, slightly larger than `size`). */
  loaded: number;
  total: number;
  /**
   * `processing`: every byte has been sent and the server is hashing/storing the
   * file. It can no longer be cancelled: the server will commit it.
   */
  status: "queued" | "uploading" | "processing" | "done" | "error" | "cancelled";
  error?: string;
}

type Listener = (file: FileOut) => void;

interface UploadsApi {
  items: UploadItem[];
  /** Number of uploads not yet finished (queued, uploading or processing). */
  active: number;
  add: (list: FileList | File[], folder: string) => void;
  cancel: (id: number) => void;
  clearFinished: () => void;
  /** Be told whenever an upload is stored. Returns an unsubscribe function. */
  subscribe: (listener: Listener) => () => void;
}

const UploadsContext = createContext<UploadsApi | null>(null);

const CONCURRENCY = 2;

export function isUploadActive(it: UploadItem): boolean {
  return it.status === "queued" || it.status === "uploading" || it.status === "processing";
}

export function useUploads(): UploadsApi {
  const ctx = useContext(UploadsContext);
  if (!ctx) throw new Error("useUploads() used outside <UploadsProvider>");
  return ctx;
}

/**
 * App-level upload queue. Lives in the authenticated shell so uploads keep
 * running (and stay visible) while the user moves between pages. Runs at most
 * CONCURRENCY uploads at a time.
 */
export function UploadsProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<UploadItem[]>([]);
  const files = useRef(new Map<number, { file: File; folder: string }>());
  const aborts = useRef(new Map<number, () => void>());
  const processing = useRef(new Set<number>());
  const listeners = useRef(new Set<Listener>());
  const nextId = useRef(1);
  const running = useRef(0);
  const queue = useRef<number[]>([]);

  const update = useCallback((id: number, patch: Partial<UploadItem>) => {
    setItems((list) => list.map((it) => (it.id === id ? { ...it, ...patch } : it)));
  }, []);

  // Indirection so a finished upload can start the next one without the
  // callback referencing itself.
  const pumpRef = useRef<() => void>(() => {});

  const pump = useCallback(() => {
    while (running.current < CONCURRENCY && queue.current.length > 0) {
      const id = queue.current.shift()!;
      const entry = files.current.get(id);
      if (!entry) continue;
      const { file, folder } = entry;
      running.current++;
      update(id, { status: "uploading" });
      let lastPaint = 0;
      const handle = uploadFile(
        file,
        folder,
        (loaded, total) => {
          const t = performance.now();
          if (t - lastPaint > 100 || loaded >= total) {
            lastPaint = t;
            if (!processing.current.has(id)) update(id, { loaded, total });
          }
        },
        () => {
          processing.current.add(id);
          update(id, { status: "processing" });
        },
      );
      aborts.current.set(id, handle.abort);
      handle.promise
        .then((out) => {
          update(id, { status: "done" });
          for (const l of listeners.current) {
            try {
              l(out);
            } catch {
              /* a listener's failure must not break the queue */
            }
          }
        })
        .catch((e: unknown) => {
          const msg = errorMessage(e);
          update(id, msg === "Upload cancelled." ? { status: "cancelled" } : { status: "error", error: msg });
        })
        .finally(() => {
          files.current.delete(id);
          aborts.current.delete(id);
          processing.current.delete(id);
          running.current--;
          pumpRef.current();
        });
    }
  }, [update]);

  useEffect(() => {
    pumpRef.current = pump;
  }, [pump]);

  const add = useCallback(
    (list: FileList | File[], folder: string) => {
      const arr = Array.from(list);
      if (arr.length === 0) return;
      const newItems: UploadItem[] = arr.map((f) => {
        const id = nextId.current++;
        files.current.set(id, { file: f, folder });
        queue.current.push(id);
        return { id, name: f.name, folder, size: f.size, loaded: 0, total: 0, status: "queued" };
      });
      setItems((cur) => [...cur, ...newItems]);
      pump();
    },
    [pump],
  );

  const cancel = useCallback(
    (id: number) => {
      if (processing.current.has(id)) return; // the server is already committing it
      const abort = aborts.current.get(id);
      if (abort) {
        abort();
        return;
      }
      if (queue.current.includes(id)) {
        queue.current = queue.current.filter((q) => q !== id);
        files.current.delete(id);
        update(id, { status: "cancelled" });
      }
    },
    [update],
  );

  const clearFinished = useCallback(() => {
    setItems((list) => list.filter(isUploadActive));
  }, []);

  const subscribe = useCallback((listener: Listener) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  }, []);

  const active = items.filter(isUploadActive).length;

  // Warn before closing or reloading the tab while uploads are unfinished.
  useEffect(() => {
    if (active === 0) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = ""; // older browsers need this to show the prompt
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [active]);

  const value = useMemo<UploadsApi>(
    () => ({ items, active, add, cancel, clearFinished, subscribe }),
    [items, active, add, cancel, clearFinished, subscribe],
  );

  return (
    <UploadsContext.Provider value={value}>
      {children}
      <UploadPanel />
    </UploadsContext.Provider>
  );
}

function uploadPercent(it: UploadItem): number {
  if (it.status === "done" || it.status === "processing") return 100;
  if (it.total <= 0) return 0;
  return Math.min(100, Math.round((it.loaded / it.total) * 100));
}

/** Floating upload panel shown on every app page while there are uploads. */
function UploadPanel() {
  const { items, active, cancel, clearFinished } = useUploads();
  const [collapsed, setCollapsed] = useState(false);
  if (items.length === 0) return null;
  const finished = items.length - active;
  const failed = items.filter((i) => i.status === "error").length;

  return (
    <section className={`card ${styles.panel}`} aria-labelledby="uploads-title">
      <div className={styles.header}>
        <h2 id="uploads-title" className={styles.title}>
          <IconUpload width={16} height={16} aria-hidden="true" />
          <span>Uploads</span>
          <span className="muted small" aria-live="polite">
            {active > 0 ? `${active} in progress` : failed > 0 ? `${failed} failed` : "all finished"}
          </span>
        </h2>
        <div className={styles.headerActions}>
          {finished > 0 && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={clearFinished}>
              Clear finished
            </button>
          )}
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-expanded={!collapsed}
            aria-controls="uploads-list"
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? "Show" : "Hide"}
          </button>
        </div>
      </div>
      {!collapsed && (
        <ul id="uploads-list" className={styles.list}>
          {items.map((it) => {
            const pct = uploadPercent(it);
            const where = it.folder === "/" ? "Home" : it.folder;
            return (
              <li key={it.id}>
                <div className={styles.row}>
                  <span className="truncate" title={`${it.folder === "/" ? "" : it.folder}/${it.name}`}>
                    {it.name}
                    <span className="visually-hidden"> to {where}</span>
                  </span>
                  <span className={styles.status}>
                    {it.status === "queued" && <span className="muted small">Waiting</span>}
                    {it.status === "uploading" && (
                      <span className="muted small">
                        {pct}% of {formatBytes(it.size)}
                      </span>
                    )}
                    {it.status === "processing" && (
                      <span className="muted small" title="All data sent; the server is storing the file">
                        Processing…
                      </span>
                    )}
                    {it.status === "done" && <span className="badge badge-ok">Uploaded</span>}
                    {it.status === "cancelled" && <span className="badge">Cancelled</span>}
                    {it.status === "error" && <span className="badge badge-danger">Failed</span>}
                    {(it.status === "uploading" || it.status === "queued" || it.status === "processing") && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => cancel(it.id)}
                        disabled={it.status === "processing"}
                        aria-label={`Cancel upload of ${it.name}`}
                        title={it.status === "processing" ? "Too late to cancel: the server is storing the file" : "Cancel"}
                      >
                        <IconX />
                      </button>
                    )}
                  </span>
                </div>
                {(it.status === "uploading" || it.status === "queued" || it.status === "processing") && (
                  <div
                    className={`bar${it.status === "processing" ? ` ${styles.processing}` : ""}`}
                    role="progressbar"
                    aria-label={`Uploading ${it.name}`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={pct}
                    aria-valuetext={it.status === "processing" ? "Processing" : `${pct}%`}
                  >
                    <span style={{ width: `${pct}%` }} />
                  </div>
                )}
                {it.status === "error" && (
                  <div className={`small ${styles.error}`} role="alert">
                    {it.error}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
