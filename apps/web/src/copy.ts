import { useSyncExternalStore } from "react";
import { ApiError } from "./api";

export type Language = "en" | "zh-CN";
export type Theme = "system" | "light" | "dark";

const LANGUAGE_KEY = "nexus-language";
const THEME_KEY = "nexus-theme";
const listeners = new Set<() => void>();

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* Ignore storage quota or private browsing errors. */
  }
}

function initialLanguage(): Language {
  const stored = readStorage(LANGUAGE_KEY);
  if (stored === "en" || stored === "zh-CN") return stored;
  return navigator.language.toLowerCase().startsWith("zh") ? "zh-CN" : "en";
}

function initialTheme(): Theme {
  const stored = readStorage(THEME_KEY);
  if (stored === "light" || stored === "dark" || stored === "system")
    return stored;
  return "system";
}

function applyTheme(next: Theme): void {
  if (next === "system") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.dataset.theme = next;
  }
}

export let language: Language = initialLanguage();
let currentTheme: Theme = initialTheme();
document.documentElement.lang = language;
applyTheme(currentTheme);

function notify(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setLanguage(next: Language): void {
  if (next === language) return;
  language = next;
  document.documentElement.lang = next;
  writeStorage(LANGUAGE_KEY, next);
  notify();
}

export function useLanguage(): Language {
  return useSyncExternalStore(subscribe, () => language);
}

export function setTheme(next: Theme): void {
  if (next === currentTheme) return;
  currentTheme = next;
  applyTheme(next);
  writeStorage(THEME_KEY, next);
  notify();
}

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, () => currentTheme);
}

const english = {
  controlPlane: "Control plane",
  signIn: "Sign in",
  username: "Username",
  password: "Password",
  signOut: "Sign out",
  overview: "Overview",
  statusMonitor: "Status",
  applications: "Applications",
  passwords: "Password manager",
  passwordApp: "Application",
  addPassword: "Add password",
  editPassword: "Edit password",
  searchPasswords: "Search applications or accounts",
  noPasswords: "No application passwords saved.",
  noPasswordMatches: "No matching passwords.",
  passwordManagerHint:
    "Store sign-in information for your apps. Change the password in the application itself.",
  passwordVaultDisabled:
    "Configure a persistent Nexus encryption key to save and reveal passwords.",
  passwordVaultInvalid:
    "The saved password could not be decrypted. Check the configured encryption key.",
  passwordMissing: "This password entry no longer exists.",
  keepPassword: "Leave blank to keep the saved password.",
  revealPassword: "Show password",
  hidePassword: "Hide password",
  copyPassword: "Copy password",
  passwordCopied: "Password copied.",
  passwordCopyFailed:
    "Clipboard unavailable. You can select and copy the password.",
  deletePassword: "Delete password",
  confirmDeletePassword: "Delete this saved password from Nexus?",
  passwordUpdated: "Updated",
  catalog: "Catalog",
  deployments: "Deployments",
  aiGateway: "Model gateway",
  lmstudio: "LM Studio",
  workflows: "Workflows",
  networkRules: "Network rules",
  nodes: "Nodes",
  compute: "GPU & tasks",
  audit: "Audit log",
  administrator: "Administrator",
  operator: "Operator",
  requestRateLimited: "Too many requests. Try again shortly.",
  permissionDenied: "Your role does not permit this action.",
  developer: "Developer",
  viewer: "Viewer",
  oidcSignIn: "Sign in with your identity provider",
  oidcFailed:
    "External sign-in was unsuccessful. Check your account access and try again.",
  languageLabel: "Language",
  themeLabel: "Theme",
  themeSystem: "System",
  themeLight: "Light",
  themeDark: "Dark",
  summaryApps: "Registered apps",
  summaryOnline: "Online",
  summaryIssues: "Issues",
  checking: "Checking status",
  operational: "Operational",
  unavailable: "Unavailable",
  refresh: "Refresh status",
  lastChecked: "Last checked",
  hostMetrics: "System resources",
  hostScope: "Metrics from the host running Nexus",
  containerScope: "Metrics visible to the Nexus container",
  cpu: "CPU",
  memory: "Memory",
  disk: "Disk",
  network: "Network",
  incoming: "Received",
  outgoing: "Sent",
  optional: "Optional",
  loading: "Loading",
  noApps: "No applications registered.",
  noEvents: "No audit events yet.",
  register: "Register application",
  editApp: "Edit application",
  edit: "Edit",
  remove: "Unregister",
  confirmRemove: "Remove the application registration from Nexus?",
  save: "Save",
  cancel: "Cancel",
  name: "Name",
  type: "Type",
  external: "External service",
  docker: "Docker container",
  container: "Container",
  choose: "Select a container",
  dockerDisabled: "Docker access is disabled on this instance.",
  noContainers: "No authorized containers are available.",
  webUi: "Web UI URL",
  probeUrl: "Health check URL",
  probeHint: "Use an exact URL from the server’s probe allowlist.",
  open: "Open",
  actions: "Actions",
  status: "Status",
  health: "Health",
  checked: "Checked",
  start: "Start",
  stop: "Stop",
  restart: "Restart",
  logs: "Logs",
  close: "Close",
  noLogs: "The container returned no log lines.",
  logsTruncated: "Output reached the log limit.",
  online: "Online",
  offline: "Offline",
  running: "Running",
  stopped: "Stopped",
  paused: "Paused",
  restarting: "Restarting",
  missing: "Missing",
  unknown: "Unknown",
  healthy: "Healthy",
  unhealthy: "Unhealthy",
  starting: "Starting",
  unreachable: "Unreachable",
  time: "Time",
  actor: "Actor",
  action: "Action",
  subject: "Application",
  outcome: "Outcome",
  success: "Success",
  failed: "Failed",
  denied: "Denied",
  pending: "Pending",
  initialize:
    "Initialize an administrator with the command in the setup guide.",
  wrongLogin: "Incorrect username or password.",
  rateLimited: "Wait one minute before trying again.",
  disallowedProbe: "This health URL is outside the server’s probe allowlist.",
  duplicate: "This name or Docker container is already registered.",
  invalid:
    "Check the form values and use HTTP(S) URLs without credentials, a query or a fragment.",
  containerDenied: "The container is outside the Nexus management scope.",
  operationUnavailable:
    "The application’s current state does not allow this operation.",
  requestFailed: "The request failed. Try again.",
  dockerUnavailable: "The Docker engine cannot be reached.",
  catalogManaged:
    "Use the deployment controls to modify or remove this catalog application.",
  deploymentConflict:
    "Another application or deployment already uses this name.",
  deploymentBusy:
    "Another operation is already in progress for this deployment.",
  versionUnchanged: "Choose a different pinned version.",
  composeUnavailable: "The local Docker CLI and Compose plugin are required.",
  aiDuplicate: "An AI configuration already uses this name or identifier.",
  aiTargetDenied: "The service address is outside the configured AI allowlist.",
  providerBaseRequired: "This provider requires an explicit API base URL.",
  providerInUse:
    "Remove registered model routes before changing this provider’s type or API base.",
  aiVaultDisabled: "Configure a persistent Nexus encryption key first.",
  aiVaultInvalid: "The stored provider credential could not be decrypted.",
  litellmDisabled: "Configure the private LiteLLM endpoint and admin key.",
  litellmUnreachable: "LiteLLM could not be reached.",
  litellmRejected: "LiteLLM rejected the request.",
  comfyNotQueued: "Only queued runs can be canceled safely.",
  comfyInUse: "Items referenced by saved workflow runs cannot be removed.",
  comfyUnreachable: "The ComfyUI server could not be reached.",
  comfyRejected: "ComfyUI rejected the request.",
  lmstudioMissing: "The LM Studio instance does not exist.",
  lmstudioUnreachable: "The LM Studio server could not be reached.",
  lmstudioAuthFailed: "LM Studio rejected the API token.",
  lmstudioRuntimeMemory:
    "LM Studio reported insufficient VRAM or system memory.",
  lmstudioRejected: "LM Studio rejected the request.",
  lmstudioResponse: "LM Studio returned an unexpected response.",
  networkDisabled:
    "Enable the network Compose configuration and Docker access.",
  networkRevisionConflict:
    "The network configuration changed. Reload the active policy and retry.",
  networkRecoveryPending:
    "Recovery is pending. Restore the previous effective configuration first.",
  networkUninitialized:
    "Network configuration files are unavailable. Check volume permissions and retry.",
  networkPolicyInvalid: "Network policy validation failed.",
  networkEngineMissing:
    "The authorized network engine container is not running.",
  networkEngineRejected:
    "The network engine rejected the candidate configuration.",
  networkRolledBack:
    "Apply failed and the previous configuration was restored.",
  networkRecoveryFailed:
    "Apply failed and automatic recovery is pending. Retry recovery once the engine is available.",
  nodesDisabled: "Enable the HTTPS node gateway before enrolling nodes.",
  nodeMissing: "The registered node was not found.",
  nodeOffline: "The node is offline or its identity was revoked.",
  nodeBusy: "Wait for the node's current operation to finish.",
  nodeForbidden:
    "This action or container is outside the node's granted capabilities.",
  nodeOperationMissing: "The node operation was not found.",
  nodeInviteUnavailable: "This invitation can no longer be revoked.",
  nodeRevoked: "Revoked nodes cannot enter or leave maintenance mode.",
  containerStateInvalid:
    "The container's current state does not allow this action.",
  computeDisabled: "Configure at least one compute executor first.",
  computeExecutorMissing:
    "No configured executor supports this workload, model and placement.",
  computeModelUnmanaged: "This model was not loaded by the scheduler.",
  computeQueueRequired: "No compatible resource is immediately available.",
  computeJobMissing: "The compute task does not exist.",
  computeJobFinished: "This compute task has already finished.",
  computeModelUnavailable: "The configured model is not ready in the router.",
  computeModelBusy: "The router has not confirmed that the model is idle.",
  computeModelTimeout: "The backend did not confirm the requested model state.",
  computeRuntimeMemory: "The backend reported insufficient memory.",
  computeBackendUnreachable: "The compute backend could not be reached.",
  computeBackendRejected: "The compute backend rejected the request.",
  computeBackendResponse:
    "The compute backend returned an unexpected response.",
  oidcDisabled: "External sign-in is not configured.",
  oidcUnavailable: "External sign-in is temporarily unavailable.",
  fetching: "Working…",
  monitorAllUp: "All systems operational",
  monitorPartialOutage: "Service disruption detected",
  monitorDegraded: "Degraded performance detected",
  monitorNoData: "Awaiting health checks",
  monitorEmpty: "No applications registered to monitor.",
  monitorCheckNow: "Check now",
  monitorChecking: "Checking…",
  monitorIntervalLabel: "Auto-check",
  monitorManualOnly: "Manual checks only",
  monitorOverallUptime: "Overall uptime",
  monitorOperational: "Operational",
  monitorAvgLatency: "Avg response",
  monitorCurrentLatency: "Response",
  monitorP95Latency: "P95",
  monitorUptime24h: "Uptime (24h)",
  monitorUptime30d: "Uptime (30d)",
  monitorHeartbeats: "Heartbeat history",
  monitorLatencyChart: "Response time",
  monitorIncidents: "Incidents",
  monitorNoIncidents: "No incidents recorded in this window.",
  monitorNoLatency: "No response time samples in this window.",
  monitorOngoing: "Ongoing",
  monitorResolved: "Resolved",
  monitorStarted: "Started",
  monitorEnded: "Ended",
  monitorDuration: "Duration",
  monitorReason: "Details",
  monitorUp: "Up",
  monitorDegradedStatus: "Degraded",
  monitorDown: "Down",
  monitorUnknown: "Unknown",
  monitorFilterAll: "All",
  monitorFilterUp: "Up",
  monitorFilterIssues: "Issues",
  monitorSearchPlaceholder: "Filter services…",
  monitorNoMatches: "No matching services.",
  monitorSelectHint: "Select a service to inspect its history.",
  monitorWindow1h: "1h",
  monitorWindow24h: "24h",
  monitorWindow7d: "7d",
  monitorWindow30d: "30d",
  monitorChecksCount: "checks",
};

type Copy = keyof typeof english;
const chinese: Record<Copy, string> = {
  controlPlane: "控制平面",
  signIn: "登录",
  username: "用户名",
  password: "密码",
  signOut: "退出登录",
  overview: "总览",
  statusMonitor: "运行状态",
  applications: "应用",
  passwords: "密码管理器",
  passwordApp: "应用名称",
  addPassword: "添加密码",
  editPassword: "编辑密码",
  searchPasswords: "搜索应用或账号",
  noPasswords: "尚未保存应用密码。",
  noPasswordMatches: "未找到匹配的密码记录。",
  passwordManagerHint:
    "集中保存应用登录信息。修改应用自身的密码请到对应应用操作。",
  passwordVaultDisabled: "请配置 Nexus 持久加密密钥后保存或查看密码。",
  passwordVaultInvalid: "无法解密已保存的密码，请检查加密密钥。",
  passwordMissing: "该密码记录已不存在。",
  keepPassword: "留空则保留已保存的密码。",
  revealPassword: "显示密码",
  hidePassword: "隐藏密码",
  copyPassword: "复制密码",
  passwordCopied: "密码已复制。",
  passwordCopyFailed: "无法访问剪贴板，可选中密码手动复制。",
  deletePassword: "删除密码",
  confirmDeletePassword: "从 Nexus 删除这条密码记录？",
  passwordUpdated: "更新时间",
  catalog: "应用目录",
  deployments: "部署",
  aiGateway: "模型网关",
  lmstudio: "LM Studio",
  workflows: "工作流",
  networkRules: "网络规则",
  nodes: "节点",
  compute: "GPU 与任务",
  audit: "审计日志",
  administrator: "管理员",
  operator: "运维人员",
  requestRateLimited: "请求过于频繁，请稍后重试。",
  permissionDenied: "当前角色无权执行此操作。",
  developer: "开发人员",
  viewer: "观察者",
  oidcSignIn: "使用身份提供商登录",
  oidcFailed: "外部登录失败。请检查账号权限后重试。",
  languageLabel: "语言",
  themeLabel: "主题",
  themeSystem: "跟随系统",
  themeLight: "浅色",
  themeDark: "深色",
  summaryApps: "已注册应用",
  summaryOnline: "在线运行",
  summaryIssues: "异常 / 离线",
  checking: "正在检查状态",
  operational: "运行正常",
  unavailable: "暂不可用",
  refresh: "刷新状态",
  lastChecked: "最近检查",
  hostMetrics: "系统资源",
  hostScope: "运行 Nexus 的主机指标",
  containerScope: "Nexus 容器可见的运行环境指标",
  cpu: "CPU",
  memory: "内存",
  disk: "磁盘",
  network: "网络",
  incoming: "接收",
  outgoing: "发送",
  optional: "可选",
  loading: "正在加载",
  noApps: "还没有注册应用。",
  noEvents: "暂无审计事件。",
  register: "注册应用",
  editApp: "编辑应用",
  edit: "编辑",
  remove: "取消注册",
  confirmRemove: "从 Nexus 移除这条应用注册记录？",
  save: "保存",
  cancel: "取消",
  name: "名称",
  type: "类型",
  external: "外部服务",
  docker: "Docker 容器",
  container: "容器",
  choose: "选择容器",
  dockerDisabled: "当前 Nexus 实例未启用 Docker 访问。",
  noContainers: "没有可注册的已授权容器。",
  webUi: "原生界面网址",
  probeUrl: "健康检查网址",
  probeHint: "填写服务端允许列表中的完整网址。",
  open: "打开",
  actions: "操作",
  status: "状态",
  health: "健康",
  checked: "检查时间",
  start: "启动",
  stop: "停止",
  restart: "重启",
  logs: "日志",
  close: "关闭",
  noLogs: "容器没有返回日志。",
  logsTruncated: "输出已达到日志读取上限。",
  online: "在线",
  offline: "离线",
  running: "运行中",
  stopped: "已停止",
  paused: "已暂停",
  restarting: "正在重启",
  missing: "容器已移除",
  unknown: "未知",
  healthy: "健康",
  unhealthy: "异常",
  starting: "启动中",
  unreachable: "无法连接",
  time: "时间",
  actor: "操作者",
  action: "事件",
  subject: "应用",
  outcome: "结果",
  success: "成功",
  failed: "失败",
  denied: "已拒绝",
  pending: "待确认",
  initialize: "请先按照部署指南初始化本地管理员。",
  wrongLogin: "用户名或密码错误。",
  rateLimited: "请等待一分钟再试。",
  disallowedProbe: "该健康检查网址未列入服务端允许列表。",
  duplicate: "此名称或容器已注册。",
  invalid: "请检查表单，并使用不带凭据、查询参数或片段的 HTTP(S) 网址。",
  containerDenied: "该容器不在 Nexus 的授权范围内。",
  operationUnavailable: "当前应用状态无法执行此操作。",
  requestFailed: "请求失败，请重试。",
  dockerUnavailable: "无法连接 Docker 引擎。",
  catalogManaged: "请前往部署页面修改或移除该目录应用。",
  deploymentConflict: "已有其他应用或部署使用了该名称。",
  deploymentBusy: "该部署当前已有操作正在进行，请稍后重试。",
  versionUnchanged: "请选择与当前不同的固定版本。",
  composeUnavailable: "需要本地 Docker CLI 与 Compose 插件。",
  aiDuplicate: "已有其他 AI 配置使用了该名称或标识。",
  aiTargetDenied: "该服务地址不在当前配置的 AI 允许列表中。",
  providerBaseRequired: "此类服务商必须填写明确的 API 基础地址。",
  providerInUse: "修改此服务商的类型或基础地址前，请先移除已绑定的模型路由。",
  aiVaultDisabled: "请先配置持久化的 Nexus 加密密钥。",
  aiVaultInvalid: "无法解密已保存的服务商凭据，请核对加密密钥。",
  litellmDisabled: "请先配置内部 LiteLLM 地址与管理员密钥。",
  litellmUnreachable: "无法连接到 LiteLLM 服务。",
  litellmRejected: "LiteLLM 拒绝了该请求。",
  comfyNotQueued: "仅处于排队状态的工作流可安全取消。",
  comfyInUse: "已被历史运行记录引用的条目无法删除。",
  comfyUnreachable: "无法连接到 ComfyUI 服务。",
  comfyRejected: "ComfyUI 拒绝了该请求。",
  lmstudioMissing: "找不到此 LM Studio 实例。",
  lmstudioUnreachable: "无法连接到 LM Studio 服务。",
  lmstudioAuthFailed: "LM Studio 拒绝了当前 API 令牌。",
  lmstudioRuntimeMemory: "LM Studio 报告显存或系统内存不足。",
  lmstudioRejected: "LM Studio 拒绝了该请求。",
  lmstudioResponse: "LM Studio 返回了意外响应。",
  networkDisabled: "请先启用网络管理 Compose 配置与 Docker 访问。",
  networkRevisionConflict: "网络配置版本已变更，请刷新当前生效策略后重试。",
  networkRecoveryPending: "当前有待完成的恢复操作，请先恢复上一份有效配置。",
  networkUninitialized: "网络配置文件不可用，请检查卷权限后重试。",
  networkPolicyInvalid: "网络策略校验未通过。",
  networkEngineMissing: "已授权的网络引擎容器未在运行。",
  networkEngineRejected: "网络引擎拒绝了候选配置。",
  networkRolledBack: "应用配置失败，已自动回滚至上一份有效配置。",
  networkRecoveryFailed: "应用失败且自动恢复挂起，请在网络引擎可用后重试恢复。",
  nodesDisabled: "请先启用 HTTPS 节点网关。",
  nodeMissing: "找不到此注册节点。",
  nodeOffline: "节点已离线或身份已撤销。",
  nodeBusy: "请等待此节点的当前操作完成。",
  nodeForbidden: "此操作或容器不在节点的授权范围内。",
  nodeOperationMissing: "找不到此节点操作。",
  nodeInviteUnavailable: "此邀请码已无法撤销。",
  nodeRevoked: "已撤销的节点无法切换维护模式。",
  containerStateInvalid: "容器当前状态不支持该操作。",
  computeDisabled: "请先配置至少一个计算执行器。",
  computeExecutorMissing:
    "没有已配置的执行器支持当前任务类型、模型与节点要求。",
  computeModelUnmanaged: "该模型不是由调度器加载的，无法自动卸载。",
  computeQueueRequired: "当前没有可立即分配的计算资源。",
  computeJobMissing: "找不到此计算任务。",
  computeJobFinished: "该计算任务已处于终态。",
  computeModelUnavailable: "目标模型在推理路由中尚未就绪。",
  computeModelBusy: "推理路由尚未确认该模型处于空闲状态。",
  computeModelTimeout: "推理后端未在超时前确认模型状态。",
  computeRuntimeMemory: "推理后端报告显存或内存不足。",
  computeBackendUnreachable: "无法连接到计算后端。",
  computeBackendRejected: "计算后端拒绝了该请求。",
  computeBackendResponse: "计算后端返回了意外响应。",
  oidcDisabled: "当前未配置外部身份提供商登录。",
  oidcUnavailable: "外部身份提供商暂不可用。",
  fetching: "正在处理…",
  monitorAllUp: "所有服务运行正常",
  monitorPartialOutage: "检测到服务中断",
  monitorDegraded: "检测到服务降级",
  monitorNoData: "等待健康检查数据",
  monitorEmpty: "尚未注册任何可监控的应用。",
  monitorCheckNow: "立即检测",
  monitorChecking: "正在检测…",
  monitorIntervalLabel: "自动巡检",
  monitorManualOnly: "仅手动检测",
  monitorOverallUptime: "综合可用率",
  monitorOperational: "正常运行",
  monitorAvgLatency: "平均响应",
  monitorCurrentLatency: "当前响应",
  monitorP95Latency: "P95 延迟",
  monitorUptime24h: "24 小时可用率",
  monitorUptime30d: "30 天可用率",
  monitorHeartbeats: "心跳记录",
  monitorLatencyChart: "响应耗时趋势",
  monitorIncidents: "异常事件",
  monitorNoIncidents: "该时间窗口内无异常中断记录。",
  monitorNoLatency: "该时间窗口内暂无响应耗时样本。",
  monitorOngoing: "进行中",
  monitorResolved: "已恢复",
  monitorStarted: "开始时间",
  monitorEnded: "恢复时间",
  monitorDuration: "持续时长",
  monitorReason: "详情",
  monitorUp: "正常",
  monitorDegradedStatus: "降级",
  monitorDown: "离线",
  monitorUnknown: "未知",
  monitorFilterAll: "全部",
  monitorFilterUp: "正常",
  monitorFilterIssues: "异常",
  monitorSearchPlaceholder: "筛选服务…",
  monitorNoMatches: "未找到匹配的服务。",
  monitorSelectHint: "选择一个服务查看详细监控历史。",
  monitorWindow1h: "1 小时",
  monitorWindow24h: "24 小时",
  monitorWindow7d: "7 天",
  monitorWindow30d: "30 天",
  monitorChecksCount: "次检测",
};

export const t = (key: Copy) => (language === "zh-CN" ? chinese : english)[key];

const errors: Partial<Record<string, Copy>> = {
  admin_not_initialized: "initialize",
  invalid_credentials: "wrongLogin",
  login_rate_limited: "rateLimited",
  api_rate_limited: "requestRateLimited",
  permission_denied: "permissionDenied",
  health_target_not_allowed: "disallowedProbe",
  application_duplicate: "duplicate",
  invalid_request: "invalid",
  container_not_authorized: "containerDenied",
  operation_unavailable: "operationUnavailable",
  docker_disabled: "dockerDisabled",
  docker_unreachable: "dockerUnavailable",
  catalog_managed: "catalogManaged",
  deployment_conflict: "deploymentConflict",
  deployment_busy: "deploymentBusy",
  version_unchanged: "versionUnchanged",
  compose_unavailable: "composeUnavailable",
  ai_duplicate: "aiDuplicate",
  ai_target_not_allowed: "aiTargetDenied",
  provider_base_required: "providerBaseRequired",
  provider_in_use: "providerInUse",
  ai_vault_disabled: "aiVaultDisabled",
  ai_vault_invalid: "aiVaultInvalid",
  password_vault_disabled: "passwordVaultDisabled",
  password_vault_invalid: "passwordVaultInvalid",
  password_missing: "passwordMissing",
  litellm_disabled: "litellmDisabled",
  litellm_unreachable: "litellmUnreachable",
  litellm_rejected: "litellmRejected",
  comfy_not_queued: "comfyNotQueued",
  comfy_in_use: "comfyInUse",
  comfy_unreachable: "comfyUnreachable",
  comfy_rejected: "comfyRejected",
  lmstudio_instance_missing: "lmstudioMissing",
  lmstudio_unreachable: "lmstudioUnreachable",
  lmstudio_auth_failed: "lmstudioAuthFailed",
  lmstudio_runtime_memory: "lmstudioRuntimeMemory",
  lmstudio_rejected: "lmstudioRejected",
  lmstudio_response: "lmstudioResponse",
  network_disabled: "networkDisabled",
  network_revision_conflict: "networkRevisionConflict",
  network_recovery_pending: "networkRecoveryPending",
  network_uninitialized: "networkUninitialized",
  network_policy_invalid: "networkPolicyInvalid",
  network_engine_missing: "networkEngineMissing",
  network_engine_rejected: "networkEngineRejected",
  network_rolled_back: "networkRolledBack",
  network_recovery_failed: "networkRecoveryFailed",
  nodes_disabled: "nodesDisabled",
  node_missing: "nodeMissing",
  node_offline: "nodeOffline",
  node_busy: "nodeBusy",
  node_operation_forbidden: "nodeForbidden",
  node_operation_missing: "nodeOperationMissing",
  node_invitation_unavailable: "nodeInviteUnavailable",
  node_revoked: "nodeRevoked",
  container_state_invalid: "containerStateInvalid",
  compute_disabled: "computeDisabled",
  compute_executor_missing: "computeExecutorMissing",
  compute_model_unmanaged: "computeModelUnmanaged",
  compute_queue_required: "computeQueueRequired",
  compute_job_missing: "computeJobMissing",
  compute_job_finished: "computeJobFinished",
  compute_model_unavailable: "computeModelUnavailable",
  compute_model_busy: "computeModelBusy",
  compute_model_timeout: "computeModelTimeout",
  compute_runtime_memory: "computeRuntimeMemory",
  compute_backend_unreachable: "computeBackendUnreachable",
  compute_backend_rejected: "computeBackendRejected",
  compute_backend_response: "computeBackendResponse",
  oidc_disabled: "oidcDisabled",
  oidc_unavailable: "oidcUnavailable",
};

const detailCodes = new Set([
  "litellm_rejected",
  "comfy_rejected",
  "lmstudio_rejected",
  "lmstudio_auth_failed",
  "compute_backend_rejected",
  "network_policy_invalid",
  "network_engine_missing",
  "network_engine_rejected",
  "network_rolled_back",
  "network_upstream_unreachable",
  "network_proxy_unreachable",
]);

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    const key = errors[error.code];
    if (detailCodes.has(error.code) && error.message) {
      if (language === "zh-CN" && key) return `${t(key)}（${error.message}）`;
      return error.message;
    }
    if (key) return t(key);
    if (error.message) return error.message;
  }
  return t("requestFailed");
}

export function formatDateTime(value: string): string {
  return new Intl.DateTimeFormat(language, {
    dateStyle: "short",
    timeStyle: "medium",
  }).format(new Date(value));
}
