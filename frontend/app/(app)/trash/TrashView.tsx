"use client";

import { useState } from "react";
import { api, ApiError, errorMessage, type FileOut } from "@/lib/api";
import { formatBytes, formatDate, plural } from "@/lib/format";
import { useAsync } from "@/lib/hooks";
import { ConfirmDialog } from "@/components/Dialog";
import { IconTrash } from "@/components/Icons";
import { Empty, ErrorState, Loading } from "@/components/States";
import { useUser } from "@/components/UserContext";

export function TrashView() {
  const user = useUser();
  const { data, error, loading, reload } = useAsync(async () => (await api.trash()).files, []);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [purgeTarget, setPurgeTarget] = useState<FileOut | null>(null);

  const restore = async (f: FileOut) => {
    setBusyId(f.id);
    setMessage(null);
    try {
      const out = await api.restore(f.id);
      setMessage({ tone: "ok", text: `Restored "${out?.name ?? f.name}" to ${out?.folder ?? f.folder}.` });
      reload();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setMessage({
          tone: "error",
          text: `Can't restore "${f.name}": a file with that name already exists in ${f.folder}. Rename or move that file first.`,
        });
      } else {
        setMessage({ tone: "error", text: errorMessage(e) });
      }
    } finally {
      setBusyId(null);
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Trash</h1>
          <p className="muted small">
            Deleted files stay here until {user.is_admin ? "you delete them permanently" : "an admin deletes them permanently"}.
          </p>
        </div>
        {data && data.length > 0 && <span className="muted small">{plural(data.length, "file")}</span>}
      </div>

      {message && (
        <div className={`alert ${message.tone === "ok" ? "alert-ok" : "alert-error"}`} role="status" style={{ marginBottom: "1rem" }}>
          {message.text}
        </div>
      )}

      {loading && !data && <Loading />}
      {error != null && <ErrorState error={error} title="Could not load trash" onRetry={reload} />}
      {data && data.length === 0 && (
        <div className="card">
          <Empty title="Trash is empty" icon={<IconTrash width={32} height={32} />} />
        </div>
      )}
      {data && data.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col" className="hide-sm">
                  Original folder
                </th>
                <th scope="col" className="num hide-sm">
                  Size
                </th>
                <th scope="col" className="hide-sm">
                  Deleted
                </th>
                <th scope="col" className="actions">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.map((f) => (
                <tr key={f.id}>
                  <td style={{ maxWidth: 0, width: "45%" }}>
                    <div className="truncate" title={f.name} style={{ fontWeight: 500 }}>
                      {f.name}
                    </div>
                    <div className="muted small truncate hide-lg" title={f.folder}>
                      {f.folder} · {formatBytes(f.size)}
                    </div>
                  </td>
                  <td className="hide-sm muted">
                    <div className="truncate" title={f.folder} style={{ maxWidth: "14rem" }}>
                      {f.folder}
                    </div>
                  </td>
                  <td className="num nowrap hide-sm">{formatBytes(f.size)}</td>
                  <td className="nowrap muted hide-sm">{formatDate(f.deleted_at)}</td>
                  <td className="actions">
                    <div className="toolbar" style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}>
                      <button type="button" className="btn btn-sm" onClick={() => restore(f)} disabled={busyId === f.id}>
                        {busyId === f.id ? "Restoring…" : "Restore"}
                      </button>
                      {user.is_admin && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          style={{ color: "var(--danger)" }}
                          onClick={() => setPurgeTarget(f)}
                          disabled={busyId === f.id}
                        >
                          Delete forever
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDialog
        open={purgeTarget !== null}
        title="Delete permanently?"
        danger
        confirmLabel="Delete permanently"
        message={
          purgeTarget && (
            <div className="stack" style={{ gap: "0.6rem" }}>
              <p style={{ margin: 0 }}>
                <strong>{purgeTarget.name}</strong> ({formatBytes(purgeTarget.size)}) will be permanently deleted from the
                Dell and from every storage node that holds a copy.
              </p>
              <p className="alert alert-error" style={{ margin: 0 }}>
                This cannot be undone. The file cannot be recovered afterwards.
              </p>
            </div>
          )
        }
        onClose={() => setPurgeTarget(null)}
        onConfirm={async () => {
          if (!purgeTarget) return;
          const name = purgeTarget.name;
          await api.purge(purgeTarget.id);
          setMessage({ tone: "ok", text: `"${name}" was permanently deleted.` });
          reload();
        }}
      />
    </>
  );
}
