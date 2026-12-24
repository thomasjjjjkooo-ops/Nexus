import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { t, useLanguage } from "./copy";

type Schema = components["schemas"];
type Overview = Schema["OpenListOverview"];
type Instance = Schema["OpenListInstanceView"];
type InstanceInput = Schema["OpenListInstanceInput"];
type Storage = Schema["OpenListStorageView"];
type Task = Schema["OpenListTaskView"];
type TaskKind = Task["kind"];
type WebdavGuide = Schema["OpenListWebdavGuide"];
type FileItem = Schema["OpenListFileItem"];
type CheckResult = Schema["OpenListCheckResult"];
type ConfigExport = Schema["OpenListConfigExport"];
type PasswordList = Schema["PasswordList"];

const TASK_KINDS: TaskKind[] = [
  "offline_download",
  "copy",
  "upload",
  "decompress",
];

function formatSize(bytes: number): string {
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value < 10 && idx > 0 ? value.toFixed(1) : Math.round(value)} ${units[idx]}`;
}

function downloadJson(filename: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function OpenListConsole() {
  const lang = useLanguage();
  const isZh = lang === "zh-CN";
  const l = (en: string, zh: string) => (isZh ? zh : en);
  const queryClient = useQueryClient();

  const [selectedId, setSelectedId] = useState<string>("");
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Instance | null>(null);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [webdavUrl, setWebdavUrl] = useState("");
  const [authMode, setAuthMode] = useState<"token" | "password">("token");
  const [username, setUsername] = useState("");
  const [secret, setSecret] = useState("");
  const [secretRef, setSecretRef] = useState("");
  const [pollEnabled, setPollEnabled] = useState(true);
  const [taskKind, setTaskKind] = useState<TaskKind>("offline_download");
  const [browsePath, setBrowsePath] = useState("/");
  const [copiedClient, setCopiedClient] = useState<string | null>(null);
  const [lastCheck, setLastCheck] = useState<CheckResult | null>(null);

  const overview = useQuery({
    queryKey: ["openlist", "instances"],
    queryFn: ({ signal }) => api<Overview>("/openlist/instances", { signal }),
  });

  const instances = overview.data?.instances ?? [];
  const activeInstance =
    instances.find((item) => item.id === selectedId) ?? instances[0] ?? null;

  const passwords = useQuery({
    queryKey: ["passwords"],
    queryFn: ({ signal }) => api<PasswordList>("/passwords", { signal }),
    enabled: showForm,
  });

  const storages = useQuery({
    queryKey: ["openlist", "storages", activeInstance?.id],
    queryFn: ({ signal }) =>
      api<Storage[]>(`/openlist/instances/${activeInstance?.id}/storages`, {
        signal,
      }),
    enabled: Boolean(activeInstance?.has_secret),
    retry: false,
  });

  const tasks = useQuery({
    queryKey: ["openlist", "tasks", activeInstance?.id, taskKind],
    queryFn: ({ signal }) =>
      api<Task[]>(
        `/openlist/instances/${activeInstance?.id}/tasks?kind=${taskKind}`,
        { signal },
      ),
    enabled: Boolean(activeInstance?.has_secret),
    retry: false,
  });

  const webdav = useQuery({
    queryKey: ["openlist", "webdav", activeInstance?.id],
    queryFn: ({ signal }) =>
      api<WebdavGuide>(`/openlist/instances/${activeInstance?.id}/webdav`, {
        signal,
      }),
    enabled: Boolean(activeInstance),
  });

  const files = useQuery({
    queryKey: ["openlist", "files", activeInstance?.id, browsePath],
    queryFn: ({ signal }) =>
      api<FileItem[]>(
        `/openlist/instances/${activeInstance?.id}/files?path=${encodeURIComponent(browsePath)}`,
        { signal },
      ),
    enabled: Boolean(activeInstance?.has_secret),
    retry: false,
  });

  function invalidateAll() {
    void queryClient.invalidateQueries({ queryKey: ["openlist"] });
  }

  const saveInstance = useMutation({
    mutationFn: async (payload: InstanceInput) => {
      if (editing) {
        return api<Instance>(`/openlist/instances/${editing.id}`, {
          method: "PUT",
          body: payload,
        });
      }
      return api<Instance>("/openlist/instances", {
        method: "POST",
        body: payload,
      });
    },
    onSuccess: (saved) => {
      setShowForm(false);
      setEditing(null);
      setSecret("");
      setSecretRef("");
      setSelectedId(saved.id);
      invalidateAll();
    },
  });

  const deleteInstance = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/openlist/instances/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setSelectedId("");
      setLastCheck(null);
      invalidateAll();
    },
  });

  const checkNow = useMutation({
    mutationFn: (id: string) =>
      api<CheckResult>(`/openlist/instances/${id}/check`, { method: "POST" }),
    onSuccess: (result) => {
      setLastCheck(result);
      invalidateAll();
    },
  });

  const toggleStorage = useMutation({
    mutationFn: ({
      instanceId,
      storageId,
      enable,
    }: {
      instanceId: string;
      storageId: number;
      enable: boolean;
    }) =>
      api<void>(
        `/openlist/instances/${instanceId}/storages/${storageId}/${enable ? "enable" : "disable"}`,
        { method: "POST" },
      ),
    onSuccess: invalidateAll,
  });

  const reloadStorages = useMutation({
    mutationFn: (instanceId: string) =>
      api<void>(`/openlist/instances/${instanceId}/storages/reload`, {
        method: "POST",
      }),
    onSuccess: invalidateAll,
  });

  const taskAction = useMutation({
    mutationFn: ({
      instanceId,
      kind,
      taskId,
      action,
    }: {
      instanceId: string;
      kind: TaskKind;
      taskId: string;
      action: "retry" | "cancel";
    }) =>
      api<void>(
        `/openlist/instances/${instanceId}/tasks/${kind}/${encodeURIComponent(taskId)}/${action}`,
        { method: "POST" },
      ),
    onSuccess: invalidateAll,
  });

  const clearDoneTasks = useMutation({
    mutationFn: ({
      instanceId,
      kind,
    }: {
      instanceId: string;
      kind: TaskKind;
    }) =>
      api<void>(`/openlist/instances/${instanceId}/tasks/${kind}/clear-done`, {
        method: "POST",
      }),
    onSuccess: invalidateAll,
  });

  const exportConfig = useMutation({
    mutationFn: (instanceId: string) =>
      api<ConfigExport>(`/openlist/instances/${instanceId}/export-config`, {
        method: "POST",
      }),
    onSuccess: (data) => {
      const slug = (activeInstance?.name ?? "openlist")
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, "-");
      downloadJson(`${slug}-sanitized-config.json`, data.snapshot);
    },
  });

  function startNew() {
    setEditing(null);
    setName("");
    setBaseUrl(overview.data?.allowed_targets[0] ?? "");
    setWebdavUrl("");
    setAuthMode("token");
    setUsername("");
    setSecret("");
    setSecretRef("");
    setPollEnabled(true);
    setShowForm(true);
  }

  function startEdit(item: Instance) {
    setEditing(item);
    setName(item.name);
    setBaseUrl(item.base_url);
    setWebdavUrl(
      item.webdav_url === `${item.base_url}/dav` ? "" : item.webdav_url,
    );
    setAuthMode(item.auth_mode);
    setUsername(item.username ?? "");
    setSecret("");
    setSecretRef("");
    setPollEnabled(item.poll_enabled);
    setShowForm(true);
  }

  function submitForm(event: FormEvent) {
    event.preventDefault();
    const payload: InstanceInput = {
      name: name.trim(),
      base_url: baseUrl.trim(),
      webdav_url: webdavUrl.trim() || null,
      auth_mode: authMode,
      username: username.trim() || null,
      clear_secret: false,
      poll_enabled: pollEnabled,
      ...(secretRef ? { secret_ref: secretRef } : secret ? { secret } : {}),
    };
    saveInstance.mutate(payload);
  }

  function copyText(key: string, value: string) {
    void navigator.clipboard?.writeText(value);
    setCopiedClient(key);
    window.setTimeout(() => {
      setCopiedClient((prev) => (prev === key ? null : prev));
    }, 1800);
  }

  const parentPath =
    browsePath === "/" ? "/" : browsePath.replace(/\/[^/]+\/?$/, "") || "/";

  const mutationError =
    saveInstance.error ??
    deleteInstance.error ??
    checkNow.error ??
    toggleStorage.error ??
    reloadStorages.error ??
    taskAction.error ??
    clearDoneTasks.error ??
    exportConfig.error;

  const taskKindLabel = (kind: TaskKind) => {
    const map: Record<TaskKind, [string, string]> = {
      offline_download: ["Offline downloads", "离线下载"],
      copy: ["Copy", "跨盘复制"],
      upload: ["Upload", "上传任务"],
      decompress: ["Decompress", "解压任务"],
    };
    return map[kind][isZh ? 1 : 0];
  };

  return (
    <div className="stack">
      <p className="muted">
        {l(
          "Monitor OpenList / AList storage mounts with automated failure alerts, manage offline/copy tasks, copy WebDAV client configs, and browse files read-only.",
          "统一巡检 OpenList / AList 网盘挂载状态并联动告警中心、管理离线与复制任务、一键获取多端 WebDAV 接入配置，并支持只读文件浏览与脱敏配置导出。",
        )}
      </p>

      {overview.isError && <ErrorBanner error={overview.error} />}
      {Boolean(mutationError) && <ErrorBanner error={mutationError} />}

      <section className="panel editor">
        <div className="panel-head">
          <h2>{l("OpenList instances", "OpenList / AList 实例")}</h2>
          <button
            type="button"
            className="button primary compact"
            onClick={startNew}
          >
            {l("Add instance", "添加实例")}
          </button>
        </div>

        {(overview.data?.allowed_targets.length ?? 0) === 0 && (
          <p className="muted">
            {l(
              "Configure NEXUS_OPENLIST_TARGETS (comma-separated HTTP(S) base URLs) in the API environment to allowlist OpenList instances.",
              "请先在服务端配置 NEXUS_OPENLIST_TARGETS（逗号分隔的 HTTP(S) 基础地址白名单）以接入 OpenList 实例。",
            )}
          </p>
        )}

        {showForm && (
          <form className="form-grid" onSubmit={submitForm}>
            <h3>
              {editing
                ? l("Edit OpenList instance", "编辑 OpenList 实例")
                : l("Register OpenList instance", "接入 OpenList 实例")}
            </h3>
            <label>
              {t("name")}
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
                maxLength={100}
                placeholder="Home OpenList"
              />
            </label>
            <label>
              {l("API base URL (allowlisted)", "API 基础地址（白名单内）")}
              <input
                type="url"
                list="openlist-allowed-targets"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                required
                placeholder="http://127.0.0.1:5244"
              />
              {(overview.data?.allowed_targets.length ?? 0) > 0 && (
                <datalist id="openlist-allowed-targets">
                  {overview.data?.allowed_targets.map((url) => (
                    <option key={url} value={url} />
                  ))}
                </datalist>
              )}
            </label>
            <label>
              {l(
                "Custom WebDAV URL (optional, defaults to /dav)",
                "自定义 WebDAV 地址（可选，默认拼接 /dav）",
              )}
              <input
                type="url"
                value={webdavUrl}
                onChange={(e) => setWebdavUrl(e.target.value)}
                placeholder="https://files.example.com/dav"
              />
            </label>
            <label>
              {l("Authentication mode", "认证方式")}
              <select
                value={authMode}
                onChange={(e) =>
                  setAuthMode(e.target.value as "token" | "password")
                }
              >
                <option value="token">
                  {l("Permanent API token", "永久 API 令牌")}
                </option>
                <option value="password">
                  {l("Admin username & password", "管理员账号密码登录")}
                </option>
              </select>
            </label>
            <label>
              {l("Username (for password login / WebDAV hint)", "用户名")}
              <input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                maxLength={160}
                placeholder="admin"
              />
            </label>
            <label>
              {l(
                "Bind Password Manager entry (optional)",
                "绑定密码管理器条目",
              )}
              <select
                value={secretRef}
                onChange={(e) => setSecretRef(e.target.value)}
              >
                <option value="">
                  {l(
                    "Manual input or reuse for the same server and account",
                    "手动输入，或沿用同一服务器和账号的凭据",
                  )}
                </option>
                {(passwords.data?.entries ?? []).map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.application}
                    {entry.username ? ` (${entry.username})` : ""}
                  </option>
                ))}
              </select>
            </label>
            {!secretRef && (
              <label>
                {authMode === "token"
                  ? l("API token", "API 令牌")
                  : l("Admin password", "管理员密码")}
                <input
                  type="password"
                  autoComplete="new-password"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                />
              </label>
            )}
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={pollEnabled}
                onChange={(e) => setPollEnabled(e.target.checked)}
              />
              {l(
                "Enable background mount health polling & storage alerts",
                "开启后台挂载健康巡检与异常告警推送",
              )}
            </label>
            <div className="actions-row">
              <button
                type="submit"
                className="button primary compact"
                disabled={saveInstance.isPending}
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

        {instances.length === 0 ? (
          <p className="muted">
            {l(
              "No OpenList instances registered yet.",
              "尚未添加 OpenList 实例。",
            )}
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("name")}</th>
                  <th>{l("Endpoint", "地址")}</th>
                  <th>{t("status")}</th>
                  <th>{l("Mounts", "挂载健康")}</th>
                  <th>{t("checked")}</th>
                  <th>{t("actions")}</th>
                </tr>
              </thead>
              <tbody>
                {instances.map((item) => (
                  <tr
                    key={item.id}
                    style={
                      activeInstance?.id === item.id
                        ? { fontWeight: 600 }
                        : undefined
                    }
                  >
                    <td>
                      <button
                        type="button"
                        className="small-button"
                        onClick={() => {
                          setSelectedId(item.id);
                          setBrowsePath("/");
                          setLastCheck(null);
                        }}
                      >
                        {item.name}
                      </button>
                      {item.last_error && (
                        <div className="muted">{item.last_error}</div>
                      )}
                    </td>
                    <td>
                      <code>{item.base_url}</code>
                    </td>
                    <td>
                      <Badge
                        tone={
                          item.last_status === "ok"
                            ? "good"
                            : item.last_status === "degraded"
                              ? "warn"
                              : item.last_status === "offline"
                                ? "bad"
                                : "muted"
                        }
                      >
                        {item.last_status ?? l("Unchecked", "未巡检")}
                      </Badge>
                    </td>
                    <td>
                      {item.storage_healthy}/{item.storage_total}
                      {item.storage_unhealthy > 0 && (
                        <>
                          {" "}
                          <Badge tone="bad">
                            {item.storage_unhealthy} {l("unhealthy", "异常")}
                          </Badge>
                        </>
                      )}
                    </td>
                    <td>
                      {item.last_checked_at ? (
                        <Timestamp
                          value={new Date(
                            item.last_checked_at * 1000,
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
                        disabled={checkNow.isPending}
                        onClick={() => checkNow.mutate(item.id)}
                      >
                        {l("Check now", "立即巡检")}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        onClick={() => startEdit(item)}
                      >
                        {t("edit")}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        disabled={deleteInstance.isPending}
                        onClick={() => {
                          if (
                            window.confirm(
                              l(
                                "Remove this OpenList instance from Nexus?",
                                "确认从 Nexus 移除该 OpenList 实例？",
                              ),
                            )
                          ) {
                            deleteInstance.mutate(item.id);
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

      {activeInstance && (
        <>
          {lastCheck && lastCheck.instance.id === activeInstance.id && (
            <p className="muted" role="status">
              {lastCheck.reachable
                ? l(
                    `Checked ${activeInstance.name} in ${lastCheck.latency_ms ?? 0} ms · ${lastCheck.instance.storage_healthy}/${lastCheck.instance.storage_total} healthy · ${lastCheck.alerts_triggered} alert(s) dispatched.`,
                    `巡检完成（${lastCheck.latency_ms ?? 0} ms）· 健康挂载 ${lastCheck.instance.storage_healthy}/${lastCheck.instance.storage_total} · 触发告警 ${lastCheck.alerts_triggered} 条。`,
                  )
                : l(
                    `Could not reach ${activeInstance.name}: ${lastCheck.instance.last_error ?? "offline"}`,
                    `无法连接 ${activeInstance.name}：${lastCheck.instance.last_error ?? "离线"}`,
                  )}
            </p>
          )}

          <section className="panel editor">
            <div className="panel-head">
              <h2>
                {l("Storage mounts", "存储挂载健康")} · {activeInstance.name}
              </h2>
              <div className="actions-row">
                <button
                  type="button"
                  className="button compact"
                  disabled={
                    reloadStorages.isPending || !activeInstance.has_secret
                  }
                  onClick={() => reloadStorages.mutate(activeInstance.id)}
                >
                  {l("Reload all", "重载全部挂载")}
                </button>
                <button
                  type="button"
                  className="button compact"
                  disabled={
                    exportConfig.isPending || !activeInstance.has_secret
                  }
                  onClick={() => exportConfig.mutate(activeInstance.id)}
                >
                  {l("Export sanitized config", "导出脱敏配置 JSON")}
                </button>
              </div>
            </div>
            {storages.isError && <ErrorBanner error={storages.error} />}
            {!activeInstance.has_secret ? (
              <p className="muted">
                {l(
                  "Add an API token or admin password to inspect storages and tasks.",
                  "请先配置 API 令牌或管理员密码以查看挂载和任务。",
                )}
              </p>
            ) : storages.isPending ? (
              <p className="muted">{t("loading")}</p>
            ) : (storages.data?.length ?? 0) === 0 ? (
              <p className="muted">
                {l(
                  "No storages configured on this OpenList instance.",
                  "该实例暂无已配置的存储挂载。",
                )}
              </p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{l("Mount path", "挂载路径")}</th>
                      <th>{l("Driver", "驱动")}</th>
                      <th>{t("status")}</th>
                      <th>{l("Remark", "备注")}</th>
                      <th>{t("actions")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(storages.data ?? []).map((s) => (
                      <tr key={s.id}>
                        <td>
                          <code>{s.mount_path}</code>
                        </td>
                        <td>{s.driver}</td>
                        <td>
                          <Badge
                            tone={
                              s.disabled ? "muted" : s.healthy ? "good" : "bad"
                            }
                          >
                            {s.disabled ? l("disabled", "已禁用") : s.status}
                          </Badge>
                        </td>
                        <td>{s.remark || "—"}</td>
                        <td className="actions-cell">
                          <button
                            type="button"
                            className="button compact"
                            disabled={toggleStorage.isPending}
                            onClick={() =>
                              toggleStorage.mutate({
                                instanceId: activeInstance.id,
                                storageId: s.id,
                                enable: s.disabled,
                              })
                            }
                          >
                            {s.disabled
                              ? l("Enable", "启用")
                              : l("Disable", "禁用")}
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
              <h2>{l("Background tasks", "后台任务队列")}</h2>
              <div className="actions-row">
                {TASK_KINDS.map((kind) => (
                  <button
                    key={kind}
                    type="button"
                    className={
                      taskKind === kind
                        ? "button compact primary"
                        : "button compact"
                    }
                    onClick={() => setTaskKind(kind)}
                  >
                    {taskKindLabel(kind)}
                  </button>
                ))}
                <button
                  type="button"
                  className="button compact"
                  disabled={
                    clearDoneTasks.isPending || !activeInstance.has_secret
                  }
                  onClick={() =>
                    clearDoneTasks.mutate({
                      instanceId: activeInstance.id,
                      kind: taskKind,
                    })
                  }
                >
                  {l("Clear finished", "清理已完成")}
                </button>
              </div>
            </div>
            {tasks.isError && <ErrorBanner error={tasks.error} />}
            {tasks.isPending ? (
              <p className="muted">{t("loading")}</p>
            ) : (tasks.data?.length ?? 0) === 0 ? (
              <p className="muted">
                {l("No tasks in this queue.", "当前队列暂无任务。")}
              </p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{t("name")}</th>
                      <th>{t("status")}</th>
                      <th>{l("Progress", "进度")}</th>
                      <th>{t("actions")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(tasks.data ?? []).map((task) => (
                      <tr key={`${task.kind}-${task.id}`}>
                        <td>
                          <strong>{task.name}</strong>
                          {task.error && (
                            <div className="muted">{task.error}</div>
                          )}
                        </td>
                        <td>
                          <Badge
                            tone={
                              task.error ||
                              task.state === "failed" ||
                              task.state === "errored"
                                ? "bad"
                                : task.done
                                  ? "good"
                                  : "warn"
                            }
                          >
                            {task.state}
                          </Badge>
                        </td>
                        <td>{Math.round(task.progress)}%</td>
                        <td className="actions-cell">
                          {!task.done && (
                            <button
                              type="button"
                              className="button compact"
                              disabled={taskAction.isPending}
                              onClick={() =>
                                taskAction.mutate({
                                  instanceId: activeInstance.id,
                                  kind: task.kind,
                                  taskId: task.id,
                                  action: "cancel",
                                })
                              }
                            >
                              {l("Cancel", "取消")}
                            </button>
                          )}
                          {(task.error ||
                            task.state === "failed" ||
                            task.state === "errored") && (
                            <button
                              type="button"
                              className="button compact primary"
                              disabled={taskAction.isPending}
                              onClick={() =>
                                taskAction.mutate({
                                  instanceId: activeInstance.id,
                                  kind: task.kind,
                                  taskId: task.id,
                                  action: "retry",
                                })
                              }
                            >
                              {l("Retry", "重试")}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {webdav.data && (
            <section className="panel editor">
              <div className="panel-head">
                <h2>{l("WebDAV quick-connect", "WebDAV 快捷接入")}</h2>
                <button
                  type="button"
                  className="button compact"
                  onClick={() => copyText("url", webdav.data.webdav_url)}
                >
                  {copiedClient === "url"
                    ? l("Copied URL", "已复制地址")
                    : l("Copy WebDAV URL", "复制 WebDAV 地址")}
                </button>
              </div>
              <p className="muted">
                <code>{webdav.data.webdav_url}</code> · {t("username")}:{" "}
                <code>{webdav.data.username_hint}</code>
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{l("Client", "客户端")}</th>
                      <th>{l("Configuration", "接入方式")}</th>
                      <th>{t("actions")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {webdav.data.guides.map((guide) => (
                      <tr key={guide.client}>
                        <td>
                          <strong>{guide.client}</strong>
                        </td>
                        <td>
                          <code>{guide.instructions}</code>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="button compact"
                            onClick={() =>
                              copyText(guide.client, guide.instructions)
                            }
                          >
                            {copiedClient === guide.client
                              ? l("Copied", "已复制")
                              : l("Copy", "复制")}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {activeInstance.has_secret && (
            <section className="panel editor">
              <div className="panel-head">
                <h2>
                  {l("Read-only file browser", "只读文件浏览")} ·{" "}
                  <code>{browsePath}</code>
                </h2>
                <div className="actions-row">
                  {browsePath !== "/" && (
                    <button
                      type="button"
                      className="button compact"
                      onClick={() => setBrowsePath(parentPath)}
                    >
                      {l("Up", "返回上级")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="button compact"
                    onClick={() => void files.refetch()}
                  >
                    {t("refresh")}
                  </button>
                </div>
              </div>
              {files.isError && <ErrorBanner error={files.error} />}
              {files.isPending ? (
                <p className="muted">{t("loading")}</p>
              ) : (files.data?.length ?? 0) === 0 ? (
                <p className="muted">
                  {l("Directory is empty.", "目录为空。")}
                </p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>{t("name")}</th>
                        <th>{l("Type", "类型")}</th>
                        <th>{t("ollamaDiskSize")}</th>
                        <th>{t("time")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(files.data ?? []).map((entry) => (
                        <tr key={entry.name}>
                          <td>
                            {entry.is_dir ? (
                              <button
                                type="button"
                                className="small-button"
                                onClick={() =>
                                  setBrowsePath(
                                    browsePath === "/"
                                      ? `/${entry.name}`
                                      : `${browsePath}/${entry.name}`,
                                  )
                                }
                              >
                                📁 {entry.name}
                              </button>
                            ) : (
                              <span>{entry.name}</span>
                            )}
                          </td>
                          <td>
                            {entry.is_dir
                              ? l("Folder", "目录")
                              : l("File", "文件")}
                          </td>
                          <td>{entry.is_dir ? "—" : formatSize(entry.size)}</td>
                          <td>{entry.modified ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
