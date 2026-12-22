import type { FileOut } from "@/lib/api";
import { plural } from "@/lib/format";

/** "2 copies" / "1 copy – replicating" badge with replica details in the tooltip. */
export function CopiesBadge({ file }: { file: Pick<FileOut, "copies" | "replicas"> }) {
  const replicas = file.replicas ?? [];
  const pending = replicas.some((r) => r.status === "pending");
  const problem = replicas.some((r) => r.status === "failed" || r.status === "missing");
  const label = plural(file.copies, "copy", "copies") + (pending ? " – replicating" : "");
  const tone = pending ? "badge-info" : file.copies >= 2 ? "badge-ok" : "badge-warn";
  const details =
    "Dell copy" +
    (replicas.length
      ? "; " + replicas.map((r) => `${r.node_name}: ${r.status}`).join("; ")
      : "; no node replicas");
  return (
    <span className={`badge ${tone}`} title={details}>
      {label}
      {problem && !pending && <span className="visually-hidden"> (a replica has a problem)</span>}
      {problem && !pending && <span aria-hidden="true">!</span>}
    </span>
  );
}
