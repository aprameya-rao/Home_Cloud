import { formatBytes, percent } from "@/lib/format";

export function CapacityBar({
  used,
  total,
  label,
  tone,
}: {
  used: number;
  total: number;
  label: string;
  tone?: "ok" | "warn" | "danger";
}) {
  const pct = percent(used, total);
  const autoTone = tone ?? (pct >= 90 ? "danger" : pct >= 75 ? "warn" : undefined);
  return (
    <div>
      <div
        className={`bar${autoTone ? ` ${autoTone}` : ""}`}
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct)}
        aria-valuetext={`${formatBytes(used)} of ${formatBytes(total)} (${Math.round(pct)}%)`}
      >
        <span style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}
