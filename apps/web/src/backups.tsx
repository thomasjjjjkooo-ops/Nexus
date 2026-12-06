import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import type {
  BackupRecordView,
  BackupScheduleInput,
  BackupScheduleView,
  BackupStatusView,
  RemoteFileItem,
  RemoteTestInput,
  RemoteTestResult,
} from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { t } from "./copy";

type PasswordList = components["schemas"]["PasswordList"];

function formatSize(bytes: number): string {
  const units = ["B", "KiB", "MiB", "GiB"];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[index]}`;
}

export function Backups() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<BackupScheduleView | null>(null);
  const [showForm, setShowForm] = useState(false);

  const [name, setName] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [intervalHours, setIntervalHours] = useState("24");
  const [retentionCount, setRetentionCount] = useState("7");
  const [remoteKind, setRemoteKind] = useState<"" | "webdav" | "http_put">("");
  const [remoteUrl, setRemoteUrl] = useState("");
  const [remoteUsername, setRemoteUsername] = useState("");
  const [remoteSecret, setRemoteSecret] = useState("");
  const [remoteSecretRef, setRemoteSecretRef] = useState("");
  const [remotePrune, setRemotePrune] = useState(false);
  const [browsingSchedule, setBrowsingSchedule] =
    useState<BackupScheduleView | null>(null);

  const status = useQuery({
    queryKey: ["backups", "status"],
    queryFn: ({ signal }) =>
      api<BackupStatusView>("/backups/status", { signal }),
  });
  const records = useQuery({
    queryKey: ["backups", "list"],
    queryFn: ({ signal }) => api<BackupRecordView[]>("/backups", { signal }),
  });
  const schedules = useQuery({
    queryKey: ["backups", "schedules"],
    queryFn: ({ signal }) =>
      api<BackupScheduleView[]>("/backups/schedules", { signal }),
  });
  const passwords = useQuery({
    queryKey: ["passwords"],
    queryFn: ({ signal }) => api<PasswordList>("/passwords", { signal }),
    enabled: showForm && Boolean(remoteKind),
  });
  const remoteFiles = useQuery({
    queryKey: ["backups", "remote", browsingSchedule?.id],
    queryFn: ({ signal }) =>
      api<RemoteFileItem[]>(
        `/backups/schedules/${browsingSchedule?.id}/remote`,
        { signal },
      ),
    enabled: Boolean(browsingSchedule),
  });

  function invalidateAll() {
    void queryClient.invalidateQueries({ queryKey: ["backups"] });
  }

  const createSnapshot = useMutation({
    mutationFn: () => api<BackupRecordView>("/backups", { method: "POST" }),
    onSuccess: invalidateAll,
  });

  const verifySnapshot = useMutation({
    mutationFn: (id: string) =>
      api<BackupRecordView>(`/backups/${id}/verify`, { method: "POST" }),
    onSuccess: invalidateAll,
  });

  const deleteSnapshot = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/backups/${id}`, { method: "DELETE" }),
    onSuccess: invalidateAll,
  });

  const saveSchedule = useMutation({
    mutationFn: async (payload: BackupScheduleInput) => {
      if (editing) {
        return api<BackupScheduleView>(`/backups/schedules/${editing.id}`, {
          method: "PUT",
          body: payload,
        });
      }
      return api<BackupScheduleView>("/backups/schedules", {
        method: "POST",
        body: payload,
      });
    },
    onSuccess: () => {
      setShowForm(false);
      setEditing(null);
      setRemoteSecret("");
      invalidateAll();
    },
  });

  const runSchedule = useMutation({
    mutationFn: (id: string) =>
      api<BackupRecordView>(`/backups/schedules/${id}/run`, { method: "POST" }),
    onSuccess: invalidateAll,
  });

  const deleteSchedule = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/backups/schedules/${id}`, { method: "DELETE" }),
    onSuccess: invalidateAll,
  });

  const testRemote = useMutation({
    mutationFn: (payload: RemoteTestInput) =>
      api<RemoteTestResult>("/backups/remote/test", {
        method: "POST",
        body: payload,
      }),
  });

  const pullRemote = useMutation({
    mutationFn: ({
      scheduleId,
      filename,
    }: {
      scheduleId: string;
      filename: string;
    }) =>
      api<BackupRecordView>(
        `/backups/schedules/${scheduleId}/remote/${encodeURIComponent(filename)}/pull`,
        { method: "POST" },
      ),
    onSuccess: invalidateAll,
  });

  const deleteRemote = useMutation({
    mutationFn: ({
      scheduleId,
      filename,
    }: {
      scheduleId: string;
      filename: string;
    }) =>
      api<void>(
        `/backups/schedules/${scheduleId}/remote/${encodeURIComponent(filename)}`,
        { method: "DELETE" },
      ),
    onSuccess: invalidateAll,
  });

  function startNewSchedule() {
    setEditing(null);
    setName("");
    setEnabled(true);
    setIntervalHours("24");
    setRetentionCount("7");
    setRemoteKind("");
    setRemoteUrl("");
    setRemoteUsername("");
    setRemoteSecret("");
    setRemoteSecretRef("");
    setRemotePrune(false);
    testRemote.reset();
    setShowForm(true);
  }

  function startEditSchedule(item: BackupScheduleView) {
    setEditing(item);
    setName(item.name);
    setEnabled(item.enabled);
    setIntervalHours(String(item.interval_hours));
    setRetentionCount(String(item.retention_count));
    setRemoteKind(item.remote_kind ?? "");
    setRemoteUrl(item.remote_url ?? "");
    setRemoteUsername(item.remote_username ?? "");
    setRemoteSecret("");
    setRemoteSecretRef("");
    setRemotePrune(Boolean(item.remote_prune));
    testRemote.reset();
    setShowForm(true);
  }

  function submitSchedule(event: FormEvent) {
    event.preventDefault();
    const payload: BackupScheduleInput = {
      name: name.trim(),
      enabled,
      interval_hours: Math.max(1, Number(intervalHours) || 24),
      retention_count: Math.max(1, Number(retentionCount) || 7),
      remote_kind: remoteKind || null,
      remote_url: remoteKind && remoteUrl.trim() ? remoteUrl.trim() : null,
      remote_username: remoteUsername.trim() || null,
      remote_prune: Boolean(remoteKind && remotePrune),
      ...(remoteSecretRef
        ? { remote_secret_ref: remoteSecretRef }
        : remoteSecret
          ? { remote_secret: remoteSecret }
          : {}),
    };
    saveSchedule.mutate(payload);
  }

  const mutationError =
    createSnapshot.error ??
    verifySnapshot.error ??
    deleteSnapshot.error ??
    saveSchedule.error ??
    runSchedule.error ??
    deleteSchedule.error ??
    testRemote.error ??
    pullRemote.error ??
    deleteRemote.error;

  return (
    <div className="stack">
      <p className="muted">{t("backupsHint")}</p>
      {status.isError && <ErrorBanner error={status.error} />}
      {Boolean(mutationError) && <ErrorBanner error={mutationError} />}

      {status.data && (
        <section className="panel editor">
          <div className="panel-head">
            <h2>{t("backups")}</h2>
            <div className="actions-row">
              <Badge tone={status.data.configured ? "good" : "bad"}>
                {status.data.configured
                  ? t("backupsReady")
                  : t("backupsNotConfigured")}
              </Badge>
              <button
                type="button"
                className="button primary compact"
                disabled={!status.data.configured || createSnapshot.isPending}
                onClick={() => createSnapshot.mutate()}
              >
                {t("backupsCreateNow")}
              </button>
            </div>
          </div>

          <div className="metrics">
            <article className="metric-card">
              <span>{t("backupsSnapshots")}</span>
              <strong>{status.data.total_records}</strong>
            </article>
            <article className="metric-card">
              <span>{t("backupsTotalSize")}</span>
              <strong>{formatSize(status.data.total_size_bytes)}</strong>
            </article>
            <article className="metric-card">
              <span>{t("backupsLastRun")}</span>
              <strong>
                {status.data.last_backup_at ? (
                  <Timestamp
                    value={new Date(
                      status.data.last_backup_at * 1000,
                    ).toISOString()}
                  />
                ) : (
                  "—"
                )}
              </strong>
            </article>
          </div>
          {status.data.backup_dir && (
            <p className="muted panel-subtitle">
              {t("backupsDir")}: <code>{status.data.backup_dir}</code>
            </p>
          )}
        </section>
      )}

      <section className="panel editor">
        <div className="panel-head">
          <h2>{t("backupsSnapshots")}</h2>
        </div>
        {!records.data || records.data.length === 0 ? (
          <p className="muted">{t("backupsNoSnapshots")}</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("backupsFile")}</th>
                  <th>{t("backupsTrigger")}</th>
                  <th>{t("backupsRevision")}</th>
                  <th>{t("ollamaDiskSize")}</th>
                  <th>{t("status")}</th>
                  <th>{t("backupsRemoteSync")}</th>
                  <th>{t("time")}</th>
                  <th>{t("actions")}</th>
                </tr>
              </thead>
              <tbody>
                {records.data.map((row) => (
                  <tr key={row.id}>
                    <td>
                      <code>{row.filename}</code>
                      <div className="muted">
                        SHA-256: <code>{row.sha256.slice(0, 12)}</code>
                      </div>
                    </td>
                    <td>
                      <Badge tone="muted">
                        {row.trigger === "scheduled"
                          ? t("backupsScheduled")
                          : t("backupsManual")}
                      </Badge>
                    </td>
                    <td>
                      <code>{row.db_revision}</code>
                    </td>
                    <td>{formatSize(row.size_bytes)}</td>
                    <td>
                      {row.status === "pruned" ? (
                        <Badge tone="muted">{t("backupsPruned")}</Badge>
                      ) : row.verify_status === "valid" ? (
                        <Badge tone="good">{t("backupsVerified")}</Badge>
                      ) : row.verify_status === "invalid" ? (
                        <Badge tone="bad">{t("backupsInvalid")}</Badge>
                      ) : (
                        <Badge tone="muted">{t("backupsUnverified")}</Badge>
                      )}
                    </td>
                    <td>
                      {row.remote_status === "synced" ? (
                        <Badge tone="good">{t("backupsSynced")}</Badge>
                      ) : row.remote_status === "failed" ? (
                        <Badge tone="bad">{t("failed")}</Badge>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <Timestamp
                        value={new Date(row.created_at * 1000).toISOString()}
                      />
                    </td>
                    <td className="actions-cell">
                      {row.status === "ready" && (
                        <>
                          <button
                            type="button"
                            className="button compact"
                            disabled={verifySnapshot.isPending}
                            onClick={() => verifySnapshot.mutate(row.id)}
                          >
                            {t("backupsVerify")}
                          </button>
                          <a
                            className="button compact"
                            href={`/api/v1/backups/${row.id}/download`}
                            download={row.filename}
                          >
                            {t("backupsDownload")}
                          </a>
                        </>
                      )}
                      <button
                        type="button"
                        className="button compact"
                        disabled={deleteSnapshot.isPending}
                        onClick={() => {
                          if (window.confirm(t("backupsConfirmDelete"))) {
                            deleteSnapshot.mutate(row.id);
                          }
                        }}
                      >
                        {t("alertsDelete")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel editor">
        <div className="panel-head">
          <h2>{t("backupsSchedules")}</h2>
          <button
            type="button"
            className="button primary compact"
            onClick={startNewSchedule}
          >
            {t("backupsAddSchedule")}
          </button>
        </div>

        {showForm && (
          <form className="form-grid" onSubmit={submitSchedule}>
            <h3>
              {editing ? t("backupsEditSchedule") : t("backupsAddSchedule")}
            </h3>
            <label>
              {t("backupsScheduleName")}
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
                maxLength={100}
                placeholder="Daily encrypted backup"
              />
            </label>
            <label>
              {t("backupsIntervalHours")}
              <input
                type="number"
                min={1}
                max={720}
                value={intervalHours}
                onChange={(e) => setIntervalHours(e.target.value)}
                required
              />
            </label>
            <label>
              {t("backupsRetention")}
              <input
                type="number"
                min={1}
                max={100}
                value={retentionCount}
                onChange={(e) => setRetentionCount(e.target.value)}
                required
              />
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
              />
              {t("backupsEnabled")}
            </label>
            <label>
              {t("backupsRemoteKind")}
              <select
                value={remoteKind}
                onChange={(e) =>
                  setRemoteKind(e.target.value as "" | "webdav" | "http_put")
                }
              >
                <option value="">{t("backupsRemoteNone")}</option>
                <option value="webdav">{t("backupsRemoteWebdav")}</option>
                <option value="http_put">{t("backupsRemoteHttpPut")}</option>
              </select>
            </label>
            {remoteKind && (
              <>
                <label>
                  {t("backupsRemoteUrl")}
                  <input
                    type="url"
                    required
                    list="backup-allowed-targets"
                    value={remoteUrl}
                    onChange={(e) => setRemoteUrl(e.target.value)}
                    placeholder={
                      status.data?.allowed_targets[0] ??
                      "https://dav.example.com/nexus-backups"
                    }
                  />
                  {(status.data?.allowed_targets.length ?? 0) > 0 && (
                    <datalist id="backup-allowed-targets">
                      {status.data?.allowed_targets.map((url) => (
                        <option key={url} value={url} />
                      ))}
                    </datalist>
                  )}
                </label>
                <label>
                  {t("backupsRemoteUser")}
                  <input
                    value={remoteUsername}
                    onChange={(e) => setRemoteUsername(e.target.value)}
                    maxLength={200}
                  />
                </label>
                <label>
                  {t("backupsRemoteSecretRef")}
                  <select
                    value={remoteSecretRef}
                    onChange={(e) => setRemoteSecretRef(e.target.value)}
                  >
                    <option value="">{t("backupsRemoteSecretRefNone")}</option>
                    {(passwords.data?.entries ?? []).map((entry) => (
                      <option key={entry.id} value={entry.id}>
                        {entry.application}
                        {entry.username ? ` (${entry.username})` : ""}
                      </option>
                    ))}
                  </select>
                </label>
                {!remoteSecretRef && (
                  <label>
                    {t("backupsRemoteSecret")}
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={remoteSecret}
                      onChange={(e) => setRemoteSecret(e.target.value)}
                    />
                  </label>
                )}
                {remoteKind === "webdav" && (
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={remotePrune}
                      onChange={(e) => setRemotePrune(e.target.checked)}
                    />
                    {t("backupsRemotePrune")}
                  </label>
                )}
                <div className="actions-row">
                  <button
                    type="button"
                    className="button compact"
                    disabled={!remoteUrl.trim() || testRemote.isPending}
                    onClick={() => {
                      testRemote.mutate({
                        ...(editing ? { schedule_id: editing.id } : {}),
                        remote_kind: remoteKind,
                        remote_url: remoteUrl.trim(),
                        remote_username: remoteUsername.trim() || null,
                        ...(remoteSecretRef
                          ? { remote_secret_ref: remoteSecretRef }
                          : remoteSecret
                            ? { remote_secret: remoteSecret }
                            : {}),
                      });
                    }}
                  >
                    {t("backupsTestRemote")}
                  </button>
                  {testRemote.data && (
                    <Badge tone={testRemote.data.ok ? "good" : "bad"}>
                      HTTP {testRemote.data.status_code} ·{" "}
                      {testRemote.data.duration_ms} ms ·{" "}
                      {testRemote.data.detail}
                    </Badge>
                  )}
                </div>
              </>
            )}
            <div className="actions-row">
              <button
                type="submit"
                className="button primary compact"
                disabled={saveSchedule.isPending}
              >
                {t("save")}
              </button>
              <button
                type="button"
                className="button compact"
                onClick={() => {
                  setShowForm(false);
                  setEditing(null);
                }}
              >
                {t("cancel")}
              </button>
            </div>
          </form>
        )}

        {!schedules.data || schedules.data.length === 0 ? (
          <p className="muted">{t("backupsNoSchedules")}</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("name")}</th>
                  <th>{t("status")}</th>
                  <th>{t("backupsIntervalHours")}</th>
                  <th>{t("backupsRetention")}</th>
                  <th>{t("backupsRemoteSync")}</th>
                  <th>{t("backupsNextRun")}</th>
                  <th>{t("actions")}</th>
                </tr>
              </thead>
              <tbody>
                {schedules.data.map((sched) => (
                  <tr key={sched.id}>
                    <td>
                      <strong>{sched.name}</strong>
                      {sched.last_error && (
                        <div className="muted">{sched.last_error}</div>
                      )}
                    </td>
                    <td>
                      <Badge tone={sched.enabled ? "good" : "muted"}>
                        {sched.enabled
                          ? t("backupsEnabled")
                          : t("backupsDisabled")}
                      </Badge>
                    </td>
                    <td>{sched.interval_hours} h</td>
                    <td>{sched.retention_count}</td>
                    <td>
                      {sched.remote_url ? <code>{sched.remote_url}</code> : "—"}
                    </td>
                    <td>
                      {sched.next_run_at ? (
                        <Timestamp
                          value={new Date(
                            sched.next_run_at * 1000,
                          ).toISOString()}
                        />
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="actions-cell">
                      <button
                        type="button"
                        className="button compact primary"
                        disabled={
                          !status.data?.configured || runSchedule.isPending
                        }
                        onClick={() => runSchedule.mutate(sched.id)}
                      >
                        {t("backupsRunNow")}
                      </button>
                      {sched.remote_kind === "webdav" && sched.remote_url && (
                        <button
                          type="button"
                          className="button compact"
                          onClick={() => setBrowsingSchedule(sched)}
                        >
                          {t("backupsRemoteBrowse")}
                        </button>
                      )}
                      <button
                        type="button"
                        className="button compact"
                        onClick={() => startEditSchedule(sched)}
                      >
                        {t("edit")}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        disabled={deleteSchedule.isPending}
                        onClick={() => {
                          if (window.confirm(t("backupsConfirmDeleteSchedule")))
                            deleteSchedule.mutate(sched.id);
                        }}
                      >
                        {t("alertsDelete")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {browsingSchedule && (
        <section className="panel editor">
          <div className="panel-head">
            <h2>
              {t("backupsRemoteBrowse")} · {browsingSchedule.name}
            </h2>
            <div className="actions-row">
              <button
                type="button"
                className="button compact"
                disabled={remoteFiles.isFetching}
                onClick={() => void remoteFiles.refetch()}
              >
                {t("refresh")}
              </button>
              <button
                type="button"
                className="button compact"
                onClick={() => setBrowsingSchedule(null)}
              >
                {t("close")}
              </button>
            </div>
          </div>
          {remoteFiles.isError && <ErrorBanner error={remoteFiles.error} />}
          {remoteFiles.isPending ? (
            <p className="muted">{t("loading")}</p>
          ) : !remoteFiles.data || remoteFiles.data.length === 0 ? (
            <p className="muted">{t("backupsRemoteEmpty")}</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t("backupsFile")}</th>
                    <th>{t("ollamaDiskSize")}</th>
                    <th>{t("time")}</th>
                    <th>{t("actions")}</th>
                  </tr>
                </thead>
                <tbody>
                  {remoteFiles.data.map((item) => (
                    <tr key={item.filename}>
                      <td>
                        <code>{item.filename}</code>
                      </td>
                      <td>
                        {item.size_bytes != null
                          ? formatSize(item.size_bytes)
                          : "—"}
                      </td>
                      <td>{item.last_modified ?? "—"}</td>
                      <td className="actions-cell">
                        <button
                          type="button"
                          className="button compact primary"
                          disabled={pullRemote.isPending}
                          onClick={() =>
                            pullRemote.mutate({
                              scheduleId: browsingSchedule.id,
                              filename: item.filename,
                            })
                          }
                        >
                          {t("backupsRemotePull")}
                        </button>
                        <button
                          type="button"
                          className="button compact"
                          disabled={deleteRemote.isPending}
                          onClick={() => {
                            if (window.confirm(t("backupsConfirmDeleteRemote")))
                              deleteRemote.mutate({
                                scheduleId: browsingSchedule.id,
                                filename: item.filename,
                              });
                          }}
                        >
                          {t("backupsRemoteDelete")}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
