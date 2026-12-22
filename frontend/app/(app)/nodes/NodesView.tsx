"use client";

import { useState } from "react";
import { api, type NodeOut } from "@/lib/api";
import { formatAgo, formatBytes, formatDate, percent } from "@/lib/format";
import { useAsync, useNow } from "@/lib/hooks";
import { CapacityBar } from "@/components/CapacityBar";
import { ConfirmDialog } from "@/components/Dialog";
import { IconNodes } from "@/components/Icons";
import { Empty, ErrorState, Loading } from "@/components/States";
import { useUser } from "@/components/UserContext";
import styles from "./nodes.module.css";

const REFRESH_MS = 5000;

export function NodesView() {
  const user = useUser();
  const { data, error, loading, reload } = useAsync(async (signal) => (await api.nodes(signal)).nodes, [], REFRESH_MS);
  const now = useNow(1000);
  const [target, setTarget] = useState<{ kind: "revoke" | "approve"; node: NodeOut } | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const online = data?.filter((n) => n.status === "online" && !n.revoked_at).length ?? 0;
  const revoked = data?.filter((n) => n.revoked_at).length ?? 0;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Storage nodes</h1>
          <p className="muted small">
            {data ? `${online} of ${data.length} online${revoked ? ` · ${revoked} revoked` : ""} · ` : ""}Refreshes every 5 seconds.
          </p>
        </div>
      </div>

      {message && (
        <div className="alert alert-ok" role="status" style={{ marginBottom: "1rem" }}>
          {message}
        </div>
      )}
      {error != null && data && (
        <div className="alert alert-warn" role="status" style={{ marginBottom: "1rem" }}>
          Lost contact with the server; showing the last known data.
        </div>
      )}

      {loading && !data && <Loading />}
      {error != null && !data && <ErrorState error={error} title="Could not load nodes" onRetry={reload} />}
      {data && data.length === 0 && (
        <div className="card">
          <Empty title="No nodes registered" icon={<IconNodes width={32} height={32} />}>
            <p>
              Storage nodes appear here once a node agent registers with the enrolment token. Files are kept on the Dell
              until a node is available to hold a replica.
            </p>
          </Empty>
        </div>
      )}
      {data && data.length > 0 && (
        <ul className={styles.list}>
          {data.map((n) => (
            <NodeCard
              key={n.id}
              node={n}
              now={now}
              isAdmin={user.is_admin}
              onRevoke={() => setTarget({ kind: "revoke", node: n })}
              onApprove={() => setTarget({ kind: "approve", node: n })}
            />
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={target?.kind === "revoke"}
        title="Revoke node?"
        danger
        confirmLabel="Revoke"
        message={
          target?.kind === "revoke" && (
            <div className="stack" style={{ gap: "0.6rem" }}>
              <p style={{ margin: 0 }}>
                <strong>{target.node.name}</strong> will stop receiving and serving replicas. Its{" "}
                {target.node.replica_count.toLocaleString()} replica record{target.node.replica_count === 1 ? "" : "s"} will
                be marked missing and re-replicated to other online nodes when possible.
              </p>
              <p style={{ margin: 0 }}>
                The node <strong>cannot re-enrol</strong>, even if its agent is still running, until an admin approves it
                again on this page.
              </p>
              <p className="muted small" style={{ margin: 0 }}>
                Blobs already on the node are not deleted.
              </p>
            </div>
          )
        }
        onClose={() => setTarget(null)}
        onConfirm={async () => {
          if (target?.kind !== "revoke") return;
          const name = target.node.name;
          await api.revokeNode(target.node.id);
          setMessage(`Node "${name}" was revoked. It cannot re-enrol until approved.`);
          reload();
        }}
      />

      <ConfirmDialog
        open={target?.kind === "approve"}
        title="Approve node?"
        confirmLabel="Approve"
        message={
          target?.kind === "approve" && (
            <div className="stack" style={{ gap: "0.6rem" }}>
              <p style={{ margin: 0 }}>
                <strong>{target.node.name}</strong> will be allowed to register again. Once its agent re-enrols, it can
                receive new replicas.
              </p>
              <p className="muted small" style={{ margin: 0 }}>
                Only approve nodes you recognise. A revoked agent backs off for up to 10 minutes before retrying.
              </p>
            </div>
          )
        }
        onClose={() => setTarget(null)}
        onConfirm={async () => {
          if (target?.kind !== "approve") return;
          const name = target.node.name;
          await api.approveNode(target.node.id);
          setMessage(`Node "${name}" was approved and may register again.`);
          reload();
        }}
      />
    </>
  );
}

function NodeCard({
  node: n,
  now,
  isAdmin,
  onRevoke,
  onApprove,
}: {
  node: NodeOut;
  now: number;
  isAdmin: boolean;
  onRevoke: () => void;
  onApprove: () => void;
}) {
  const revoked = Boolean(n.revoked_at);
  const awaiting = !revoked && Boolean(n.awaiting_registration);
  const online = n.status === "online";
  const quota = n.quota_bytes;
  return (
    <li className={`card ${styles.card}`}>
      <div className={styles.head}>
        <div className={styles.title}>
          <h2 className="truncate" title={n.name}>
            {n.name}
          </h2>
          {revoked ? (
            <span className="badge badge-danger" title={n.revoked_at ? `Revoked ${formatDate(n.revoked_at)}` : undefined}>
              Revoked
            </span>
          ) : awaiting ? (
            <span className="badge badge-warn">Awaiting registration</span>
          ) : (
            <span className={`badge ${online ? "badge-ok" : "badge-danger"}`}>{online ? "Online" : "Offline"}</span>
          )}
        </div>
        <span className="muted small nowrap" title={n.last_seen_at ? formatDate(n.last_seen_at) : undefined}>
          last seen {formatAgo(n.last_seen_at, now)}
        </span>
      </div>
      {revoked && (
        <div className="alert alert-warn small" style={{ padding: "0.45rem 0.7rem" }}>
          Revoked{n.revoked_at ? ` ${formatAgo(n.revoked_at, now)}` : ""}. This node cannot re-enrol until an admin approves it.
        </div>
      )}
      {awaiting && (
        <div className="alert alert-warn small" style={{ padding: "0.45rem 0.7rem" }}>
          Approved. Waiting for the agent to register again; it gets no replicas until then.
        </div>
      )}
      <div className="mono muted small truncate" title={n.base_url}>
        {n.base_url}
      </div>

      <div className={styles.section}>
        <div className={styles.barLabel}>
          <span>Disk</span>
          <span className="muted">
            {formatBytes(n.capacity_bytes - n.free_bytes)} used · {formatBytes(n.free_bytes)} free of{" "}
            {formatBytes(n.capacity_bytes)}
          </span>
        </div>
        <CapacityBar used={n.capacity_bytes - n.free_bytes} total={n.capacity_bytes} label={`${n.name} disk usage`} />
      </div>

      <div className={styles.section}>
        <div className={styles.barLabel}>
          <span>HomeCloud data</span>
          <span className="muted">
            {formatBytes(n.used_bytes)}
            {quota != null ? ` of ${formatBytes(quota)} quota (${Math.round(percent(n.used_bytes, quota))}%)` : " · no quota"}
          </span>
        </div>
        {quota != null ? (
          <CapacityBar used={n.used_bytes} total={quota} label={`${n.name} quota usage`} />
        ) : (
          <CapacityBar used={n.used_bytes} total={n.capacity_bytes} label={`${n.name} HomeCloud data`} tone="ok" />
        )}
      </div>

      <dl className={styles.stats}>
        <div>
          <dt>Blobs</dt>
          <dd>{n.blob_count.toLocaleString()}</dd>
        </div>
        <div>
          <dt>Replicas</dt>
          <dd>{n.replica_count.toLocaleString()}</dd>
        </div>
        <div>
          <dt>Agent</dt>
          <dd className="truncate" title={n.agent_version}>
            {n.agent_version || "—"}
          </dd>
        </div>
        <div>
          <dt>Registered</dt>
          <dd title={n.registered_at}>{formatDate(n.registered_at)}</dd>
        </div>
      </dl>

      {isAdmin && (
        <div className={styles.footer}>
          {revoked ? (
            <button type="button" className="btn btn-sm" onClick={onApprove}>
              Approve
            </button>
          ) : (
            <button type="button" className="btn btn-sm" style={{ color: "var(--danger)" }} onClick={onRevoke}>
              Revoke
            </button>
          )}
        </div>
      )}
    </li>
  );
}
