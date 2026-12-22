"use client";

import Link from "next/link";
import { api, type NodeOut, type Overview } from "@/lib/api";
import { formatAgo, formatBytes, formatDate, percent } from "@/lib/format";
import { useAsync, useNow } from "@/lib/hooks";
import { CapacityBar } from "@/components/CapacityBar";
import { CopiesBadge } from "@/components/CopiesBadge";
import { ErrorState, Loading } from "@/components/States";
import styles from "./overview.module.css";

const REFRESH_MS = 5000;

function statusBadge(state: string) {
  switch (state) {
    case "ok":
      return <span className="badge badge-ok">OK</span>;
    case "unavailable":
      return <span className="badge badge-warn">Not connected</span>;
    case "disabled":
      return <span className="badge">Disabled</span>;
    default:
      return <span className="badge badge-danger">{state === "error" ? "Error" : state}</span>;
  }
}

export function OverviewView() {
  const { data, error, loading, reload } = useAsync<{ overview: Overview; nodes: NodeOut[] }>(
    async (signal) => {
      const [overview, nodes] = await Promise.all([api.overview(signal), api.nodes(signal)]);
      return { overview, nodes: nodes.nodes };
    },
    [],
    REFRESH_MS,
  );
  const now = useNow(1000);

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Overview</h1>
          <p className="muted small">Refreshes every 5 seconds.</p>
        </div>
      </div>

      {loading && !data && <Loading />}
      {error != null && !data && <ErrorState error={error} title="Could not load overview" onRetry={reload} />}
      {error != null && data && (
        <div className="alert alert-warn" role="status" style={{ marginBottom: "1rem" }}>
          Lost contact with the server; showing the last known data.
        </div>
      )}

      {data && <OverviewBody overview={data.overview} nodes={data.nodes} now={now} />}
    </>
  );
}

function OverviewBody({ overview: o, nodes, now }: { overview: Overview; nodes: NodeOut[]; now: number }) {
  const replicationDisabled = o.replication.target <= 0;
  const totalTracked = o.replication.fully_replicated + o.replication.pending;
  return (
    <div className="stack">
      <section className="grid" aria-label="Summary">
        <div className="card">
          <div className="stat-label">Files</div>
          <div className="stat-value">{o.files.count.toLocaleString()}</div>
          <div className="stat-sub">
            {formatBytes(o.files.bytes)} stored
            {o.files.trashed > 0 && (
              <>
                {" · "}
                <Link href="/trash">{o.files.trashed.toLocaleString()} in trash</Link>
              </>
            )}
          </div>
        </div>

        <div className="card">
          <div className="stat-label">Replication</div>
          {replicationDisabled ? (
            <>
              <div className="stat-value">Off</div>
              <div className="stat-sub">Replication target is 0 — files exist only on the Dell.</div>
            </>
          ) : (
            <>
              <div className="stat-value">
                {o.replication.fully_replicated.toLocaleString()}
                <span className={styles.of}> / {totalTracked.toLocaleString()}</span>
              </div>
              <CapacityBar
                used={o.replication.fully_replicated}
                total={totalTracked}
                label="Files fully replicated"
                tone="ok"
              />
              <div className="stat-sub" style={{ marginTop: "0.4rem" }}>
                {o.replication.pending > 0 ? (
                  <span className="badge badge-info">{o.replication.pending.toLocaleString()} pending</span>
                ) : (
                  <span className="badge badge-ok">All replicated</span>
                )}{" "}
                target: {o.replication.target} node {o.replication.target === 1 ? "copy" : "copies"} per file
              </div>
            </>
          )}
        </div>

        <div className="card">
          <div className="stat-label">Storage nodes</div>
          <div className="stat-value">
            {o.nodes.online}
            <span className={styles.of}> / {o.nodes.total} online</span>
          </div>
          <CapacityBar used={o.nodes.used_bytes} total={o.nodes.capacity_bytes} label="Combined node usage" />
          <div className="stat-sub" style={{ marginTop: "0.4rem" }}>
            {formatBytes(o.nodes.used_bytes)} used · {formatBytes(o.nodes.free_bytes)} free of{" "}
            {formatBytes(o.nodes.capacity_bytes)}
          </div>
        </div>

        <div className="card">
          <div className="stat-label">Primary server (Dell)</div>
          <dl className={styles.kv}>
            <dt>Blob store</dt>
            <dd>{statusBadge(o.primary.blobstore)}</dd>
            <dt>Existing HDD</dt>
            <dd>
              {statusBadge(o.primary.hdd)}
              {o.primary.hdd === "ok" && (
                <>
                  {" "}
                  <Link href="/hdd" className="small">
                    Browse
                  </Link>
                </>
              )}
            </dd>
          </dl>
        </div>
      </section>

      <section className="card" aria-labelledby="ov-nodes">
        <div className="card-title">
          <h2 id="ov-nodes">Nodes</h2>
          <Link href="/nodes" className="small">
            Details
          </Link>
        </div>
        {nodes.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            No storage nodes registered yet. Start a node agent with the enrolment token to add one.
          </p>
        ) : (
          <ul className={styles.nodeList}>
            {nodes.map((n) => {
              const cap = n.quota_bytes ?? n.capacity_bytes;
              return (
                <li key={n.id}>
                  <div className={styles.nodeHead}>
                    <strong className="truncate" title={n.name}>
                      {n.name}
                    </strong>
                    {n.revoked_at ? (
                      <span className="badge badge-danger">revoked</span>
                    ) : (
                      <span className={`badge ${n.status === "online" ? "badge-ok" : "badge-danger"}`}>{n.status}</span>
                    )}
                  </div>
                  <CapacityBar used={n.used_bytes} total={cap} label={`${n.name} usage`} />
                  <div className="muted small">
                    {formatBytes(n.used_bytes)} of {formatBytes(cap)}
                    {n.quota_bytes != null ? " quota" : ""} ({Math.round(percent(n.used_bytes, cap))}%) · seen{" "}
                    {formatAgo(n.last_seen_at, now)}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="card" aria-labelledby="ov-recent">
        <div className="card-title">
          <h2 id="ov-recent">Recent files</h2>
          <Link href="/files" className="small">
            All files
          </Link>
        </div>
        {o.recent_files.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            No files yet. <Link href="/files">Upload your first file.</Link>
          </p>
        ) : (
          <div className={styles.tableScroll}>
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col" className="hide-sm">
                    Folder
                  </th>
                  <th scope="col" className="num">
                    Size
                  </th>
                  <th scope="col">Copies</th>
                  <th scope="col" className="hide-sm">
                    Added
                  </th>
                </tr>
              </thead>
              <tbody>
                {o.recent_files.map((f) => (
                  <tr key={f.id}>
                    <td className={styles.nameCell}>
                      <Link href={`/files?folder=${encodeURIComponent(f.folder)}`} className="truncate" title={f.name}>
                        {f.name}
                      </Link>
                    </td>
                    <td className="hide-sm muted truncate" style={{ maxWidth: "14rem" }}>
                      {f.folder}
                    </td>
                    <td className="num nowrap">{formatBytes(f.size)}</td>
                    <td>
                      <CopiesBadge file={f} />
                    </td>
                    <td className="hide-sm nowrap muted">{formatDate(f.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
