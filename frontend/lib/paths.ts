// Folder path helpers mirroring the backend normalisation rules:
// paths start with "/", have no trailing slash (except root), and contain no
// empty, "." or ".." segments. Segments are <= 255 chars without "/", "\" or NUL.

export function validateSegment(name: string): string | null {
  if (!name) return "Name cannot be empty.";
  if (name === "." || name === "..") return 'Name cannot be "." or "..".';
  if (name.length > 255) return "Name must be 255 characters or fewer.";
  if (/[/\\\0]/.test(name)) return 'Name cannot contain "/", "\\" or NUL characters.';
  return null;
}

/** Normalise user-entered folder text into a canonical path, or return an error. */
export function normalizeFolder(input: string): { path: string } | { error: string } {
  const trimmed = input.trim();
  if (trimmed === "" || trimmed === "/") return { path: "/" };
  const parts = trimmed.split("/").filter((p) => p !== "");
  for (const p of parts) {
    const err = validateSegment(p);
    if (err) return { error: `Invalid folder segment "${p}": ${err}` };
  }
  return { path: "/" + parts.join("/") };
}

/** Safe normalisation for paths coming from the URL (falls back to root). */
export function cleanPath(input: string | null | undefined): string {
  if (!input) return "/";
  const r = normalizeFolder(input);
  return "path" in r ? r.path : "/";
}

export function joinPath(folder: string, name: string): string {
  return folder === "/" ? `/${name}` : `${folder}/${name}`;
}

export function parentOf(path: string): string | null {
  if (path === "/") return null;
  const i = path.lastIndexOf("/");
  return i <= 0 ? "/" : path.slice(0, i);
}

export interface Crumb {
  name: string;
  path: string;
}

export function breadcrumbs(path: string, rootLabel: string): Crumb[] {
  const crumbs: Crumb[] = [{ name: rootLabel, path: "/" }];
  const parts = path.split("/").filter(Boolean);
  let acc = "";
  for (const p of parts) {
    acc += `/${p}`;
    crumbs.push({ name: p, path: acc });
  }
  return crumbs;
}

export function extensionOf(name: string): string {
  const i = name.lastIndexOf(".");
  return i > 0 ? name.slice(i + 1).toLowerCase() : "";
}

/**
 * Lenient normalisation for HDD paths taken from the URL: existing disks can
 * hold names our managed-file rules reject, so only collapse slashes and drop
 * "." / ".." segments (the backend enforces the real rules).
 */
export function cleanHddPath(input: string | null | undefined): string {
  if (!input) return "/";
  const parts = input.split("/").filter((p) => p !== "" && p !== "." && p !== "..");
  return parts.length ? "/" + parts.join("/") : "/";
}
