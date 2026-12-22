// Pure helpers for post-login redirects (kept free of React/Next imports so
// they can be unit tested in isolation).

/** Control characters (C0, DEL, C1) and backslashes are never valid in a `next` target. */
const UNSAFE_CHARS = /[\u0000-\u001f\u007f-\u009f\\]/;

/**
 * Turn an untrusted `?next=` value into a same-origin path (`pathname + search + hash`).
 * Anything that is not clearly a path on `origin` — absolute URLs, protocol-relative
 * URLs, values with control characters or backslashes (which browsers strip or
 * rewrite to `/`), or the login page itself — falls back to `"/"`.
 */
export function safeNextPath(next: string | null | undefined, origin: string): string {
  if (!next || next.length > 2048) return "/";
  if (UNSAFE_CHARS.test(next)) return "/";
  if (!next.startsWith("/") || next.startsWith("//")) return "/";
  let url: URL;
  let base: URL;
  try {
    base = new URL(origin);
    url = new URL(next, base);
  } catch {
    return "/";
  }
  if (url.origin !== base.origin) return "/";
  const path = url.pathname;
  // Dot segments can normalise to "//host" (e.g. "/.//evil.example").
  if (!path.startsWith("/") || path.startsWith("//")) return "/";
  if (path === "/login" || path.startsWith("/login/")) return "/";
  return path + url.search + url.hash;
}
