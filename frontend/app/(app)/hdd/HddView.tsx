"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type HddEntry } from "@/lib/api";
import { formatBytes, formatDate, plural } from "@/lib/format";
import { useAsync } from "@/lib/hooks";
import { cleanHddPath, joinPath } from "@/lib/paths";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { IconDisk, IconDownload, IconFile, IconFolder, IconLock } from "@/components/Icons";
import { PreviewDialog, type PreviewTarget } from "@/components/PreviewDialog";
import { Empty, ErrorState, Loading } from "@/components/States";
import styles from "../files/files.module.css";

function hddHref(path: string) {
  return path === "/" ? "/hdd" : `/hdd?path=${encodeURIComponent(path)}`;
}

function HddError({ error, path, onRetry }: { error: unknown; path: string; onRetry: () => void }) {
  if (error instanceof ApiError) {
    if (error.status === 503) {
      return (
        <div className="card">
          <Empty title="HDD not connected" icon={<IconDisk width={32} height={32} />}>
            <p>
              The existing hard disk is not mounted or not readable on the Dell right now. Check that the drive is plugged in
              and mounted, then try again.
            </p>
            <button type="button" className="btn" onClick={onRetry}>
              Try again
            </button>
          </Empty>
        </div>
      );
    }
    if (error.status === 404 && path === "/") {
      return (
        <div className="card">
          <Empty title="HDD source disabled" icon={<IconDisk width={32} height={32} />}>
            <p>
              Browsing the existing hard disk is turned off on this server. An administrator can enable it by setting{" "}
              <code>HC_HDD_PATH</code> on the backend.
            </p>
          </Empty>
        </div>
      );
    }
    if (error.status === 404) {
      return (
        <div className="card">
          <Empty title="Folder not found">
            <p>This folder does not exist on the hard disk (or the HDD source is disabled).</p>
            <Link className="btn" href="/hdd">
              Go to HDD root
            </Link>
          </Empty>
        </div>
      );
    }
    if (error.status === 403) {
      const detail = (error.detail || "").toLowerCase();
      const outside = /leaves|outside|root/.test(detail);
      const permission = detail.includes("permission");
      return (
        <div className="card">
          <Empty title={permission ? "Permission denied" : "Not allowed"}>
            <p>
              {outside
                ? "This path points outside the hard disk and cannot be opened."
                : permission
                  ? "HomeCloud is not allowed to read this folder on the hard disk. Check the folder's permissions on the Dell."
                  : `The server refused to open this folder${error.detail ? `: ${error.detail}` : "."}`}
            </p>
            <Link className="btn" href="/hdd">
              Go to HDD root
            </Link>
          </Empty>
        </div>
      );
    }
  }
  return <ErrorState error={error} title="Could not read the hard disk" onRetry={onRetry} />;
}

export function HddView() {
  const params = useSearchParams();
  const path = cleanHddPath(params.get("path"));
  const { data, error, loading, reload } = useAsync((signal) => api.hdd(path, signal), [path]);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);

  const openPreview = (e: HddEntry) => {
    const p = joinPath(path, e.name);
    setPreview({
      name: e.name,
      size: e.size,
      inlineUrl: api.hddContentUrl(p, true),
      downloadUrl: api.hddContentUrl(p),
    });
  };

  const dirs = data?.entries.filter((e) => e.type === "dir") ?? [];
  const files = data?.entries.filter((e) => e.type === "file") ?? [];

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Hard disk</h1>
          <p className="muted small">Your existing data on the Dell&apos;s hard disk.</p>
        </div>
        <span className="badge badge-warn badge-plain" title="Files here cannot be changed from HomeCloud">
          <IconLock width={14} height={14} /> Read-only
        </span>
      </div>

      <div className="alert alert-info" style={{ marginBottom: "1rem" }}>
        This is a read-only view. You can browse, preview and download, but nothing here can be uploaded, renamed or deleted
        — and these files are not replicated to storage nodes.
      </div>

      <div className={styles.subHeader}>
        <Breadcrumbs path={path} rootLabel="HDD" hrefFor={hddHref} />
        {data && data.entries.length > 0 && (
          <span className="muted small">
            {[dirs.length ? plural(dirs.length, "folder") : "", files.length ? plural(files.length, "file") : ""]
              .filter(Boolean)
              .join(", ")}
          </span>
        )}
      </div>

      {loading && !data && <Loading />}
      {error != null && <HddError error={error} path={path} onRetry={reload} />}
      {data && data.entries.length === 0 && (
        <div className="card">
          <Empty title="This folder is empty" />
        </div>
      )}
      {data && data.entries.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col" className="num hide-sm">
                  Size
                </th>
                <th scope="col" className="hide-sm">
                  Modified
                </th>
                <th scope="col" className="actions">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {dirs.map((e) => (
                <tr key={`d:${e.name}`}>
                  <td className={styles.name} colSpan={4}>
                    <Link href={hddHref(joinPath(path, e.name))} className={styles.nameLink}>
                      <IconFolder className={styles.folderIcon} />
                      <span className="truncate" title={e.name}>
                        {e.name}
                      </span>
                    </Link>
                  </td>
                </tr>
              ))}
              {files.map((e) => (
                <tr key={`f:${e.name}`}>
                  <td className={styles.name}>
                    <button type="button" className={styles.nameButton} onClick={() => openPreview(e)} title={`Preview ${e.name}`}>
                      <IconFile className={styles.fileIcon} />
                      <span className="truncate" title={e.name}>
                        {e.name}
                      </span>
                    </button>
                    <div className={`${styles.mobileMeta} muted small`}>
                      {formatBytes(e.size)} · {formatDate(e.modified)}
                    </div>
                  </td>
                  <td className="num nowrap hide-sm">{formatBytes(e.size)}</td>
                  <td className="nowrap muted hide-sm">{formatDate(e.modified)}</td>
                  <td className="actions">
                    <a
                      className="btn btn-ghost btn-sm"
                      href={api.hddContentUrl(joinPath(path, e.name))}
                      download
                      aria-label={`Download ${e.name}`}
                      title="Download"
                    >
                      <IconDownload />
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <PreviewDialog target={preview} onClose={() => setPreview(null)} />
    </>
  );
}
