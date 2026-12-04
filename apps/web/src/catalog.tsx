import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Types = components["schemas"];
type Template = Types["CatalogTemplate"];
type DeployInput = Types["DeployInput"];
type Deployment = Types["DeploymentStatus"];
type Operation = Types["OperationStatus"];
type Preview = Types["Preflight"];

const english = {
  storage: "Storage",
  ai: "AI services",
  development: "Development",
  network: "Network",
  configure: "Configure",
  details: "Deployment plan",
  version: "Version",
  image: "Image",
  download: "Image download",
  ports: "Host ports",
  volumes: "Persistent volumes",
  environment: "Environment",
  resources: "Minimum resources",
  permissions: "Permissions",
  standard:
    "Standard Docker container. Local loopback ports and owned named volumes.",
  gpu: "NVIDIA runtime required",
  noGpu: "CPU profile",
  localOnly: "Published on 127.0.0.1.",
  notes: "Upstream setup",
  source: "Upstream",
  imageSource: "Image publisher",
  architectures: "Architectures",
  preview: "Check and preview",
  deploy: "Deploy",
  update: "Update",
  restore: "Restore",
  remove: "Remove",
  noDeployments: "No catalog deployments yet.",
  noTemplates: "No application templates available.",
  open: "Open application",
  noVolumes: "None",
  none: "None",
  dockerError: "Operation failed",
  queued: "Queued",
  preflight: "Checking Docker and ports",
  pulling: "Pulling the pinned image",
  preparing_data: "Preparing volumes",
  copying_data: "Copying persistent data",
  starting: "Starting and checking the application",
  switching: "Switching to the new version",
  rolling_back: "Restoring the previous version",
  stopping: "Stopping the deployment",
  removing_data: "Applying the data choice",
  done: "Completed",
  failed: "Failed",
  deploying: "Deploying",
  active: "Installed",
  updating: "Updating",
  removing: "Removing",
  retained: "Data retained",
  removed: "Removed",
  keep: "Remove the application and keep its data",
  erase: "Remove the application and permanently delete its data",
  typeName: "Type the application name to confirm deletion",
  chooseVersion: "Choose a pinned version",
  noOtherVersion: "This template has one pinned version.",
  updateCopy:
    "Nexus stops the current version briefly and verifies the new version on a copy of its data.",
  compose: "Compose configuration",
  dataCopies: "Owned data volumes",
};
const chinese: Record<keyof typeof english, string> = {
  storage: "存储",
  ai: "AI 服务",
  development: "开发",
  network: "网络",
  configure: "配置",
  details: "部署计划",
  version: "版本",
  image: "镜像",
  download: "镜像下载大小",
  ports: "宿主机端口",
  volumes: "持久化数据卷",
  environment: "环境变量",
  resources: "最低资源",
  permissions: "权限",
  standard: "使用标准 Docker 容器权限、本地回环端口和实例自有的命名卷。",
  gpu: "需要 NVIDIA 容器运行时",
  noGpu: "CPU 配置",
  localOnly: "发布到 127.0.0.1。",
  notes: "上游配置说明",
  source: "上游文档",
  imageSource: "镜像发布方",
  architectures: "架构",
  preview: "检查并预览",
  deploy: "部署",
  update: "更新",
  restore: "恢复",
  remove: "移除",
  noDeployments: "暂无目录部署。",
  noTemplates: "暂无应用模板。",
  open: "打开应用",
  noVolumes: "无",
  none: "无",
  dockerError: "操作失败",
  queued: "排队中",
  preflight: "检查 Docker 和端口",
  pulling: "拉取固定版本镜像",
  preparing_data: "准备数据卷",
  copying_data: "复制持久化数据",
  starting: "启动并检查应用",
  switching: "切换到新版本",
  rolling_back: "恢复上一版本",
  stopping: "停止部署",
  removing_data: "应用数据保留选项",
  done: "已完成",
  failed: "失败",
  deploying: "部署中",
  active: "已部署",
  updating: "更新中",
  removing: "移除中",
  retained: "数据已保留",
  removed: "已移除",
  keep: "移除应用并保留数据",
  erase: "移除应用并永久删除数据",
  typeName: "输入应用名称以确认删除数据",
  chooseVersion: "选择固定版本",
  noOtherVersion: "该模板只有一个固定版本。",
  updateCopy: "Nexus 会短暂停止当前版本，并在数据副本上验证新版本。",
  compose: "Compose 配置",
  dataCopies: "实例自有数据卷",
};

function c(key: keyof typeof english) {
  return (language === "zh-CN" ? chinese : english)[key];
}
function phase(value: string) {
  return Object.hasOwn(english, value)
    ? c(value as keyof typeof english)
    : value;
}
function mib(bytes: number) {
  return (
    new Intl.NumberFormat(language, { maximumFractionDigits: 1 }).format(
      bytes / 1024 ** 2,
    ) + " MiB"
  );
}

function useTemplates() {
  return useQuery({
    queryKey: ["catalog-templates"],
    queryFn: ({ signal }) => api<Template[]>("/catalog/templates", { signal }),
  });
}

function TemplateForm({
  template,
  onClose,
  onQueued,
}: {
  template: Template;
  onClose: () => void;
  onQueued: () => void;
}) {
  const client = useQueryClient();
  const [version, setVersion] = useState(template.versions[0].version);
  const selectedVersion =
    template.versions.find((entry) => entry.version === version) ??
    template.versions[0];
  const preview = useMutation({
    mutationFn: async (payload: DeployInput) => ({
      inputs: payload,
      result: await api<Preview>("/catalog/preview", {
        method: "POST",
        body: payload,
      }),
    }),
  });
  const deploy = useMutation({
    mutationFn: (payload: DeployInput) =>
      api<Operation>("/catalog/deployments", {
        method: "POST",
        body: { ...payload, confirm: true },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["deployments"] });
      onQueued();
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    preview.mutate({
      template_id: template.id,
      version,
      name: String(form.get("name")),
      ports: Object.fromEntries(
        template.ports.map((port) => [
          port.key,
          Number(form.get("port-" + port.key)),
        ]),
      ),
      environment: Object.fromEntries(
        (template.environment ?? []).map((item) => [
          item.key,
          String(form.get(item.key)),
        ]),
      ),
    });
  }
  const checks = preview.data?.result;
  return (
    <section className="panel editor" aria-labelledby="template-form-title">
      <h2 id="template-form-title">
        {c("configure")} · {template.name}
      </h2>
      <form onSubmit={submit} onChange={() => preview.reset()}>
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              defaultValue={template.name}
              maxLength={100}
              required
              autoFocus
            />
          </label>
          <label>
            {c("version")}
            <select
              aria-label={c("version")}
              value={version}
              onChange={(event) => setVersion(event.target.value)}
            >
              {template.versions.map((entry) => (
                <option key={entry.version}>{entry.version}</option>
              ))}
            </select>
          </label>
          {template.ports.map((port) => (
            <label key={port.key}>
              {c("ports")} · {port.key} ({port.container}/tcp)
              <input
                name={"port-" + port.key}
                type="number"
                min={1}
                max={65535}
                defaultValue={port.default}
                required
              />
              <small className="muted">{c("localOnly")}</small>
            </label>
          ))}
          {(template.environment ?? []).map((item) => (
            <label key={item.key}>
              {item.key}
              <select name={item.key} defaultValue={item.default}>
                {item.options.map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <dl className="catalog-facts">
          <div>
            <dt>{c("image")}</dt>
            <dd>
              <code>{selectedVersion.image}</code>
            </dd>
          </div>
          <div>
            <dt>{c("download")}</dt>
            <dd>
              {Object.entries(selectedVersion.download_bytes)
                .map(([arch, bytes]) => arch + " " + mib(bytes))
                .join(" · ")}
            </dd>
          </div>
          <div>
            <dt>{c("resources")}</dt>
            <dd>
              {template.requirements.cpu_cores} CPU ·{" "}
              {template.requirements.memory_mib} MiB ·{" "}
              {c(template.requirements.gpu ? "gpu" : "noGpu")}
            </dd>
          </div>
          <div>
            <dt>{c("volumes")}</dt>
            <dd>
              {template.volumes
                .map((volume) =>
                  volume.owner
                    ? volume.path + " (" + volume.owner + ")"
                    : volume.path,
                )
                .join(" · ") || c("noVolumes")}
            </dd>
          </div>
          <div>
            <dt>{c("permissions")}</dt>
            <dd>{c("standard")}</dd>
          </div>
        </dl>
        {preview.isError && <ErrorBanner error={preview.error} />}
        <div className="button-row">
          <button
            className="button"
            type="submit"
            disabled={preview.isPending || deploy.isPending}
          >
            {preview.isPending ? t("fetching") : c("preview")}
          </button>
          <button
            className="button"
            type="button"
            onClick={onClose}
            disabled={deploy.isPending}
          >
            {t("cancel")}
          </button>
        </div>
      </form>
      {checks && (
        <div className="deployment-checks">
          <h3>{c("details")}</h3>
          {checks.blockers.length > 0 && (
            <ul className="error-banner" role="alert">
              {checks.blockers.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          )}
          <pre>{checks.plan.compose_yaml}</pre>
          {deploy.isError && <ErrorBanner error={deploy.error} />}
          <button
            className="button primary"
            type="button"
            disabled={checks.blockers.length > 0 || deploy.isPending}
            onClick={() => {
              if (preview.data) deploy.mutate(preview.data.inputs);
            }}
          >
            {deploy.isPending ? t("fetching") : c("deploy")}
          </button>
        </div>
      )}
    </section>
  );
}

export function Catalog({ onQueued }: { onQueued: () => void }) {
  const [selected, setSelected] = useState<Template | null>(null);
  const templates = useTemplates();
  if (templates.isPending) return <p role="status">{t("loading")}</p>;
  if (templates.isError) return <ErrorBanner error={templates.error} />;
  return (
    <>
      {selected && (
        <TemplateForm
          key={selected.id}
          template={selected}
          onClose={() => setSelected(null)}
          onQueued={onQueued}
        />
      )}
      <div className="catalog-grid">
        {templates.data.map((template) => (
          <article className="panel catalog-card" key={template.id}>
            <span className="muted">{c(template.category)}</span>
            <h2>{template.name}</h2>
            <p>
              {template.versions[0].version} ·{" "}
              {Object.keys(template.versions[0].download_bytes).join(" / ")}
            </p>
            <div className="catalog-links">
              <a
                href={template.source}
                target="_blank"
                rel="noopener noreferrer"
              >
                {c("source")}
              </a>
              {template.image_source && (
                <a
                  href={template.image_source}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {c("imageSource")}
                </a>
              )}
              {template.documented_setup &&
                template.documented_setup !== template.source && (
                  <a
                    href={template.documented_setup}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {c("notes")}
                  </a>
                )}
            </div>
            <button
              type="button"
              className="button"
              onClick={() => setSelected(template)}
            >
              {c("configure")}
            </button>
          </article>
        ))}
      </div>
      {templates.data.length === 0 && <p>{c("noTemplates")}</p>}
    </>
  );
}

type Action = "update" | "remove" | "restore";
function DeploymentControls({
  row,
  versions,
}: {
  row: Deployment;
  versions: string[];
}) {
  const [mode, setMode] = useState<Action | null>(null);
  const [choice, setChoice] = useState<"keep" | "erase" | null>(null);
  const [confirmation, setConfirmation] = useState("");
  const [version, setVersion] = useState("");
  const client = useQueryClient();
  const action = useMutation({
    mutationFn: ({
      kind,
      body,
    }: {
      kind: Action;
      body: Record<string, string | boolean>;
    }) =>
      api<Operation>("/catalog/deployments/" + row.id + "/" + kind, {
        method: "POST",
        body: { ...body, confirm: true },
      }),
    onSuccess: () => {
      setMode(null);
      void client.invalidateQueries({ queryKey: ["deployments"] });
    },
  });
  const busy =
    row.operation.state === "queued" || row.operation.state === "running";
  if (busy) return null;
  return (
    <>
      <div className="button-row">
        {row.state === "active" && versions.length > 0 && (
          <button className="button" onClick={() => setMode("update")}>
            {c("update")}
          </button>
        )}
        {(row.state === "retained" || row.state === "failed") && (
          <button
            className="button"
            disabled={action.isPending}
            onClick={() => action.mutate({ kind: "restore", body: {} })}
          >
            {c("restore")}
          </button>
        )}
        <button
          className="button"
          onClick={() => {
            setChoice(null);
            setConfirmation("");
            setMode("remove");
          }}
        >
          {c("remove")}
        </button>
      </div>
      {mode === "update" && (
        <form
          className="deployment-action"
          onSubmit={(event) => {
            event.preventDefault();
            action.mutate({ kind: "update", body: { version } });
          }}
        >
          <p>{c("updateCopy")}</p>
          <label>
            {c("version")}
            <select
              aria-label={c("version")}
              value={version}
              onChange={(event) => setVersion(event.target.value)}
              required
            >
              <option value="">{c("chooseVersion")}</option>
              {versions.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <div className="button-row">
            <button
              className="button primary"
              disabled={!version || action.isPending}
            >
              {c("update")}
            </button>
            <button
              type="button"
              className="button"
              onClick={() => setMode(null)}
            >
              {t("cancel")}
            </button>
          </div>
        </form>
      )}
      {mode === "remove" && (
        <form
          className="deployment-action"
          onSubmit={(event) => {
            event.preventDefault();
            if (
              choice === "keep" ||
              (choice === "erase" && confirmation === row.name)
            )
              action.mutate({
                kind: "remove",
                body: { retain_data: choice === "keep" },
              });
          }}
        >
          <fieldset>
            <legend>
              {c("remove")} · {row.name}
            </legend>
            <label className="radio-option">
              <input
                type="radio"
                name="retention"
                value="keep"
                checked={choice === "keep"}
                onChange={() => setChoice("keep")}
              />
              {c("keep")}
            </label>
            <label className="radio-option">
              <input
                type="radio"
                name="retention"
                value="erase"
                checked={choice === "erase"}
                onChange={() => setChoice("erase")}
              />
              {c("erase")}
            </label>
          </fieldset>
          {choice === "erase" && (
            <label>
              {c("typeName")}
              <input
                value={confirmation}
                onChange={(event) => setConfirmation(event.target.value)}
                required
              />
            </label>
          )}
          <div className="button-row">
            <button
              className="button primary"
              disabled={
                choice === null ||
                (choice === "erase" && confirmation !== row.name) ||
                action.isPending
              }
            >
              {c("remove")}
            </button>
            <button
              type="button"
              className="button"
              onClick={() => setMode(null)}
            >
              {t("cancel")}
            </button>
          </div>
        </form>
      )}
      {action.isError && <ErrorBanner error={action.error} />}
    </>
  );
}

export function Deployments() {
  const templates = useTemplates();
  const deployments = useQuery({
    queryKey: ["deployments"],
    queryFn: ({ signal }) =>
      api<Deployment[]>("/catalog/deployments", { signal }),
    refetchInterval: (query) =>
      query.state.data?.some((row) =>
        ["queued", "running"].includes(row.operation.state),
      )
        ? 1000
        : 5000,
  });
  if (deployments.isPending) return <p role="status">{t("loading")}</p>;
  if (deployments.isError) return <ErrorBanner error={deployments.error} />;
  if (deployments.data.length === 0)
    return <p className="empty panel">{c("noDeployments")}</p>;
  return (
    <div className="deployments-list">
      {deployments.data.map((row) => {
        const template = templates.data?.find(
          (item) => item.id === row.template_id,
        );
        const versions =
          template?.versions
            .map((item) => item.version)
            .filter((item) => item !== row.plan.version) ?? [];
        const busy = ["queued", "running"].includes(row.operation.state);
        return (
          <article className="panel deployment-card" key={row.id}>
            <div className="deployment-header">
              <div>
                <h2>{row.name}</h2>
                <p className="muted">
                  {template?.name ?? row.template_id} · {row.plan.version}
                </p>
              </div>
              <Badge
                tone={
                  row.state === "active"
                    ? "good"
                    : row.state === "failed"
                      ? "bad"
                      : busy
                        ? "warn"
                        : "muted"
                }
              >
                {phase(row.state)}
              </Badge>
            </div>
            <div className="deployment-ports">
              {Object.entries(row.plan.ports).map(([key, port]) => (
                <code key={key}>
                  {key} · 127.0.0.1:{port}
                </code>
              ))}
              {row.state === "active" && row.plan.web_ui && (
                <a
                  className="small-button"
                  href={
                    "http://127.0.0.1:" + Object.values(row.plan.ports)[0] + "/"
                  }
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {c("open")}
                </a>
              )}
            </div>
            <p className="deployment-progress" role="status">
              <Badge
                tone={
                  row.operation.state === "failed"
                    ? "bad"
                    : busy
                      ? "warn"
                      : "muted"
                }
              >
                {phase(row.operation.step)}
              </Badge>
              <Timestamp
                value={new Date(row.operation.updated_at * 1000).toISOString()}
              />
            </p>
            {row.operation.error && (
              <section className="error-banner" role="alert">
                <strong>{c("dockerError")}</strong>
                <pre>{row.operation.error}</pre>
              </section>
            )}
            <details>
              <summary>{c("compose")}</summary>
              <pre>{row.plan.compose_yaml}</pre>
            </details>
            <details>
              <summary>{c("dataCopies")}</summary>
              <ul>
                {row.volume_names.length === 0 ? (
                  <li>{c("none")}</li>
                ) : (
                  row.volume_names.map((name) => (
                    <li key={name}>
                      <code>{name}</code>
                    </li>
                  ))
                )}
              </ul>
            </details>
            <DeploymentControls row={row} versions={versions} />
          </article>
        );
      })}
    </div>
  );
}
