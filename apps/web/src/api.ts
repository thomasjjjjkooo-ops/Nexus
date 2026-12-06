import type { components } from "@nexus/contracts";

type Schema = components["schemas"];
export type Account = Schema["Account"];
export type Activity = Schema["AuditEntry"];
export type AlertChannelInput = Schema["AlertChannelInput"];
export type AlertChannelView = Schema["AlertChannelView"];
export type AlertDeliveryView = Schema["AlertDeliveryView"];
export type AlertEvaluationResult = Schema["AlertEvaluationResult"];
export type AlertRuleInput = Schema["AlertRuleInput"];
export type AlertRuleView = Schema["AlertRuleView"];
export type AlertsOverview = Schema["AlertsOverview"];
export type AppearanceConfig = Schema["AppearanceConfig"];
export type AppearanceInput = Schema["AppearanceInput"];
export type AppInput = Schema["ApplicationInput"];
export type BackupRecordView = Schema["BackupRecordView"];
export type BackupScheduleInput = Schema["BackupScheduleInput"];
export type BackupScheduleView = Schema["BackupScheduleView"];
export type BackupStatusView = Schema["BackupStatusView"];
export type RemoteFileItem = Schema["RemoteFileItem"];
export type RemoteTestInput = Schema["RemoteTestInput"];
export type RemoteTestResult = Schema["RemoteTestResult"];
export type ContainerList = Schema["DockerContainers"];
export type ContainerStats = Schema["ContainerStats"];
export type HeartbeatPoint = Schema["HeartbeatPoint"];
export type LogOutput = Schema["LogOutput"];
export type MonitorCheckResult = Schema["MonitorCheckResult"];
export type MonitorIncident = Schema["MonitorIncident"];
export type MonitorOverview = Schema["MonitorOverview"];
export type MonitorStatus = ServiceMonitor["current_status"];
export type MonitorWindow = MonitorOverview["window"];
export type OllamaInspectView = Schema["OllamaInspectView"];
export type OllamaInstanceInput = Schema["OllamaInstanceInput"];
export type OllamaInstanceView = Schema["OllamaInstanceView"];
export type OllamaLoadResult = Schema["OllamaLoadResult"];
export type OllamaModelView = Schema["OllamaModelView"];
export type OllamaPullView = Schema["OllamaPullView"];
export type OllamaUnloadResult = Schema["OllamaUnloadResult"];
export type RegisteredApp = Schema["RegisteredApp"];
export type ServiceMonitor = Schema["ServiceMonitor"];
export type ServiceMonitorDetail = Schema["ServiceMonitorDetail"];
export type ServiceStatus = Schema["ServiceStatus"];
export type SystemMetrics = Schema["SystemMetrics"];
export type Operation = "start" | "stop" | "restart";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export async function api<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PUT" | "DELETE";
    body?: unknown;
    signal?: AbortSignal;
    timeoutMs?: number;
  } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const headers = new Headers();
  if (method !== "GET") headers.set("X-Nexus-Request", "1");
  if (options.body !== undefined)
    headers.set("Content-Type", "application/json");
  const timeout = AbortSignal.timeout(options.timeoutMs ?? 15000);
  const response = await fetch("/api/v1" + path, {
    method,
    headers,
    credentials: "same-origin",
    cache: "no-store",
    signal: options.signal
      ? AbortSignal.any([options.signal, timeout])
      : timeout,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (!response.ok) {
    const problem: Partial<Schema["ErrorResponse"]> = await response
      .json()
      .catch(() => ({}));
    throw new ApiError(
      response.status,
      problem?.error?.code ?? "",
      problem?.error?.message ?? "",
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export async function getAccount(signal: AbortSignal): Promise<Account | null> {
  try {
    return await api<Account>("/auth/me", { signal });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}
