"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { api, ApiError, errorMessage, type FileOut, type FolderListing } from "@/lib/api";
import { formatBytes, formatDate, plural } from "@/lib/format";
import { useAsync } from "@/lib/hooks";
import { cleanPath, joinPath, normalizeFolder, validateSegment } from "@/lib/paths";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { CopiesBadge } from "@/components/CopiesBadge";
import { ConfirmDialog, PromptDialog } from "@/components/Dialog";
import { IconDownload, IconFile, IconFolder, IconPlus, IconSearch, IconUpload, IconX } from "@/components/Icons";
import { PreviewDialog, type PreviewTarget } from "@/components/PreviewDialog";
import { useUploads } from "@/components/Uploads";
import { useUser } from "@/components/UserContext";
import { Empty, ErrorState, Loading } from "@/components/States";
import styles from "./files.module.css";

function filesHref(folder: string) {
  return folder === "/" ? "/files" : `/files?folder=${encodeURIComponent(folder)}`;
}

function conflictMessage(e: unknown, fallback: string): Error {
  if (e instanceof ApiError && e.status === 409) return new Error(fallback);
  return e instanceof Error ? e : new Error("Action failed.");
}

type Action =
  | { kind: "rename"; file: FileOut }
  | { kind: "move"; file: FileOut }
  | { kind: "delete"; file: FileOut }
  | { kind: "replicate"; file: FileOut }
  | { kind: "newFolder" }
  | null;

type MenuAction = Extract<Action, { file: FileOut }>["kind"];

/** A replica on some node failed or went missing (admins can retry). */
function hasReplicaProblem(f: FileOut): boolean {
  return (f.replicas ?? []).some((r) => r.status === "failed" || r.status === "missing");
}

export function FilesView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const folder = cleanPath(params.get("folder"));
  const query = (params.get("q") ?? "").trim();

  const listing = useAsync<FolderListing>(
    async (signal) => {
      try {
        return await api.listFolder(folder, signal);
      } catch (e) {
        // A folder with no files does not exist on the server yet (folders are implicit).
        if (e instanceof ApiError && e.status === 404) {
          return { folder, parent: null, folders: [], files: [] };
        }
        throw e;
      }
    },
    [folder],
  );
  const search = useAsync<FileOut[] | null>(
    async (signal) => (query ? (await api.search(query, signal)).files : null),
    [query],
  );

  const reloadAll = () => {
    listing.reload();
    if (query) search.reload();
  };

  // Uploads run in the app-level queue (they survive navigation); refresh what
  // this page shows whenever one of them is stored.
  const uploads = useUploads();
  const { subscribe } = uploads;
  const reloadListing = listing.reload;
  const reloadSearch = search.reload;
  useEffect(
    () =>
      subscribe(() => {
        reloadListing();
        if (query) reloadSearch();
      }),
    [subscribe, reloadListing, reloadSearch, query],
  );

  const [action, setAction] = useState<Action>(null);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [notice, setNoticeState] = useState<{ text: string; tone: "info" | "error" } | null>(null);
  const setNotice = (text: string | null, tone: "info" | "error" = "info") =>
    setNoticeState(text === null ? null : { text, tone });
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const [searchText, setSearchText] = useState(query);
  const [prevQuery, setPrevQuery] = useState(query);
  if (prevQuery !== query) {
    setPrevQuery(query);
    setSearchText(query);
  }

  const openPreview = useCallback((f: FileOut) => {
    setPreview({
      name: f.name,
      mime: f.mime,
      size: f.size,
      inlineUrl: api.fileContentUrl(f.id, true),
      downloadUrl: api.fileContentUrl(f.id),
    });
  }, []);

  const startUpload = (list: FileList | null) => {
    if (!list || list.length === 0) return;
    uploads.add(list, folder);
  };

  const onDragEnter = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepth.current++;
    setDragging(true);
  };
  const onDragOver = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  };
  const onDragLeave = () => {
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragging(false);
  };
  const onDrop = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    startUpload(e.dataTransfer.files);
  };

  const submitSearch = (e: FormEvent) => {
    e.preventDefault();
    const sp = new URLSearchParams();
    if (folder !== "/") sp.set("folder", folder);
    const t = searchText.trim();
    if (t) sp.set("q", t);
    const qs = sp.toString();
    router.push(qs ? `${pathname}?${qs}` : pathname);
  };
  const clearSearch = () => {
    setSearchText("");
    router.push(filesHref(folder));
  };

  const retryReplication = async (f: FileOut) => {
    try {
      await api.replicateFile(f.id);
      setNotice(`Replication of "${f.name}" was queued again. Its copies will update shortly.`);
    } catch (e) {
      setNotice(`Could not retry replication of "${f.name}": ${errorMessage(e)}`, "error");
    }
    reloadAll();
  };

  const handleAction = (a: Action) => {
    if (a?.kind === "replicate") {
      void retryReplication(a.file);
      return;
    }
    setAction(a);
  };

  const data = listing.data;
  const isEmptyFolder = data && data.folders.length === 0 && data.files.length === 0;

  return (
    <div
      className={styles.dropArea}
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      {dragging && (
        <div className={styles.dropOverlay} aria-hidden="true">
          <IconUpload width={36} height={36} />
          <span>Drop files to upload to {folder === "/" ? "Home" : folder}</span>
        </div>
      )}

      <div className="page-header">
        <h1>Files</h1>
        <div className="toolbar">
          <form className={styles.search} role="search" onSubmit={submitSearch}>
            <label htmlFor="file-search" className="visually-hidden">
              Search all files by name
            </label>
            <IconSearch className={styles.searchIcon} />
            <input
              id="file-search"
              className="input"
              type="search"
              placeholder="Search all files"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
            />
          </form>
          <button type="button" className="btn" onClick={() => setAction({ kind: "newFolder" })}>
            <IconPlus /> New folder
          </button>
          <button type="button" className="btn btn-primary" onClick={() => fileInput.current?.click()}>
            <IconUpload /> Upload
          </button>
          <input
            ref={fileInput}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              startUpload(e.target.files);
              e.target.value = "";
            }}
          />
        </div>
      </div>

      {notice && (
        <div
          className={`alert ${notice.tone === "error" ? "alert-error" : "alert-info"}`}
          role={notice.tone === "error" ? "alert" : "status"}
          style={{ marginBottom: "1rem", display: "flex", gap: "0.5rem" }}
        >
          <span style={{ flex: 1, minWidth: 0 }}>{notice.text}</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setNotice(null)} aria-label="Dismiss">
            <IconX />
          </button>
        </div>
      )}

      {query ? (
        <section aria-labelledby="search-title">
          <div className={styles.subHeader}>
            <h2 id="search-title">Results for “{query}”</h2>
            <button type="button" className="btn btn-sm" onClick={clearSearch}>
              <IconX /> Clear search
            </button>
          </div>
          {search.loading && !search.data && <Loading label="Searching…" />}
          {search.error != null && <ErrorState error={search.error} title="Search failed" onRetry={search.reload} />}
          {search.data && search.data.length === 0 && (
            <Empty title="No matching files">
              <p>Search matches file names in all folders (trash excluded).</p>
            </Empty>
          )}
          {search.data && search.data.length > 0 && (
            <>
              {search.data.length >= 100 && (
                <p className="muted small">Showing the first 100 matches. Refine your search to narrow it down.</p>
              )}
              <FileTable files={search.data} showFolder onPreview={openPreview} onAction={handleAction} />
            </>
          )}
        </section>
      ) : (
        <section aria-label="Folder contents">
          <div className={styles.subHeader}>
            <Breadcrumbs path={folder} rootLabel="Home" hrefFor={filesHref} />
            {data && !isEmptyFolder && (
              <span className="muted small">
                {data.folders.length > 0 && plural(data.folders.length, "folder")}
                {data.folders.length > 0 && data.files.length > 0 && ", "}
                {data.files.length > 0 && plural(data.files.length, "file")}
              </span>
            )}
          </div>

          {listing.loading && !data && <Loading />}
          {listing.error != null && <ErrorState error={listing.error} title="Could not load folder" onRetry={listing.reload} />}
          {data && isEmptyFolder && (
            <div className={`card ${styles.emptyDrop}`}>
              <Empty title={folder === "/" ? "No files yet" : "This folder is empty"} icon={<IconUpload width={32} height={32} />}>
                <p>Drag files here or use Upload.</p>
                {folder !== "/" && (
                  <p className="small">Empty folders are not saved — upload a file to keep this folder.</p>
                )}
              </Empty>
            </div>
          )}
          {data && !isEmptyFolder && (
            <FileTable
              files={data.files}
              folders={data.folders}
              folder={folder}
              onPreview={openPreview}
              onAction={handleAction}
            />
          )}
        </section>
      )}

      <PreviewDialog target={preview} onClose={() => setPreview(null)} />

      <PromptDialog
        open={action?.kind === "newFolder"}
        title="New folder"
        label="Folder name"
        initialValue=""
        submitLabel="Create"
        hint="Folders are created when you upload the first file into them."
        validate={validateSegment}
        onClose={() => setAction(null)}
        onSubmit={async (name) => {
          const target = joinPath(folder, name);
          if (data?.folders.includes(name)) {
            router.push(filesHref(target));
            return;
          }
          setNotice(`"${name}" is ready. Upload a file into it to save the folder.`);
          router.push(filesHref(target));
        }}
      />

      <PromptDialog
        open={action?.kind === "rename"}
        title="Rename file"
        label="New name"
        initialValue={action?.kind === "rename" ? action.file.name : ""}
        submitLabel="Rename"
        validate={validateSegment}
        onClose={() => setAction(null)}
        onSubmit={async (name) => {
          if (action?.kind !== "rename" || name === action.file.name) return;
          try {
            await api.updateFile(action.file.id, { name });
          } catch (e) {
            throw conflictMessage(e, `A file named "${name}" already exists in this folder.`);
          }
          reloadAll();
        }}
      />

      <PromptDialog
        open={action?.kind === "move"}
        title="Move file"
        label="Destination folder"
        initialValue={action?.kind === "move" ? action.file.folder : "/"}
        submitLabel="Move"
        hint={
          <>
            Enter a folder path such as <code>/Photos/2024</code>. Folders that don&apos;t exist yet are created.
          </>
        }
        validate={(v) => {
          const r = normalizeFolder(v);
          return "error" in r ? r.error : null;
        }}
        onClose={() => setAction(null)}
        onSubmit={async (value) => {
          if (action?.kind !== "move") return;
          const r = normalizeFolder(value);
          if ("error" in r || r.path === action.file.folder) return;
          try {
            await api.updateFile(action.file.id, { folder: r.path });
          } catch (e) {
            throw conflictMessage(e, `A file named "${action.file.name}" already exists in ${r.path}.`);
          }
          setNotice(`Moved "${action.file.name}" to ${r.path}.`);
          reloadAll();
        }}
      />

      <ConfirmDialog
        open={action?.kind === "delete"}
        title="Move to trash?"
        message={
          action?.kind === "delete" && (
            <p style={{ margin: 0 }}>
              <strong>{action.file.name}</strong> will be moved to the trash. You can restore it from the Trash page.
            </p>
          )
        }
        confirmLabel="Move to trash"
        danger
        onClose={() => setAction(null)}
        onConfirm={async () => {
          if (action?.kind !== "delete") return;
          await api.deleteFile(action.file.id);
          reloadAll();
        }}
      />
    </div>
  );
}

function FileTable({
  files,
  folders = [],
  folder = "/",
  showFolder,
  onPreview,
  onAction,
}: {
  files: FileOut[];
  folders?: string[];
  folder?: string;
  showFolder?: boolean;
  onPreview: (f: FileOut) => void;
  onAction: (a: Action) => void;
}) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Name</th>
            {showFolder && (
              <th scope="col" className="hide-sm">
                Folder
              </th>
            )}
            <th scope="col" className="num hide-sm">
              Size
            </th>
            <th scope="col" className="hide-sm">
              Modified
            </th>
            <th scope="col" className="hide-sm">
              Copies
            </th>
            <th scope="col" className="actions">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {folders.map((name) => (
            <tr key={`d:${name}`}>
              <td className={styles.name} colSpan={showFolder ? 6 : 5}>
                <Link href={filesHref(joinPath(folder, name))} className={styles.nameLink}>
                  <IconFolder className={styles.folderIcon} />
                  <span className="truncate" title={name}>
                    {name}
                  </span>
                </Link>
              </td>
            </tr>
          ))}
          {files.map((f) => (
            <tr key={f.id}>
              <td className={styles.name}>
                <button type="button" className={styles.nameButton} onClick={() => onPreview(f)} title={`Preview ${f.name}`}>
                  <IconFile className={styles.fileIcon} />
                  <span className="truncate">{f.name}</span>
                </button>
                <div className={`${styles.mobileMeta} muted small`}>
                  <span className="nowrap">{formatBytes(f.size)}</span>
                  <span className="nowrap">{formatDate(f.updated_at)}</span>
                  <CopiesBadge file={f} />
                </div>
              </td>
              {showFolder && (
                <td className="hide-sm">
                  <Link href={filesHref(f.folder)} className="truncate" title={f.folder} style={{ display: "block", maxWidth: "14rem" }}>
                    {f.folder}
                  </Link>
                </td>
              )}
              <td className="num nowrap hide-sm">{formatBytes(f.size)}</td>
              <td className="nowrap muted hide-sm">{formatDate(f.updated_at)}</td>
              <td className="hide-sm">
                <CopiesBadge file={f} />
              </td>
              <td className="actions">
                <RowActions file={f} onAction={onAction} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RowActions({ file, onAction }: { file: FileOut; onAction: (a: Action) => void }) {
  const user = useUser();
  const kinds: MenuAction[] = ["rename", "move", "delete"];
  if (user.is_admin && hasReplicaProblem(file)) kinds.unshift("replicate");
  const label = (kind: MenuAction) =>
    kind === "rename" ? "Rename" : kind === "move" ? "Move…" : kind === "replicate" ? "Retry replication" : "Move to trash";
  return (
    <div className={styles.rowActions}>
      <a className="btn btn-ghost btn-sm" href={api.fileContentUrl(file.id)} download aria-label={`Download ${file.name}`} title="Download">
        <IconDownload />
      </a>
      <details className={styles.menu}>
        <summary className="btn btn-ghost btn-sm" aria-label={`More actions for ${file.name}`} title="More actions">
          <span aria-hidden="true">⋯</span>
        </summary>
        <div className={styles.menuList} role="group" aria-label={`Actions for ${file.name}`}>
          {kinds.map((kind) => (
            <button
              key={kind}
              type="button"
              className={kind === "delete" ? styles.danger : undefined}
              title={kind === "replicate" ? "Re-queue this file's failed or missing node copies" : undefined}
              onClick={(e) => {
                (e.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open");
                onAction({ kind, file });
              }}
            >
              {label(kind)}
            </button>
          ))}
        </div>
      </details>
    </div>
  );
}
