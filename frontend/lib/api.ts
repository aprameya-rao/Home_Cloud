// Typed client for the HomeCloud backend API (docs/architecture/02-api-contracts.md §1).
// The browser always talks to the backend on the same origin under /api.

export type ReplicaStatus = "pending" | "stored" | "failed" | "missing";

export interface ReplicaOut {
  node_id: string;
  node_name: string;
  status: ReplicaStatus;
  updated_at: string;
}

export interface FileOut {
  id: string;
  name: string;
  folder: string;
  size: number;
  mime: string;
  sha256: string;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
  copies: number;
  replicas: ReplicaOut[];
}

export interface FolderListing {
  folder: string;
  parent: string | null;
  folders: string[];
  files: FileOut[];
}

export interface FileList {
  files: FileOut[];
}

export interface UserOut {
  id: string;
  username: string;
  is_admin: boolean;
}

export type HddState = "ok" | "unavailable" | "disabled";

export interface Overview {
  files: { count: number; bytes: number; trashed: number };
  replication: { target: number; fully_replicated: number; pending: number };
  nodes: {
    total: number;
    online: number;
    capacity_bytes: number;
    used_bytes: number;
    free_bytes: number;
  };
  primary: { blobstore: "ok" | "error" | string; hdd: HddState | string };
  recent_files: FileOut[];
}

export interface NodeOut {
  id: string;
  name: string;
  base_url: string;
  status: "online" | "offline";
  capacity_bytes: number;
  used_bytes: number;
  free_bytes: number;
  quota_bytes: number | null;
  blob_count: number;
  agent_version: string;
  last_seen_at: string | null;
  registered_at: string;
  replica_count: number;
  /** Set when an admin revoked the node (API v1.1); absent on older backends. */
  revoked_at?: string | null;
  /** Approved after a revoke but not yet re-registered (API v1.2); absent on older backends. */
  awaiting_registration?: boolean;
}

export interface NodeList {
  nodes: NodeOut[];
}

export interface HddEntry {
  name: string;
  type: "dir" | "file";
  size: number;
  modified: string;
}

export interface HddListing {
  path: string;
  parent: string | null;
  entries: HddEntry[];
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail || `Request failed (${status})`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** Send the browser to the login page, remembering where the user was. */
export function redirectToLogin(): void {
  if (typeof window === "undefined") return;
  if (window.location.pathname.startsWith("/login")) return;
  const next = window.location.pathname + window.location.search;
  // Full navigation on purpose: drops all client state of the expired session.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/login?next=${encodeURIComponent(next)}`);
}

async function readDetail(res: Response): Promise<string> {
  try {
    const text = await res.text();
    if (!text) return res.statusText;
    try {
      const body = JSON.parse(text) as { detail?: unknown };
      if (typeof body.detail === "string") return body.detail;
      if (Array.isArray(body.detail)) {
        // FastAPI validation errors: [{msg: "..."}]
        return body.detail
          .map((d: { msg?: string }) => (typeof d?.msg === "string" ? d.msg : ""))
          .filter(Boolean)
          .join("; ");
      }
    } catch {
      /* not JSON */
    }
    return text.length > 300 ? res.statusText : text;
  } catch {
    return res.statusText;
  }
}

interface RequestOptions {
  body?: unknown;
  /** Do not redirect to /login on 401 (used by the login form itself). */
  noAuthRedirect?: boolean;
  signal?: AbortSignal;
}

export async function request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const mutating = !["GET", "HEAD"].includes(method.toUpperCase());
  if (mutating) headers["X-HomeCloud"] = "1";
  let body: BodyInit | undefined;
  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body,
      credentials: "same-origin",
      cache: "no-store",
      signal: opts.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError(0, "Cannot reach the HomeCloud server. Check your network connection.");
  }

  if (res.status === 401 && !opts.noAuthRedirect) {
    redirectToLogin();
    throw new ApiError(401, "Your session has expired. Please sign in again.");
  }
  if (!res.ok) {
    throw new ApiError(res.status, await readDetail(res));
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

const q = encodeURIComponent;

export const api = {
  // System
  overview: (signal?: AbortSignal) => request<Overview>("GET", "/api/overview", { signal }),

  // Auth
  login: (username: string, password: string) =>
    request<UserOut>("POST", "/api/auth/login", { body: { username, password }, noAuthRedirect: true }),
  logout: () => request<void>("POST", "/api/auth/logout", { noAuthRedirect: true }),
  me: () => request<UserOut>("GET", "/api/auth/me"),

  // Files
  listFolder: (folder: string, signal?: AbortSignal) =>
    request<FolderListing>("GET", `/api/files?folder=${q(folder)}`, { signal }),
  getFile: (id: string) => request<FileOut>("GET", `/api/files/${q(id)}`),
  updateFile: (id: string, patch: { name?: string; folder?: string }) =>
    request<FileOut>("PATCH", `/api/files/${q(id)}`, { body: patch }),
  deleteFile: (id: string) => request<void>("DELETE", `/api/files/${q(id)}`),
  search: (text: string, signal?: AbortSignal) =>
    request<FileList>("GET", `/api/search?q=${q(text)}`, { signal }),
  /** Admin: re-queue the file's failed/missing replicas (API v1.1 §5.4). 204 or FileOut. */
  replicateFile: (id: string) => request<FileOut | undefined>("POST", `/api/files/${q(id)}/replicate`),
  fileContentUrl: (id: string, inline = false) =>
    `/api/files/${q(id)}/content${inline ? "?inline=1" : ""}`,

  // Trash
  trash: () => request<FileList>("GET", "/api/trash"),
  restore: (id: string) => request<FileOut>("POST", `/api/trash/${q(id)}/restore`),
  purge: (id: string) => request<void>("DELETE", `/api/trash/${q(id)}`),

  // HDD
  hdd: (path: string, signal?: AbortSignal) =>
    request<HddListing>("GET", `/api/hdd?path=${q(path)}`, { signal }),
  hddContentUrl: (path: string, inline = false) =>
    `/api/hdd/content?path=${q(path)}${inline ? "&inline=1" : ""}`,

  // Nodes
  nodes: (signal?: AbortSignal) => request<NodeList>("GET", "/api/nodes", { signal }),
  /** Admin: revoke a node (API v1.1 §5.2). It cannot re-enrol until approved. */
  revokeNode: (id: string) => request<void>("DELETE", `/api/nodes/${q(id)}`),
  /** Admin: re-approve a revoked node. */
  approveNode: (id: string) => request<NodeOut>("POST", `/api/nodes/${q(id)}/approve`),
};

export interface UploadHandle {
  promise: Promise<FileOut>;
  /** Abort the upload. Does nothing once the body has been fully sent (the server is committing it). */
  abort: () => void;
}

/** Files at least this large get a hint about the server's upload limit when the connection drops. */
const LARGE_UPLOAD_HINT_BYTES = 512 * 1024 * 1024;

/**
 * Upload one file with progress reporting. Uses XMLHttpRequest because fetch()
 * has no upload progress events.
 */
export function uploadFile(
  file: File,
  folder: string,
  onProgress: (loaded: number, total: number) => void,
  /** Called once the whole request body has been sent; the server is now storing the file. */
  onSent?: () => void,
): UploadHandle {
  const xhr = new XMLHttpRequest();
  let sent = false;
  const markSent = () => {
    if (sent) return;
    sent = true;
    onSent?.();
  };
  const promise = new Promise<FileOut>((resolve, reject) => {
    xhr.open("POST", "/api/files");
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-HomeCloud", "1");
    xhr.setRequestHeader("Accept", "application/json");
    xhr.responseType = "text";
    // Use the event's total (the multipart body), not file.size, so progress never exceeds 100%.
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) {
        onProgress(e.loaded, e.total);
        if (e.loaded >= e.total) markSent();
      }
    };
    xhr.upload.onload = () => markSent();
    xhr.onload = () => {
      const status = xhr.status;
      let detail = "";
      let parsed: unknown;
      try {
        parsed = xhr.responseText ? JSON.parse(xhr.responseText) : undefined;
        const d = (parsed as { detail?: unknown } | undefined)?.detail;
        if (typeof d === "string") detail = d;
      } catch {
        /* not JSON */
      }
      if (status >= 200 && status < 300) {
        resolve(parsed as FileOut);
        return;
      }
      if (status === 401) {
        redirectToLogin();
        reject(new ApiError(401, "Your session has expired. Please sign in again."));
        return;
      }
      if (status === 409) {
        reject(new ApiError(409, `A file named "${file.name}" already exists in this folder.`));
        return;
      }
      if (status === 413) {
        reject(new ApiError(413, detail || "This file is larger than the server's upload limit."));
        return;
      }
      reject(new ApiError(status, detail || `Upload failed (${status || "network error"})`));
    };
    xhr.onerror = () => {
      // The server refuses oversized bodies early (413) and closes the connection,
      // which the browser usually reports as a plain network error.
      const hint =
        !sent || file.size >= LARGE_UPLOAD_HINT_BYTES
          ? " The file may exceed the server's upload limit, or the connection was interrupted."
          : "";
      reject(new ApiError(0, `Network error during upload.${hint}`));
    };
    xhr.onabort = () => reject(new ApiError(0, "Upload cancelled."));

    const form = new FormData();
    form.append("folder", folder);
    form.append("file", file, file.name);
    xhr.send(form);
  });
  return {
    promise,
    abort: () => {
      if (!sent) xhr.abort();
    },
  };
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Something went wrong.";
}
