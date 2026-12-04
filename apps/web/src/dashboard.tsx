import { useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "./api";
import type {
  Account,
  Activity,
  RegisteredApp,
  ServiceStatus,
  SystemMetrics,
} from "./api";
import { ApplicationTable } from "./apps";
import { AiGateway } from "./ai";
import { Catalog, Deployments } from "./catalog";
import { Badge, Brand, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";
import { Network } from "./network";
import { Workflows } from "./workflows";

type View =
  | "overview"
  | "applications"
  | "catalog"
  | "deployments"
  | "aiGateway"
  | "workflows"
  | "networkRules"
  | "audit";
const views: View[] = [
  "overview",
  "applications",
  "catalog",
  "deployments",
  "aiGateway",
  "workflows",
  "networkRules",
  "audit",
];
const numberFormat = new Intl.NumberFormat(language, {
  maximumFractionDigits: 1,
});

function formatBytes(bytes: number): string {
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let index = 0;
  while (bytes >= 1024 && index < units.length - 1) {
    bytes /= 1024;
    index += 1;
  }
  return numberFormat.format(bytes) + " " + units[index];
}

function ResourceCards({ data }: { data: SystemMetrics }) {
  const { cpu_percent, memory, disk, network } = data;
  const metrics = [
    {
      label: t("cpu"),
      value:
        cpu_percent === null ? "—" : numberFormat.format(cpu_percent) + "%",
      foot: null,
      percent: cpu_percent,
    },
    {
      label: t("memory"),
      value: formatBytes(memory.used_bytes),
      foot: formatBytes(memory.total_bytes),
      percent: (memory.used_bytes / memory.total_bytes) * 100,
    },
    {
      label: t("disk"),
      value: formatBytes(disk.used_bytes),
      foot: formatBytes(disk.total_bytes),
      percent: (disk.used_bytes / disk.total_bytes) * 100,
    },
  ];
  return (
    <section aria-labelledby="resources-title">
      <div className="section-header">
        <div>
          <h2 id="resources-title">{t("hostMetrics")}</h2>
          <p className="muted">
            {data.operating_system} ·{" "}
            {t(data.scope === "container" ? "containerScope" : "hostScope")}
          </p>
        </div>
        <span className="muted metric-time">
          {t("checked")} <Timestamp value={data.sampled_at} />
        </span>
      </div>
      <div className="resource-grid">
        {metrics.map((metric) => (
          <article className="resource-card" key={metric.label}>
            <h3>{metric.label}</h3>
            <p className="resource-value">{metric.value}</p>
            {metric.percent !== null && (
              <meter
                value={Math.min(100, metric.percent)}
                max={100}
                aria-label={metric.label}
              />
            )}
            {metric.foot && (
              <p className="muted resource-foot">{metric.foot}</p>
            )}
          </article>
        ))}
        <article className="resource-card">
          <h3>{t("network")}</h3>
          <p className="network-rate">
            <span>{t("incoming")}</span>
            <strong>
              {network ? formatBytes(network.rx_bytes_per_second) + "/s" : "—"}
            </strong>
          </p>
          <p className="network-rate">
            <span>{t("outgoing")}</span>
            <strong>
              {network ? formatBytes(network.tx_bytes_per_second) + "/s" : "—"}
            </strong>
          </p>
        </article>
      </div>
    </section>
  );
}

function AuditTable({ events }: { events: Activity[] }) {
  return (
    <section className="panel" aria-label={t("audit")}>
      {events.length === 0 ? (
        <p className="empty">{t("noEvents")}</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                {(
                  ["time", "actor", "action", "subject", "outcome"] as const
                ).map((key) => (
                  <th key={key} scope="col">
                    {t(key)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {events.map((event) => {
                const outcome = event.outcome;
                return (
                  <tr key={event.id}>
                    <td>
                      <Timestamp value={event.at} />
                    </td>
                    <td>{event.actor ?? "—"}</td>
                    <td className="mono">{event.action}</td>
                    <td>{event.subject ?? "—"}</td>
                    <td>
                      <Badge
                        tone={
                          outcome === "success"
                            ? "good"
                            : outcome === "pending"
                              ? "warn"
                              : "bad"
                        }
                      >
                        {outcome === "success" ||
                        outcome === "failed" ||
                        outcome === "denied" ||
                        outcome === "pending"
                          ? t(outcome)
                          : outcome}
                      </Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function Dashboard({
  account,
  onSignOut,
  signingOut,
  signOutError,
}: {
  account: Account;
  onSignOut: () => void;
  signingOut: boolean;
  signOutError: unknown;
}) {
  const [view, setView] = useState<View>("overview");
  const showApplications = view === "overview" || view === "applications";
  const applications = useQuery({
    queryKey: ["apps"],
    queryFn: ({ signal }) => api<RegisteredApp[]>("/apps", { signal }),
    enabled: showApplications,
  });
  const apps = applications.data ?? [];
  const statuses = useQueries({
    queries: (showApplications ? apps : []).map((app) => ({
      queryKey: ["app-status", app.id],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api<ServiceStatus>("/apps/" + app.id + "/status", { signal }),
      refetchInterval: 10000,
    })),
  });
  const system = useQuery({
    queryKey: ["system-status"],
    queryFn: ({ signal }) => api<SystemMetrics>("/system/status", { signal }),
    enabled: view === "overview",
    refetchInterval: 5000,
  });
  const audit = useQuery({
    queryKey: ["audit"],
    queryFn: ({ signal }) => api<Activity[]>("/audit", { signal }),
    enabled: view === "audit",
    staleTime: 0,
  });

  return (
    <div className="console">
      <aside className="sidebar">
        <Brand />
        <nav aria-label="Nexus">
          {views.map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => setView(item)}
              aria-current={item === view ? "page" : undefined}
            >
              {t(item)}
            </button>
          ))}
        </nav>
        <div className="sidebar-account">
          <div>
            <strong>{account.username}</strong>
            <small>{t("administrator")}</small>
          </div>
          <button
            className="button compact"
            type="button"
            onClick={onSignOut}
            disabled={signingOut}
          >
            {t("signOut")}
          </button>
        </div>
      </aside>
      <main className="workspace">
        <h1>{t(view)}</h1>
        {Boolean(signOutError) && <ErrorBanner error={signOutError} />}
        {view === "overview" && (
          <>
            {system.isPending && (
              <p role="status" className="muted">
                {t("loading")}
              </p>
            )}
            {system.isError && <ErrorBanner error={system.error} />}
            {system.data && <ResourceCards data={system.data} />}
          </>
        )}
        {showApplications && (
          <>
            {applications.isPending && (
              <p role="status" className="muted">
                {t("loading")}
              </p>
            )}
            {applications.isError && <ErrorBanner error={applications.error} />}
            {applications.data && (
              <ApplicationTable
                key={view}
                apps={apps}
                statuses={statuses}
                editable={view === "applications"}
              />
            )}
          </>
        )}
        {view === "catalog" && (
          <Catalog onQueued={() => setView("deployments")} />
        )}
        {view === "deployments" && <Deployments />}
        {view === "aiGateway" && <AiGateway />}
        {view === "workflows" && <Workflows />}
        {view === "networkRules" && <Network />}
        {view === "audit" && (
          <>
            {audit.isPending && (
              <p role="status" className="muted">
                {t("loading")}
              </p>
            )}
            {audit.isError && <ErrorBanner error={audit.error} />}
            {audit.data && <AuditTable events={audit.data} />}
          </>
        )}
      </main>
    </div>
  );
}
