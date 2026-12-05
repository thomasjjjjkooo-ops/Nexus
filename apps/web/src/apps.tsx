import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { api } from "./api";
import type {
  AppInput,
  ContainerList,
  ContainerStats,
  LogOutput,
  Operation,
  RegisteredApp,
  ServiceStatus,
} from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

const logCopy = {
  en: {
    liveFollow: "Live follow (SSE)",
    streaming: "Streaming…",
    stopStream: "Stop stream",
    filterLogs: "Filter logs by keyword",
    downloadLog: "Download .log",
    refresh: "Refresh",
    matches: "matching lines",
    statsCpu: "CPU",
    statsMem: "Mem",
    statsNet: "Net",
  },
  "zh-CN": {
    liveFollow: "实时跟踪 (SSE)",
    streaming: "实时接收中…",
    stopStream: "停止跟踪",
    filterLogs: "按关键词过滤日志",
    downloadLog: "下载 .log",
    refresh: "刷新",
    matches: "条匹配行",
    statsCpu: "CPU",
    statsMem: "内存",
    statsNet: "网络",
  },
};

const lc = (key: keyof (typeof logCopy)["en"]) =>
  (language === "zh-CN" ? logCopy["zh-CN"] : logCopy.en)[key];

function formatCompactBytes(bytes?: number | null): string {
  if (bytes == null) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function highlightLine(line: string, query: string) {
  if (!query) return line;
  const lower = line.toLowerCase();
  const needle = query.toLowerCase();
  const parts: Array<string | { match: string; key: number }> = [];
  let cursor = 0;
  let pos = lower.indexOf(needle, cursor);
  let idx = 0;
  while (pos !== -1) {
    if (pos > cursor) parts.push(line.slice(cursor, pos));
    parts.push({ match: line.slice(pos, pos + needle.length), key: idx++ });
    cursor = pos + needle.length;
    pos = lower.indexOf(needle, cursor);
  }
  if (cursor < line.length) parts.push(line.slice(cursor));
  return parts.map((item) =>
    typeof item === "string" ? item : <mark key={item.key}>{item.match}</mark>,
  );
}

function downloadLogText(filename: string, text: string) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function ContainerStatsSummary({ appId }: { appId: string }) {
  const stats = useQuery({
    queryKey: ["app-stats", appId],
    queryFn: ({ signal }) =>
      api<ContainerStats>("/apps/" + appId + "/stats", { signal }),
    refetchInterval: 10000,
    retry: false,
  });
  const data = stats.data;
  if (!data || (data.cpu_percent == null && data.memory_used == null)) {
    return null;
  }
  return (
    <small className="muted" style={{ display: "block", marginTop: "0.2rem" }}>
      {data.cpu_percent != null && `${lc("statsCpu")} ${data.cpu_percent}%`}
      {data.cpu_percent != null && data.memory_used != null && " · "}
      {data.memory_used != null &&
        `${lc("statsMem")} ${formatCompactBytes(data.memory_used)}${
          data.memory_limit ? ` / ${formatCompactBytes(data.memory_limit)}` : ""
        }`}
      {data.network_rx_bytes != null &&
        data.network_tx_bytes != null &&
        ` · ${lc("statsNet")} ↓${formatCompactBytes(data.network_rx_bytes)} ↑${formatCompactBytes(data.network_tx_bytes)}`}
    </small>
  );
}

function LogViewerPanel({
  app,
  onClose,
}: {
  app: RegisteredApp;
  onClose: () => void;
}) {
  const [live, setLive] = useState(false);
  const [filter, setFilter] = useState("");
  const [streamLines, setStreamLines] = useState<string[]>([]);
  const [streamError, setStreamError] = useState<string | null>(null);

  const logs = useQuery({
    queryKey: ["app-logs", app.id],
    queryFn: ({ signal }) =>
      api<LogOutput>("/apps/" + app.id + "/logs", { signal }),
    enabled: !live,
    gcTime: 0,
  });

  useEffect(() => {
    if (!live) return;
    const source = new EventSource(
      `/api/v1/apps/${app.id}/logs/stream?tail=100&duration=120`,
      { withCredentials: true },
    );
    source.addEventListener("log", (event) => {
      try {
        const parsed = JSON.parse((event as MessageEvent).data) as {
          line?: string;
        };
        if (typeof parsed.line === "string") {
          setStreamLines((prev) => {
            const next = [...prev, parsed.line as string];
            return next.length > 2000 ? next.slice(next.length - 2000) : next;
          });
        }
      } catch {
        /* ignore malformed frame */
      }
    });
    source.addEventListener("end", () => {
      source.close();
      setLive(false);
    });
    source.addEventListener("error", (event) => {
      const data = (event as MessageEvent).data;
      if (typeof data === "string") {
        try {
          const parsed = JSON.parse(data) as { message?: string };
          if (parsed.message) setStreamError(parsed.message);
        } catch {
          /* ignore */
        }
      }
      source.close();
      setLive(false);
    });
    return () => {
      source.close();
    };
  }, [live, app.id]);

  const rawText = live ? streamLines.join("\n") : (logs.data?.text ?? "");
  const allLines = rawText ? rawText.split(/\r?\n/) : [];
  const trimmed = filter.trim();
  const visibleLines = trimmed
    ? allLines.filter((line) =>
        line.toLowerCase().includes(trimmed.toLowerCase()),
      )
    : allLines;

  return (
    <section className="panel log-panel" aria-labelledby="log-title">
      <div className="panel-header">
        <h2 id="log-title">
          {t("logs")} · {app.name}
          {live && (
            <>
              {" "}
              <Badge tone="good">{lc("streaming")}</Badge>
            </>
          )}
        </h2>
        <div className="row-actions">
          <button
            type="button"
            className="small-button"
            onClick={() => {
              if (live) {
                setLive(false);
              } else {
                setStreamLines([]);
                setStreamError(null);
                setLive(true);
              }
            }}
          >
            {live ? lc("stopStream") : lc("liveFollow")}
          </button>
          {!live && (
            <button
              type="button"
              className="small-button"
              onClick={() => void logs.refetch()}
            >
              {lc("refresh")}
            </button>
          )}
          <button
            type="button"
            className="small-button"
            disabled={!rawText}
            onClick={() =>
              downloadLogText(
                `${app.name.replace(/[^a-zA-Z0-9._-]+/g, "_")}.log`,
                rawText,
              )
            }
          >
            {lc("downloadLog")}
          </button>
          <button type="button" className="button" onClick={onClose}>
            {t("close")}
          </button>
        </div>
      </div>
      <div className="row-actions" style={{ marginBottom: "0.6rem" }}>
        <input
          type="search"
          aria-label={lc("filterLogs")}
          placeholder={lc("filterLogs")}
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
        {trimmed && (
          <small className="muted">
            {visibleLines.length} {lc("matches")}
          </small>
        )}
      </div>
      {!live && logs.isPending && <p>{t("loading")}</p>}
      {!live && logs.isError && <ErrorBanner error={logs.error} />}
      {streamError && (
        <p className="error-banner" role="alert">
          {streamError}
        </p>
      )}
      {(live || logs.data) && (
        <pre>
          {visibleLines.length === 0
            ? t("noLogs")
            : visibleLines.map((line, index) => (
                <span key={index}>
                  {highlightLine(line, trimmed)}
                  {index < visibleLines.length - 1 ? "\n" : ""}
                </span>
              ))}
        </pre>
      )}
      {!live && logs.data?.truncated && (
        <p className="muted">{t("logsTruncated")}</p>
      )}
    </section>
  );
}

export type StatusQueries = ReadonlyArray<{
  data?: ServiceStatus;
  isPending: boolean;
}>;

function AppEditor({
  app,
  onClose,
}: {
  app?: RegisteredApp;
  onClose: () => void;
}) {
  const [kind, setKind] = useState<AppInput["kind"]>(app?.kind ?? "external");
  const [containerId, setContainerId] = useState(app?.container_id ?? "");
  const client = useQueryClient();
  const containers = useQuery({
    queryKey: ["docker-containers"],
    queryFn: ({ signal }) =>
      api<ContainerList>("/apps/docker/containers", { signal }),
    enabled: kind === "docker",
  });
  const save = useMutation({
    mutationFn: (body: AppInput) =>
      api<RegisteredApp>(app ? "/apps/" + app.id : "/apps", {
        method: app ? "PUT" : "POST",
        body,
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["apps"] });
      if (app)
        void client.invalidateQueries({ queryKey: ["app-status", app.id] });
      onClose();
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    save.mutate({
      name: String(values.get("name")),
      kind,
      ui_url: String(values.get("ui_url")),
      health_url: String(values.get("health_url")) || null,
      container_id: kind === "docker" ? containerId : null,
    });
  }

  return (
    <section className="panel editor" aria-labelledby="editor-title">
      <h2 id="editor-title">{t(app ? "editApp" : "register")}</h2>
      <form onSubmit={submit}>
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              defaultValue={app?.name}
              autoFocus
              required
              maxLength={100}
            />
          </label>
          <label>
            {t("type")}
            <select
              value={kind}
              onChange={(event) =>
                setKind(event.target.value === "docker" ? "docker" : "external")
              }
            >
              <option value="external">{t("external")}</option>
              <option value="docker">{t("docker")}</option>
            </select>
          </label>
          <label>
            {t("webUi")}
            <input
              name="ui_url"
              type="url"
              defaultValue={app?.ui_url}
              required
              maxLength={2048}
              placeholder="http://127.0.0.1:8080/"
            />
          </label>
          <label>
            {t("probeUrl")} <span className="muted">· {t("optional")}</span>
            <input
              name="health_url"
              type="url"
              defaultValue={app?.health_url ?? ""}
              maxLength={2048}
              aria-describedby="probe-hint"
            />
            <small id="probe-hint" className="muted">
              {t("probeHint")}
            </small>
          </label>
          {kind === "docker" && (
            <label>
              {t("container")}
              <select
                value={containerId}
                onChange={(event) => setContainerId(event.target.value)}
                required
              >
                <option value="">{t("choose")}</option>
                {app?.container_id &&
                  !containers.data?.containers.some(
                    (item) => item.id === app.container_id,
                  ) && (
                    <option value={app.container_id}>
                      {app.container_id.slice(0, 12)}
                    </option>
                  )}
                {containers.data?.containers.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} · {item.id.slice(0, 12)}
                  </option>
                ))}
              </select>
              {containers.isPending && <small>{t("loading")}</small>}
              {containers.data && !containers.data.enabled && (
                <small>{t("dockerDisabled")}</small>
              )}
              {containers.data?.enabled &&
                containers.data.containers.length === 0 && (
                  <small>{t("noContainers")}</small>
                )}
            </label>
          )}
        </div>
        {kind === "docker" && containers.isError && (
          <ErrorBanner error={containers.error} />
        )}
        {save.isError && <ErrorBanner error={save.error} />}
        <div className="button-row">
          <button
            type="submit"
            className="button primary"
            disabled={save.isPending || (kind === "docker" && !containerId)}
          >
            {t(save.isPending ? "fetching" : "save")}
          </button>
          <button type="button" className="button" onClick={onClose}>
            {t("cancel")}
          </button>
        </div>
      </form>
    </section>
  );
}

function RuntimeStatus({
  status,
  pending,
}: {
  status?: ServiceStatus;
  pending: boolean;
}) {
  const state = status?.state ?? "unknown";
  const health = status?.health ?? "unknown";
  const reachable = state === "online" || state === "running";
  const offline = state === "missing" || state === "offline";
  return (
    <div className="status-pair">
      <Badge tone={reachable ? "good" : offline ? "bad" : "muted"}>
        {t(pending ? "checking" : state)}
      </Badge>
      {health !== "unknown" && (
        <Badge
          tone={
            health === "healthy"
              ? "good"
              : health === "starting"
                ? "warn"
                : "bad"
          }
        >
          {t(health)}
        </Badge>
      )}
    </div>
  );
}

export function ApplicationTable({
  apps,
  statuses,
  editable,
  operable,
}: {
  apps: RegisteredApp[];
  statuses: StatusQueries;
  editable: boolean;
  operable: boolean;
}) {
  const [editor, setEditor] = useState<RegisteredApp | "new" | null>(null);
  const [logApp, setLogApp] = useState<RegisteredApp | null>(null);
  const client = useQueryClient();
  const change = useMutation({
    mutationFn: ({
      app,
      action,
    }: {
      app: RegisteredApp;
      action: Operation | "remove";
    }) =>
      action === "remove"
        ? api<void>("/apps/" + app.id, { method: "DELETE" })
        : api<void>("/apps/" + app.id + "/" + action, { method: "POST" }),
    onSuccess: (_, { app, action }) => {
      if (action === "remove") {
        if (logApp?.id === app.id) setLogApp(null);
        void client.invalidateQueries({ queryKey: ["apps"] });
      }
      void client.invalidateQueries({ queryKey: ["app-status", app.id] });
      void client.invalidateQueries({ queryKey: ["app-logs", app.id] });
    },
  });

  return (
    <>
      <section className="panel" aria-labelledby="application-table-title">
        <div className={editable ? "panel-header app-toolbar" : "panel-header"}>
          <h2
            id="application-table-title"
            className={editable ? "sr-only" : undefined}
          >
            {t("applications")}
          </h2>
          {editable && (
            <button
              type="button"
              className="button primary"
              onClick={() => setEditor("new")}
            >
              {t("register")}
            </button>
          )}
        </div>
        {change.isError && <ErrorBanner error={change.error} />}
        {apps.length === 0 ? (
          <p className="empty">{t("noApps")}</p>
        ) : (
          <div className="table-scroll">
            <table className="applications-table" role="table">
              <thead role="rowgroup">
                <tr role="row">
                  <th scope="col">{t("name")}</th>
                  <th scope="col">{t("status")}</th>
                  <th scope="col">{t("checked")}</th>
                  <th scope="col">{t("actions")}</th>
                </tr>
              </thead>
              <tbody role="rowgroup">
                {apps.map((app, index) => {
                  const query = statuses[index];
                  const status = query?.data;
                  return (
                    <tr key={app.id} role="row">
                      <th scope="row" role="rowheader">
                        <span>{app.name}</span>
                        <small>{t(app.kind)}</small>
                      </th>
                      <td role="cell">
                        <RuntimeStatus
                          status={status}
                          pending={query?.isPending ?? true}
                        />
                        {app.kind === "docker" &&
                          status?.state === "running" && (
                            <ContainerStatsSummary appId={app.id} />
                          )}
                      </td>
                      <td className="muted" role="cell">
                        <span className="mobile-check-label">
                          {t("checked")}{" "}
                        </span>
                        {status ? <Timestamp value={status.checked_at} /> : "—"}
                      </td>
                      <td role="cell">
                        <div className="row-actions">
                          {app.web_ui !== false && (
                            <a
                              className="small-button"
                              href={app.ui_url}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              {t("open")}
                            </a>
                          )}
                          {operable &&
                            status?.capabilities
                              ?.filter(
                                (capability) =>
                                  editable || capability !== "logs",
                              )
                              .map((capability) =>
                                capability === "logs" ? (
                                  <button
                                    key={capability}
                                    type="button"
                                    className="small-button"
                                    onClick={() => setLogApp(app)}
                                  >
                                    {t(capability)}
                                  </button>
                                ) : (
                                  <button
                                    key={capability}
                                    type="button"
                                    className="small-button"
                                    disabled={change.isPending}
                                    onClick={() =>
                                      change.mutate({ app, action: capability })
                                    }
                                  >
                                    {t(capability)}
                                  </button>
                                ),
                              )}
                          {editable && !app.deployment_managed && (
                            <button
                              type="button"
                              className="small-button"
                              onClick={() => setEditor(app)}
                            >
                              {t("edit")}
                            </button>
                          )}
                          {editable && !app.deployment_managed && (
                            <button
                              type="button"
                              className="small-button muted"
                              disabled={change.isPending}
                              onClick={() => {
                                if (window.confirm(t("confirmRemove")))
                                  change.mutate({ app, action: "remove" });
                              }}
                            >
                              {t("remove")}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {editor && (
        <AppEditor
          key={editor === "new" ? "new" : editor.id}
          app={editor === "new" ? undefined : editor}
          onClose={() => setEditor(null)}
        />
      )}
      {logApp && (
        <LogViewerPanel
          key={logApp.id}
          app={logApp}
          onClose={() => setLogApp(null)}
        />
      )}
    </>
  );
}
