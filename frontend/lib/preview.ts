import { extensionOf } from "./paths";

export type PreviewKind = "image" | "video" | "audio" | "pdf" | "text" | null;

/** Max size we fetch for inline text preview. */
export const TEXT_PREVIEW_LIMIT = 1024 * 1024;

const TEXT_MIMES = new Set([
  "application/json",
  "application/xml",
  "application/javascript",
  "application/x-sh",
  "application/x-yaml",
  "application/yaml",
  "application/toml",
  "application/sql",
]);

const EXT_KIND: Record<string, Exclude<PreviewKind, null>> = {
  jpg: "image", jpeg: "image", png: "image", gif: "image", webp: "image", avif: "image",
  bmp: "image", svg: "image", ico: "image",
  mp4: "video", webm: "video", mov: "video", m4v: "video", ogv: "video",
  mp3: "audio", m4a: "audio", aac: "audio", wav: "audio", flac: "audio", ogg: "audio", oga: "audio", opus: "audio",
  pdf: "pdf",
  txt: "text", md: "text", markdown: "text", log: "text", csv: "text", tsv: "text", json: "text",
  yaml: "text", yml: "text", toml: "text", ini: "text", conf: "text", cfg: "text", xml: "text",
  py: "text", js: "text", ts: "text", tsx: "text", jsx: "text", css: "text", sh: "text", go: "text",
  rs: "text", java: "text", c: "text", h: "text", cpp: "text", sql: "text", srt: "text", env: "text",
};

/**
 * Decide how (and whether) to preview a file. HTML is intentionally never
 * rendered (it would run in the dashboard's origin); it can be downloaded.
 */
export function previewKind(name: string, mime?: string | null): PreviewKind {
  const m = (mime || "").toLowerCase().split(";")[0].trim();
  if (m && m !== "application/octet-stream") {
    if (m === "text/html" || m === "application/xhtml+xml") return null;
    if (m === "image/svg+xml") return "image"; // rendered via <img>, scripts don't run
    if (m.startsWith("image/")) return "image";
    if (m.startsWith("video/")) return "video";
    if (m.startsWith("audio/")) return "audio";
    if (m === "application/pdf") return "pdf";
    if (m.startsWith("text/") || TEXT_MIMES.has(m)) return "text";
  }
  const ext = extensionOf(name);
  if (ext === "html" || ext === "htm") return null;
  return EXT_KIND[ext] ?? null;
}
