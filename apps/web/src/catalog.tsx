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
type PasswordList = Types["PasswordList"];
type HostBindMount = Types["HostBindMount"];

const SAMPLE_CUSTOM_YAML = `id: custom-nginx
name: Custom Static Site
category: network
source: https://hub.docker.com/_/nginx
versions:
  - version: "1.27.5-alpine"
    image: nginx:1.27.5-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
    download_bytes: { amd64: 20480000, arm64: 19800000 }
ports: [{ key: http, container: 80, default: 18090 }]
volumes: [{ key: html, path: /usr/share/nginx/html }]
environment:
  - key: SITE_API_SECRET
    secret: true
healthcheck: { type: process }
requirements: { cpu_cores: 1, memory_mib: 128 }
`;

const english = {
  all: "All",
  storage: "Storage",
  ai: "AI services",
  development: "Development",
  network: "Network",
  custom: "Custom",
  importCustom: "Import custom YAML",
  importTitle: "Import custom catalog template",
  importHint:
    "Custom templates must use @sha256:-pinned images, loopback ports, and named volumes. Host binds and docker.sock mounts are blocked.",
  yamlLabel: "Template YAML",
  loadSample: "Load sample YAML",
  importSubmit: "Import template",
  deleteCustom: "Delete template",
  secretVault: "Password vault binding",
  secretUnset: "None (leave unset)",
  secretHint:
    "Encrypted at rest in Password Manager; Compose preview uses ${NEXUS_SECRET_...} without exposing plaintext.",
  secretVaultDisabled:
    "Password Manager encryption key is not configured on this server.",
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
  hostBinds: "Allowlisted host directories",
  hostBindsHint:
    "Mount directories under NEXUS_STORAGE_BIND_ROOTS into the container for local storage drivers.",
  hostBindsNoneConfigured:
    "No NEXUS_STORAGE_BIND_ROOTS configured on the server.",
  hostBindSource: "Host directory",
  hostBindTarget: "Mount name",
  hostBindReadOnly: "Read-only",
  addHostBind: "Add directory mount",
  removeHostBind: "Remove",
  resetOpenListPassword: "Set admin password",
  resetOpenListPasswordHint:
    "Applies a Password Manager entry directly to the running OpenList container without exposing plaintext.",
  resetOpenListPasswordDone: "OpenList admin password updated.",
  choosePasswordEntry: "Select a Password Manager entry",
};
const chinese: Record<keyof typeof english, string> = {
  all: "全部",
  storage: "存储",
  ai: "AI 服务",
  development: "开发",
  network: "网络",
  custom: "自定义",
  importCustom: "导入自定义 YAML",
  importTitle: "导入自定义目录模板",
  importHint:
    "自定义模板必须使用 @sha256: 摘要锁定镜像、回环端口与命名卷，禁止宿主机绑定与 docker.sock 挂载。",
  yamlLabel: "模板 YAML",
  loadSample: "填入示例 YAML",
  importSubmit: "导入模板",
  deleteCustom: "删除模板",
  secretVault: "密钥库绑定",
  secretUnset: "不绑定（留空）",
  secretHint:
    "凭据来自密码管理器加密存储；Compose 预览仅显示 ${NEXUS_SECRET_...} 占位符，不暴露明文。",
  secretVaultDisabled: "服务端尚未配置密码管理器加密密钥。",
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
  hostBinds: "白名单宿主机目录挂载",
  hostBindsHint:
    "将 NEXUS_STORAGE_BIND_ROOTS 白名单内的本机目录挂入容器，供 OpenList 本地存储驱动使用。",
  hostBindsNoneConfigured:
    "服务端尚未配置 NEXUS_STORAGE_BIND_ROOTS 白名单目录。",
  hostBindSource: "宿主机路径",
  hostBindTarget: "容器挂载名",
  hostBindReadOnly: "只读挂载",
  addHostBind: "添加目录挂载",
  removeHostBind: "移除",
  resetOpenListPassword: "设置管理员密码",
  resetOpenListPasswordHint:
    "从密码管理器直接应用至运行中的 OpenList 容器，不在日志或预览中暴露明文。",
  resetOpenListPasswordDone: "OpenList 管理员密码已更新。",
  choosePasswordEntry: "选择密码管理器条目",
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
  const [hostBinds, setHostBinds] = useState<HostBindMount[]>([]);
  const hasSecrets = (template.environment ?? []).some((item) => item.secret);
  const passwords = useQuery({
    queryKey: ["passwords"],
    queryFn: ({ signal }) => api<PasswordList>("/passwords", { signal }),
    enabled: hasSecrets,
  });
  const bindRoots = useQuery({
    queryKey: ["catalog-bind-roots"],
    queryFn: ({ signal }) => api<string[]>("/catalog/bind-roots", { signal }),
    enabled: Boolean(template.allow_host_binds),
  });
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
      ...(hostBinds.length > 0 ? { host_binds: hostBinds } : {}),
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
          {(template.environment ?? []).map((item) =>
            item.secret ? (
              <label key={item.key}>
                {item.key} ({c("secretVault")})
                <select name={item.key} defaultValue="">
                  <option value="">{c("secretUnset")}</option>
                  {(passwords.data?.entries ?? []).map((entry) => (
                    <option key={entry.id} value={"secret:" + entry.id}>
                      {entry.application}
                      {entry.username ? " (" + entry.username + ")" : ""}
                    </option>
                  ))}
                </select>
                <small className="muted">
                  {passwords.data && !passwords.data.enabled
                    ? c("secretVaultDisabled")
                    : c("secretHint")}
                </small>
              </label>
            ) : (
              <label key={item.key}>
                {item.key}
                <select name={item.key} defaultValue={item.default ?? ""}>
                  {(item.options ?? []).map((value) => (
                    <option key={value}>{value}</option>
                  ))}
                </select>
              </label>
            ),
          )}
        </div>
        {template.allow_host_binds && (
          <fieldset
            className="deployment-action"
            style={{ marginBottom: "0.75rem" }}
          >
            <legend>{c("hostBinds")}</legend>
            <p className="muted" style={{ marginTop: 0 }}>
              {c("hostBindsHint")}
            </p>
            {bindRoots.data && bindRoots.data.length > 0 ? (
              <p className="muted">
                {bindRoots.data.map((root) => (
                  <code key={root} style={{ marginRight: "0.5rem" }}>
                    {root}
                  </code>
                ))}
              </p>
            ) : (
              <p className="muted">{c("hostBindsNoneConfigured")}</p>
            )}
            {hostBinds.map((bind, idx) => (
              <div
                key={idx}
                className="fields"
                style={{ alignItems: "end", marginBottom: "0.5rem" }}
              >
                <label>
                  {c("hostBindSource")}
                  <input
                    value={bind.source}
                    placeholder={bindRoots.data?.[0] ?? "/srv/media"}
                    onChange={(event) => {
                      const next = [...hostBinds];
                      next[idx] = { ...bind, source: event.target.value };
                      setHostBinds(next);
                      preview.reset();
                    }}
                    required
                  />
                </label>
                <label>
                  {c("hostBindTarget")} (
                  {(template.host_bind_target_prefix ?? "/data").replace(
                    /\/+$/,
                    "",
                  )}
                  /…)
                  <input
                    value={bind.target_name}
                    placeholder="media"
                    pattern="[a-z][a-z0-9_-]{0,47}"
                    onChange={(event) => {
                      const next = [...hostBinds];
                      next[idx] = { ...bind, target_name: event.target.value };
                      setHostBinds(next);
                      preview.reset();
                    }}
                    required
                  />
                </label>
                <label className="radio-option">
                  <input
                    type="checkbox"
                    checked={bind.read_only ?? true}
                    onChange={(event) => {
                      const next = [...hostBinds];
                      next[idx] = { ...bind, read_only: event.target.checked };
                      setHostBinds(next);
                      preview.reset();
                    }}
                  />
                  {c("hostBindReadOnly")}
                </label>
                <button
                  type="button"
                  className="button compact"
                  onClick={() => {
                    setHostBinds(hostBinds.filter((_, i) => i !== idx));
                    preview.reset();
                  }}
                >
                  {c("removeHostBind")}
                </button>
              </div>
            ))}
            <button
              type="button"
              className="button compact"
              disabled={(bindRoots.data?.length ?? 0) === 0}
              onClick={() => {
                const defaultRoot = bindRoots.data?.[0] ?? "";
                setHostBinds([
                  ...hostBinds,
                  {
                    source: defaultRoot,
                    target_name: `dir${hostBinds.length + 1}`,
                    read_only: true,
                  },
                ]);
                preview.reset();
              }}
            >
              {c("addHostBind")}
            </button>
          </fieldset>
        )}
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
  const client = useQueryClient();
  const [selected, setSelected] = useState<Template | null>(null);
  const [category, setCategory] = useState<
    "all" | "ai" | "storage" | "development" | "network"
  >("all");
  const [importing, setImporting] = useState(false);
  const [yamlText, setYamlText] = useState("");
  const templates = useTemplates();
  const importTemplate = useMutation({
    mutationFn: (text: string) =>
      api<Template>("/catalog/custom", {
        method: "POST",
        body: { yaml_text: text },
      }),
    onSuccess: (created) => {
      setYamlText("");
      setImporting(false);
      setSelected(created);
      void client.invalidateQueries({ queryKey: ["catalog-templates"] });
    },
  });
  const deleteTemplate = useMutation({
    mutationFn: (templateId: string) =>
      api<void>("/catalog/custom/" + encodeURIComponent(templateId), {
        method: "DELETE",
      }),
    onSuccess: (_data, templateId) => {
      if (selected?.id === templateId) setSelected(null);
      void client.invalidateQueries({ queryKey: ["catalog-templates"] });
    },
  });
  if (templates.isPending) return <p role="status">{t("loading")}</p>;
  if (templates.isError) return <ErrorBanner error={templates.error} />;
  const visible =
    category === "all"
      ? templates.data
      : templates.data.filter((item) => item.category === category);
  return (
    <>
      <div className="button-row" style={{ marginBottom: "0.75rem" }}>
        {(["all", "ai", "storage", "development", "network"] as const).map(
          (item) => (
            <button
              key={item}
              type="button"
              className={category === item ? "button primary" : "button"}
              onClick={() => setCategory(item)}
            >
              {c(item)}
            </button>
          ),
        )}
        <button
          type="button"
          className="button"
          onClick={() => {
            importTemplate.reset();
            setImporting((open) => !open);
          }}
        >
          {c("importCustom")}
        </button>
      </div>
      {importing && (
        <section className="panel editor" aria-labelledby="custom-import-title">
          <h2 id="custom-import-title">{c("importTitle")}</h2>
          <p className="muted">{c("importHint")}</p>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              importTemplate.mutate(yamlText);
            }}
          >
            <label>
              {c("yamlLabel")}
              <textarea
                rows={12}
                value={yamlText}
                onChange={(event) => setYamlText(event.target.value)}
                required
                spellCheck={false}
                style={{ fontFamily: "monospace", width: "100%" }}
              />
            </label>
            {importTemplate.isError && (
              <ErrorBanner error={importTemplate.error} />
            )}
            <div className="button-row" style={{ marginTop: "0.5rem" }}>
              <button
                type="submit"
                className="button primary"
                disabled={importTemplate.isPending || !yamlText.trim()}
              >
                {importTemplate.isPending ? t("fetching") : c("importSubmit")}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setYamlText(SAMPLE_CUSTOM_YAML)}
              >
                {c("loadSample")}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setImporting(false)}
              >
                {t("cancel")}
              </button>
            </div>
          </form>
        </section>
      )}
      {deleteTemplate.isError && <ErrorBanner error={deleteTemplate.error} />}
      {selected && (
        <TemplateForm
          key={selected.id}
          template={selected}
          onClose={() => setSelected(null)}
          onQueued={onQueued}
        />
      )}
      <div className="catalog-grid">
        {visible.map((template) => (
          <article className="panel catalog-card" key={template.id}>
            <div
              className="button-row"
              style={{ justifyContent: "space-between" }}
            >
              <span className="muted">{c(template.category)}</span>
              {template.custom && <Badge tone="muted">{c("custom")}</Badge>}
            </div>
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
            <div className="button-row">
              <button
                type="button"
                className="button"
                onClick={() => setSelected(template)}
              >
                {c("configure")}
              </button>
              {template.custom && (
                <button
                  type="button"
                  className="button"
                  disabled={deleteTemplate.isPending}
                  onClick={() => deleteTemplate.mutate(template.id)}
                >
                  {c("deleteCustom")}
                </button>
              )}
            </div>
          </article>
        ))}
      </div>
      {visible.length === 0 && <p>{c("noTemplates")}</p>}
    </>
  );
}

type Action = "update" | "remove" | "restore" | "openlist-password";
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
  const [passwordId, setPasswordId] = useState("");
  const [passwordUpdated, setPasswordUpdated] = useState(false);
  const client = useQueryClient();
  const isOpenList = row.template_id === "openlist";
  const passwords = useQuery({
    queryKey: ["passwords"],
    queryFn: ({ signal }) => api<PasswordList>("/passwords", { signal }),
    enabled: isOpenList && mode === "openlist-password",
  });
  const resetPassword = useMutation({
    mutationFn: (id: string) =>
      api<{ deployment_id: string; updated: boolean }>(
        "/catalog/deployments/" + row.id + "/openlist-password",
        {
          method: "POST",
          body: { password_id: id },
        },
      ),
    onSuccess: () => {
      setMode(null);
      setPasswordId("");
      setPasswordUpdated(true);
    },
  });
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
        {row.state === "active" && isOpenList && (
          <button
            className="button"
            onClick={() => {
              setPasswordUpdated(false);
              resetPassword.reset();
              setMode("openlist-password");
            }}
          >
            {c("resetOpenListPassword")}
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
      {mode === "openlist-password" && (
        <form
          className="deployment-action"
          onSubmit={(event) => {
            event.preventDefault();
            if (passwordId) resetPassword.mutate(passwordId);
          }}
        >
          <p className="muted">{c("resetOpenListPasswordHint")}</p>
          <label>
            {c("secretVault")}
            <select
              value={passwordId}
              onChange={(event) => setPasswordId(event.target.value)}
              required
            >
              <option value="">{c("choosePasswordEntry")}</option>
              {(passwords.data?.entries ?? []).map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.application}
                  {entry.username ? " (" + entry.username + ")" : ""}
                </option>
              ))}
            </select>
          </label>
          {resetPassword.isError && <ErrorBanner error={resetPassword.error} />}
          <div className="button-row">
            <button
              className="button primary"
              disabled={!passwordId || resetPassword.isPending}
            >
              {resetPassword.isPending
                ? t("fetching")
                : c("resetOpenListPassword")}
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
      {passwordUpdated && (
        <p className="muted" role="status">
          {c("resetOpenListPasswordDone")}
        </p>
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
            {(row.plan.host_binds?.length ?? 0) > 0 && (
              <details>
                <summary>{c("hostBinds")}</summary>
                <ul>
                  {(row.plan.host_binds ?? []).map((bind) => (
                    <li key={bind.target_name}>
                      <code>
                        {bind.source} → /data/{bind.target_name} (
                        {bind.read_only ? "ro" : "rw"})
                      </code>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <DeploymentControls row={row} versions={versions} />
          </article>
        );
      })}
    </div>
  );
}
