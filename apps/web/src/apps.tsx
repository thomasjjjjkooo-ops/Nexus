import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import { api } from "./api";
import type {
  AppInput,
  ContainerList,
  LogOutput,
  Operation,
  RegisteredApp,
  ServiceStatus,
} from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { t } from "./copy";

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
  const logs = useQuery({
    queryKey: ["app-logs", logApp?.id],
    queryFn: ({ signal }) =>
      api<LogOutput>("/apps/" + logApp?.id + "/logs", { signal }),
    enabled: logApp !== null,
    gcTime: 0,
  });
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
        <section className="panel log-panel" aria-labelledby="log-title">
          <div className="panel-header">
            <h2 id="log-title">
              {t("logs")} · {logApp.name}
            </h2>
            <button
              type="button"
              className="button"
              onClick={() => setLogApp(null)}
            >
              {t("close")}
            </button>
          </div>
          {logs.isPending && <p>{t("loading")}</p>}
          {logs.isError && <ErrorBanner error={logs.error} />}
          {logs.data && <pre>{logs.data.text || t("noLogs")}</pre>}
          {logs.data?.truncated && (
            <p className="muted">{t("logsTruncated")}</p>
          )}
        </section>
      )}
    </>
  );
}
