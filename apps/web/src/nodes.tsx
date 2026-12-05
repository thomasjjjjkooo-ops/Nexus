import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schemas = components["schemas"];
type Registry = Schemas["RegistryView"];
type Node = Schemas["NodeView"];
type Invitation = Schemas["InvitationView"];
type Issued = Schemas["IssuedInvitation"];
type Operation = Schemas["OperationView"];
type OperationDetail = Schemas["OperationDetail"];
type Command = Schemas["CommandInput"];
type MaintenanceInput = Schemas["MaintenanceInput"];
type MaintenanceResult = Schemas["MaintenanceResult"];
type Grant = Invitation["grants"][number];
const root = "/nodes";

const labels = {
  disabled: [
    "Enable the HTTPS node gateway to enroll agents.",
    "启用 HTTPS 节点网关后即可注册 Agent。",
  ],
  registered: ["Registered nodes", "已注册节点"],
  online: ["Online", "在线"],
  offline: ["Offline", "离线"],
  revoked: ["Revoked", "已撤销"],
  empty: ["No nodes enrolled.", "暂无已注册节点。"],
  enroll: ["Enrollment", "节点注册"],
  newToken: ["Issue invitation", "生成邀请码"],
  expires: ["Expires", "到期时间"],
  token: ["One-time invitation", "一次性邀请码"],
  issued: [
    "Give this token to the intended node. It is shown once.",
    "将邀请码交给指定节点。完整内容仅显示一次。",
  ],
  dismiss: ["Hide token", "隐藏邀请码"],
  used: ["Used", "已使用"],
  available: ["Available", "可使用"],
  expired: ["Expired", "已过期"],
  revokeInvite: ["Revoke invitation", "撤销邀请"],
  revokeNode: ["Revoke node identity", "撤销节点身份"],
  confirmRevoke: [
    "Revoke this node's access to the gateway?",
    "撤销该节点对网关的访问权限？",
  ],
  inventory: ["Container inventory", "容器清单"],
  logs: ["Logs", "日志"],
  lifecycle: [
    "Start, stop, restart, pause and resume",
    "启动、停止、重启、暂停与恢复",
  ],
  start: ["Start", "启动"],
  stop: ["Stop", "停止"],
  restart: ["Restart", "重启"],
  pause: ["Pause", "暂停"],
  unpause: ["Resume", "恢复"],
  maintenance: ["Maintenance", "维护中"],
  draining: ["Draining", "排空中"],
  drained: ["Drained (safe for maintenance)", "已排空（可安全维护）"],
  schedulingPaused: ["Scheduling paused", "已暂停调度"],
  enterMaintenance: ["Enter maintenance", "进入维护模式"],
  exitMaintenance: ["Resume scheduling", "恢复调度"],
  forceDrain: ["Drain active work", "强制排空"],
  maintenanceReason: ["Maintenance reason (optional)", "维护原因（可选）"],
  maintenanceHint: [
    "New GPU/compute jobs will not be scheduled onto this node. Running jobs finish gracefully unless canceled below.",
    "节点将不再接收新的 GPU/计算任务。运行中的任务默认优雅等待完成，也可勾选下方选项强制排空。",
  ],
  cancelRunning: [
    "Cancel running compute jobs on this node",
    "同时取消该节点上运行中的计算任务",
  ],
  unloadModels: [
    "Unload Nexus-managed loaded models on this node",
    "同时卸载该节点上由 Nexus 托管的已加载模型",
  ],
  confirmMaintenance: ["Confirm maintenance", "确认进入维护"],
  applyDrain: ["Apply drain options", "执行排空操作"],
  drainProgress: ["Drain status", "排空状态"],
  activeJobs: ["Active compute jobs", "活跃计算任务"],
  loadedModels: ["Managed loaded models", "托管已加载模型"],
  maintenanceSince: ["Maintenance since", "进入维护时间"],
  drainSummary: ["Drain request applied.", "已提交排空操作。"],
  canceledCount: ["Canceled jobs", "已请求取消任务"],
  unloadedCount: ["Queued model unloads", "已排队卸载模型"],
  enrolled: ["Enrolled", "注册时间"],
  lastSeen: ["Last heartbeat", "最近心跳"],
  capabilities: ["Available capabilities", "当前能力"],
  grants: ["Granted permissions", "已授权权限"],
  agentVersion: ["Agent version", "Agent 版本"],
  updateAvailable: ["Update available", "可升级"],
  versionUpToDate: ["Up to date", "已是最新"],
  upgradeHint: [
    "Upgrade this node agent to the recommended version to enable the latest telemetry and container stats.",
    "建议将该节点 Agent 升级至推荐版本，以获取最新异构 GPU 遥测与容器资源监控能力。",
  ],
  missingCapabilities: ["Missing granted capabilities", "未生效的已授权能力"],
  group: ["Group", "分组"],
  tags: ["Tags (comma separated)", "标签（逗号分隔）"],
  host: ["Host metrics", "宿主机指标"],
  container: ["Container metrics", "容器内可见指标"],
  resources: ["Latest resources", "最近一次资源数据"],
  stale: ["Last recorded data", "最后记录的数据"],
  applications: ["Remote containers", "远程容器"],
  none: ["None", "无"],
  operations: ["Remote operations", "远程操作记录"],
  view: ["View", "查看"],
  queued: ["Queued", "排队中"],
  dispatched: ["Dispatched", "已下发"],
  succeeded: ["Succeeded", "已完成"],
  failed: ["Failed", "失败"],
  unknown: ["Result unconfirmed", "结果未确认"],
  truncated: ["Log output truncated.", "日志已截断。"],
  docker_denied: [
    "Container or operation no longer authorized.",
    "容器或操作已不在授权范围内。",
  ],
  docker_unavailable: [
    "The node could not reach its Docker engine.",
    "节点无法访问 Docker 引擎。",
  ],
  docker_rejected: ["Docker rejected the operation.", "Docker 拒绝了操作。"],
  command_expired: [
    "The command expired before execution.",
    "命令在执行前已过期。",
  ],
} as const;

const n = (key: keyof typeof labels) =>
  labels[key][language === "zh-CN" ? 1 : 0];

function date(value: number) {
  return <Timestamp value={new Date(value * 1000).toISOString()} />;
}

function Invitations() {
  const cache = useQueryClient();
  const [inventory, setInventory] = useState(false);
  const query = useQuery({
    queryKey: ["nodes", "invitations"],
    refetchInterval: 10000,
    queryFn: ({ signal }) =>
      api<Invitation[]>(root + "/invitations", { signal }),
  });
  const refresh = () =>
    void cache.invalidateQueries({ queryKey: ["nodes", "invitations"] });
  const create = useMutation({
    mutationFn: (body: { name: string; grants: Grant[] }) =>
      api<Issued>(root + "/invitations", { method: "POST", body }),
    onSuccess: refresh,
    gcTime: 0,
  });
  const revoke = useMutation({
    mutationFn: (id: string) =>
      api<void>(root + "/invitations/" + id, { method: "DELETE" }),
    onSuccess: refresh,
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    create.mutate({
      name: String(form.get("name") ?? ""),
      grants: form.getAll("grant") as Grant[],
    });
  }
  return (
    <section className="panel editor">
      <h2>{n("enroll")}</h2>
      <form className="ai-form" onSubmit={submit}>
        <label>
          {t("name")}
          <input name="name" required maxLength={100} />
        </label>
        <fieldset className="network-members">
          <legend>{n("grants")}</legend>
          <label className="network-checkbox">
            <input
              type="checkbox"
              name="grant"
              value="inventory"
              checked={inventory}
              onChange={(event) => setInventory(event.target.checked)}
            />
            {n("inventory")}
          </label>
          {inventory &&
            (["logs", "lifecycle"] as const).map((grant) => (
              <label key={grant} className="network-checkbox">
                <input name="grant" value={grant} type="checkbox" />
                {n(grant)}
              </label>
            ))}
        </fieldset>
        <div className="button-row">
          <button className="button primary" disabled={create.isPending}>
            {n("newToken")}
          </button>
        </div>
      </form>
      {create.data && (
        <div className="ai-result">
          <label>
            {n("token")}
            <input
              value={create.data.token}
              readOnly
              onFocus={(event) => event.currentTarget.select()}
            />
          </label>
          <p className="muted">
            {n("issued")} {n("expires")} {date(create.data.expires_at)}
          </p>
          <button
            className="button compact"
            type="button"
            onClick={() => create.reset()}
          >
            {n("dismiss")}
          </button>
        </div>
      )}
      {query.data && (
        <ul className="ai-list">
          {query.data.map((item) => {
            const state = item.revoked_at
              ? "revoked"
              : item.used_at
                ? "used"
                : item.expires_at <= query.dataUpdatedAt / 1000
                  ? "expired"
                  : "available";
            return (
              <li key={item.id}>
                <div>
                  <strong>{item.name}</strong>
                  <small>
                    {n(state)} · {date(item.expires_at)}
                  </small>
                </div>
                {state === "available" && (
                  <button
                    className="small-button"
                    onClick={() => revoke.mutate(item.id)}
                    disabled={revoke.isPending}
                  >
                    {n("revokeInvite")}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {(create.error || revoke.error || query.error) && (
        <ErrorBanner error={create.error || revoke.error || query.error} />
      )}
    </section>
  );
}

function NodeDetails({
  node,
  administrator,
}: {
  node: Node;
  administrator: boolean;
}) {
  const cache = useQueryClient();
  const path = root + "/" + node.id;
  const [editing, setEditing] = useState(false);
  const [configuringMaintenance, setConfiguringMaintenance] = useState(false);
  const [drainFeedback, setDrainFeedback] = useState<{
    canceled: number;
    unloads: number;
  } | null>(null);
  const [selection, setSelection] = useState("");
  const [logFilter, setLogFilter] = useState("");
  const pending = useQuery({
    queryKey: ["nodes", node.id, "operations"],
    queryFn: ({ signal }) => api<Operation[]>(path + "/operations", { signal }),
    enabled: administrator,
    refetchInterval: 2500,
  });
  const selected = useQuery({
    queryKey: ["nodes", node.id, "operations", selection],
    queryFn: ({ signal }) =>
      api<OperationDetail>(path + "/operations/" + selection, { signal }),
    enabled: administrator && !!selection,
    refetchInterval: ({ state }) =>
      state.data?.state === "queued" || state.data?.state === "dispatched"
        ? 2500
        : false,
  });
  const run = useMutation({
    mutationFn: (body: Command) =>
      api<Operation>(path + "/operations", { body, method: "POST" }),
    onSuccess: (operation) => {
      setSelection(operation.id);
      void cache.invalidateQueries({
        queryKey: ["nodes", node.id, "operations"],
      });
    },
  });
  const change = useMutation({
    mutationFn: (metadata: Schemas["Metadata"]) =>
      api<Node>(path, { body: metadata, method: "PUT" }),
    onSuccess: () => {
      setEditing(false);
      void cache.invalidateQueries({ queryKey: ["nodes"] });
    },
  });
  const revoke = useMutation({
    mutationFn: () => api<void>(path, { method: "DELETE" }),
    onSuccess: () => void cache.invalidateQueries({ queryKey: ["nodes"] }),
  });
  const maintenance = useMutation({
    mutationFn: (body: MaintenanceInput) =>
      api<MaintenanceResult>(path + "/maintenance", { body, method: "PUT" }),
    onSuccess: (result) => {
      setConfiguringMaintenance(false);
      if (result.canceled_jobs > 0 || result.queued_unloads > 0) {
        setDrainFeedback({
          canceled: result.canceled_jobs,
          unloads: result.queued_unloads,
        });
      } else if (!result.node.maintenance) {
        setDrainFeedback(null);
      }
      void cache.invalidateQueries({ queryKey: ["nodes"] });
      void cache.invalidateQueries({ queryKey: ["compute"] });
    },
  });
  const report = node.report;
  const isMaintenance = Boolean(node.maintenance);
  const activeComputeJobs = node.active_compute_jobs ?? 0;
  const loadedComputeModels = node.loaded_compute_models ?? 0;
  const drainState = node.drain_state ?? "idle";
  const busy =
    run.isPending ||
    pending.data?.some(
      (item) => item.state === "queued" || item.state === "dispatched",
    );
  const online = node.status === "online";
  const snapshot = report?.resources;
  const format = new Intl.NumberFormat(language, { maximumFractionDigits: 1 });
  const compactBytes = (bytes?: number | null) => {
    if (bytes == null) return "—";
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${format.format(val)} ${units[idx]}`;
  };
  const total = (used?: number | null, capacity?: number | null) => {
    if (capacity == null || used == null) return "—";
    return (
      format.format(used / 2 ** 30) +
      " / " +
      format.format(capacity / 2 ** 30) +
      " GiB"
    );
  };

  return (
    <>
      <section className="panel editor">
        <div className="section-header">
          <h2>{node.name}</h2>
          <div className="status-pair">
            <Badge tone={online ? "good" : "muted"}>{n(node.status)}</Badge>
            {isMaintenance && (
              <Badge tone="warn">
                {drainState === "draining" ? n("draining") : n("maintenance")}
              </Badge>
            )}
          </div>
        </div>
        <p className="muted">
          {report &&
            [
              report.hostname,
              report.os + "/" + report.arch,
              "v" + report.version,
            ].join(" · ")}
          {node.group_name && " · " + node.group_name}
        </p>
        {administrator && (
          <div className="button-row">
            <button
              className="button compact"
              onClick={() => setEditing(!editing)}
            >
              {editing ? t("cancel") : t("edit")}
            </button>
            {node.status !== "revoked" && !isMaintenance && (
              <button
                type="button"
                className="button compact"
                disabled={maintenance.isPending}
                onClick={() =>
                  setConfiguringMaintenance(!configuringMaintenance)
                }
              >
                {configuringMaintenance ? t("cancel") : n("enterMaintenance")}
              </button>
            )}
            {node.status !== "revoked" && isMaintenance && (
              <>
                <button
                  type="button"
                  className="button compact primary"
                  disabled={maintenance.isPending}
                  onClick={() =>
                    maintenance.mutate({
                      enabled: false,
                      cancel_running: false,
                      unload_models: false,
                    })
                  }
                >
                  {n("exitMaintenance")}
                </button>
                {(activeComputeJobs > 0 || loadedComputeModels > 0) && (
                  <button
                    type="button"
                    className="button compact"
                    disabled={maintenance.isPending}
                    onClick={() =>
                      setConfiguringMaintenance(!configuringMaintenance)
                    }
                  >
                    {configuringMaintenance ? t("cancel") : n("forceDrain")}
                  </button>
                )}
              </>
            )}
            {node.status !== "revoked" && (
              <button
                type="button"
                className="button compact"
                disabled={revoke.isPending}
                onClick={() => {
                  if (window.confirm(n("confirmRevoke"))) revoke.mutate();
                }}
              >
                {n("revokeNode")}
              </button>
            )}
          </div>
        )}
        {administrator &&
          node.status !== "revoked" &&
          configuringMaintenance && (
            <form
              className="ai-form"
              onSubmit={(event) => {
                event.preventDefault();
                const form = new FormData(event.currentTarget);
                const reasonText = String(form.get("reason") ?? "").trim();
                maintenance.mutate({
                  enabled: true,
                  reason: reasonText || null,
                  cancel_running: form.has("cancel_running"),
                  unload_models: form.has("unload_models"),
                });
              }}
            >
              <p className="muted">{n("maintenanceHint")}</p>
              <label>
                {n("maintenanceReason")}
                <input
                  name="reason"
                  maxLength={200}
                  defaultValue={node.maintenance_reason ?? ""}
                />
              </label>
              <label className="network-checkbox">
                <input type="checkbox" name="cancel_running" />
                {n("cancelRunning")} ({activeComputeJobs})
              </label>
              <label className="network-checkbox">
                <input type="checkbox" name="unload_models" />
                {n("unloadModels")} ({loadedComputeModels})
              </label>
              <div className="button-row">
                <button
                  className="button primary"
                  disabled={maintenance.isPending}
                >
                  {isMaintenance ? n("applyDrain") : n("confirmMaintenance")}
                </button>
              </div>
            </form>
          )}
        {(change.error || revoke.error || maintenance.error) && (
          <ErrorBanner
            error={change.error || revoke.error || maintenance.error}
          />
        )}
        {drainFeedback && (
          <p role="status" className="muted">
            {n("drainSummary")} {n("canceledCount")}: {drainFeedback.canceled} ·{" "}
            {n("unloadedCount")}: {drainFeedback.unloads}
          </p>
        )}
        {isMaintenance && (
          <dl className="node-facts">
            <div>
              <dt>{n("drainProgress")}</dt>
              <dd>
                {drainState === "draining"
                  ? `${n("draining")} (${activeComputeJobs})`
                  : n("drained")}
              </dd>
            </div>
            <div>
              <dt>{n("maintenanceSince")}</dt>
              <dd>{node.maintenance_at ? date(node.maintenance_at) : "—"}</dd>
            </div>
            <div>
              <dt>{n("activeJobs")}</dt>
              <dd>{activeComputeJobs}</dd>
            </div>
            <div>
              <dt>{n("loadedModels")}</dt>
              <dd>{loadedComputeModels}</dd>
            </div>
          </dl>
        )}
        {isMaintenance && node.maintenance_reason && (
          <p className="muted">
            {n("schedulingPaused")}: {node.maintenance_reason}
          </p>
        )}
        {administrator && editing && (
          <form
            className="ai-form"
            onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              change.mutate({
                name: String(form.get("name") ?? ""),
                group_name: String(form.get("group") ?? "").trim() || null,
                tags: String(form.get("tags") ?? "")
                  .split(",")
                  .map((tag) => tag.trim())
                  .filter(Boolean),
              });
            }}
          >
            <div className="fields">
              <label>
                {t("name")}
                <input
                  name="name"
                  required
                  maxLength={100}
                  defaultValue={node.name}
                />
              </label>
              <label>
                {n("group")}
                <input
                  name="group"
                  maxLength={80}
                  defaultValue={node.group_name ?? ""}
                />
              </label>
              <label>
                {n("tags")}
                <input name="tags" defaultValue={node.tags?.join(", ")} />
              </label>
            </div>
            <div className="button-row">
              <button className="button" disabled={change.isPending}>
                {t("save")}
              </button>
            </div>
          </form>
        )}
        <dl className="node-facts">
          <div>
            <dt>{n("enrolled")}</dt>
            <dd>{date(node.registered_at)}</dd>
          </div>
          <div>
            <dt>{n("lastSeen")}</dt>
            <dd>{node.last_seen ? date(node.last_seen) : "—"}</dd>
          </div>
          <div>
            <dt>{n("grants")}</dt>
            <dd>{node.grants.map(n).join(", ") || n("none")}</dd>
          </div>
          <div>
            <dt>{n("capabilities")}</dt>
            <dd>{report?.capabilities?.map(n).join(", ") || n("none")}</dd>
          </div>
          <div>
            <dt>{n("agentVersion")}</dt>
            <dd>
              {node.agent_version ? `v${node.agent_version}` : "—"}{" "}
              {node.version_outdated ? (
                <Badge tone="warn">
                  {n("updateAvailable")} (v{node.recommended_version})
                </Badge>
              ) : node.agent_version ? (
                <Badge tone="good">{n("versionUpToDate")}</Badge>
              ) : null}
            </dd>
          </div>
        </dl>
        {node.version_outdated && (
          <p className="muted">
            {n("upgradeHint")}{" "}
            <code>
              nexus-agent --version # target v{node.recommended_version}
            </code>
          </p>
        )}
        {(node.missing_capabilities?.length ?? 0) > 0 && (
          <p className="muted">
            {n("missingCapabilities")}:{" "}
            {node.missing_capabilities?.map(n).join(", ")}
          </p>
        )}
        {node.tags?.length ? (
          <p className="muted">{node.tags.join(" · ")}</p>
        ) : null}
        {report?.addresses?.length ? (
          <code>{report.addresses.join(" · ")}</code>
        ) : null}
        {report && (
          <>
            <h3>{n("resources")}</h3>
            <p className="muted">
              {n(report.scope)}
              {online ? "" : " · " + n("stale")}
            </p>
            <dl className="node-facts">
              <div>
                <dt>CPU</dt>
                <dd>
                  {snapshot?.cpu_percent == null
                    ? "—"
                    : format.format(snapshot.cpu_percent) + "%"}{" "}
                  · {snapshot?.cpu_count ?? "—"}
                </dd>
              </div>
              <div>
                <dt>{t("memory")}</dt>
                <dd>{total(snapshot?.memory_used, snapshot?.memory_total)}</dd>
              </div>
              <div>
                <dt>{t("disk")}</dt>
                <dd>{total(snapshot?.disk_used, snapshot?.disk_total)}</dd>
              </div>
            </dl>
          </>
        )}
      </section>
      <section className="panel editor">
        <h2>{n("applications")}</h2>
        <ul className="ai-list">
          {report?.containers?.map((item) => (
            <li key={item.id}>
              <div>
                <strong>{item.name}</strong>
                <small>
                  {item.image} · {item.state}
                </small>
                {item.stats &&
                  (item.stats.cpu_percent != null ||
                    item.stats.memory_used != null) && (
                    <small className="muted" style={{ display: "block" }}>
                      {item.stats.cpu_percent != null &&
                        `CPU ${format.format(item.stats.cpu_percent)}%`}
                      {item.stats.cpu_percent != null &&
                        item.stats.memory_used != null &&
                        " · "}
                      {item.stats.memory_used != null &&
                        `${t("memory")} ${compactBytes(item.stats.memory_used)}${
                          item.stats.memory_limit
                            ? ` / ${compactBytes(item.stats.memory_limit)}`
                            : ""
                        }`}
                      {item.stats.network_rx_bytes != null &&
                        item.stats.network_tx_bytes != null &&
                        ` · ↓${compactBytes(item.stats.network_rx_bytes)} ↑${compactBytes(item.stats.network_tx_bytes)}`}
                    </small>
                  )}
              </div>
              <div className="row-actions">
                {administrator &&
                  report.capabilities?.includes("lifecycle") && (
                    <>
                      {(["start", "stop", "restart"] as const).map((action) => (
                        <button
                          className="small-button"
                          key={action}
                          disabled={!online || busy}
                          onClick={() =>
                            run.mutate({ action, container_id: item.id })
                          }
                        >
                          {n(action)}
                        </button>
                      ))}
                      {item.state === "running" && (
                        <button
                          className="small-button"
                          disabled={!online || busy}
                          onClick={() =>
                            run.mutate({
                              action: "pause",
                              container_id: item.id,
                            })
                          }
                        >
                          {n("pause")}
                        </button>
                      )}
                      {item.state === "paused" && (
                        <button
                          className="small-button"
                          disabled={!online || busy}
                          onClick={() =>
                            run.mutate({
                              action: "unpause",
                              container_id: item.id,
                            })
                          }
                        >
                          {n("unpause")}
                        </button>
                      )}
                    </>
                  )}
                {administrator && report.capabilities?.includes("logs") && (
                  <button
                    className="small-button"
                    disabled={!online || busy}
                    onClick={() =>
                      run.mutate({ action: "logs", container_id: item.id })
                    }
                  >
                    {n("logs")}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
        {administrator && (
          <>
            {run.isError && <ErrorBanner error={run.error} />}
            <h3>{n("operations")}</h3>
            {pending.isError && <ErrorBanner error={pending.error} />}
            <ul className="ai-list">
              {pending.data?.map((item) => (
                <li key={item.id}>
                  <div>
                    <strong>
                      {n(item.action)} · {n(item.state)}
                    </strong>
                    <small>
                      {date(item.created_at)}
                      {item.error && " · " + n(item.error)}
                    </small>
                  </div>
                  <button
                    className="small-button"
                    onClick={() => setSelection(item.id)}
                  >
                    {n("view")}
                  </button>
                </li>
              ))}
            </ul>
            {selected.isError && <ErrorBanner error={selected.error} />}
            {selected.data && (
              <div role="status" className="network-diff">
                <strong>
                  {n(selected.data.action)} · {n(selected.data.state)}
                </strong>
                {selected.data.error && <p>{n(selected.data.error)}</p>}
                {selected.data.log_text != null && (
                  <>
                    <div className="row-actions" style={{ margin: "0.4rem 0" }}>
                      <input
                        type="search"
                        placeholder={
                          language === "zh-CN"
                            ? "按关键词过滤日志"
                            : "Filter logs by keyword"
                        }
                        value={logFilter}
                        onChange={(event) => setLogFilter(event.target.value)}
                      />
                      <button
                        type="button"
                        className="small-button"
                        onClick={() => {
                          const blob = new Blob(
                            [selected.data.log_text ?? ""],
                            {
                              type: "text/plain;charset=utf-8",
                            },
                          );
                          const url = URL.createObjectURL(blob);
                          const a = document.createElement("a");
                          a.href = url;
                          a.download = `${node.name}-${selected.data.id.slice(0, 8)}.log`;
                          a.click();
                          URL.revokeObjectURL(url);
                        }}
                      >
                        {language === "zh-CN" ? "下载 .log" : "Download .log"}
                      </button>
                    </div>
                    <pre>
                      {logFilter.trim()
                        ? selected.data.log_text
                            .split(/\r?\n/)
                            .filter((line) =>
                              line
                                .toLowerCase()
                                .includes(logFilter.trim().toLowerCase()),
                            )
                            .join("\n")
                        : selected.data.log_text}
                    </pre>
                  </>
                )}
                {selected.data.truncated && <p>{n("truncated")}</p>}
              </div>
            )}
          </>
        )}
      </section>
    </>
  );
}

export function Nodes({ administrator }: { administrator: boolean }) {
  const [selected, setSelected] = useState("");
  const query = useQuery({
    queryKey: ["nodes"],
    queryFn: ({ signal }) => api<Registry>(root, { signal }),
    refetchInterval: 3000,
  });
  if (query.isError) return <ErrorBanner error={query.error} />;
  if (!query.data) return <p role="status">{t("loading")}</p>;
  const { enabled, nodes } = query.data;
  const current = nodes.find((node) => node.id === selected);
  return (
    <>
      {!enabled && <p className="panel editor">{n("disabled")}</p>}
      <div className="ai-grid">
        <section className="panel editor">
          <h2>{n("registered")}</h2>
          {!nodes.length && <p className="muted">{n("empty")}</p>}
          <ul className="ai-list">
            {nodes.map((node) => (
              <li key={node.id}>
                <div>
                  <strong>{node.name}</strong>
                  <small>
                    {node.group_name ?? node.report?.hostname ?? ""}
                  </small>
                </div>
                <div className="status-pair">
                  <Badge tone={node.status === "online" ? "good" : "muted"}>
                    {n(node.status)}
                  </Badge>
                  {node.maintenance && (
                    <Badge tone="warn">
                      {node.drain_state === "draining"
                        ? n("draining")
                        : n("maintenance")}
                    </Badge>
                  )}
                  {node.version_outdated && (
                    <Badge tone="warn">{n("updateAvailable")}</Badge>
                  )}
                </div>
                <button
                  className="small-button"
                  onClick={() => setSelected(node.id)}
                  aria-label={n("view") + " " + node.name}
                >
                  {n("view")}
                </button>
              </li>
            ))}
          </ul>
        </section>
        {administrator && enabled && <Invitations />}
      </div>
      {current && (
        <NodeDetails
          node={current}
          administrator={administrator}
          key={current.id}
        />
      )}
    </>
  );
}
