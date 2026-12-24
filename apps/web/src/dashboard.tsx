import { useQueries, useQuery } from "@tanstack/react-query";
import { Component, lazy, Suspense, useEffect, useState } from "react";
import type { ComponentType, ReactNode } from "react";
import { api } from "./api";
import type {
  Account,
  RegisteredApp,
  ServiceStatus,
  SystemMetrics,
} from "./api";
import { ApplicationTable } from "./apps";
import type { StatusQueries } from "./apps";
import { CommandPalette, CommandPaletteTrigger } from "./command_palette";
import { Brand, ErrorBanner, Timestamp } from "./common";
import {
  language,
  setLanguage,
  setTheme,
  t,
  useLanguage,
  useTheme,
} from "./copy";
import type { Language, Theme } from "./copy";
import { MetricHistoryPanel } from "./metric_charts";

function lazyView<P extends object>(load: () => Promise<ComponentType<P>>) {
  return lazy(async () => ({ default: await load() }));
}

const AiGateway = lazyView(async () => (await import("./ai")).AiGateway);
const Alerts = lazyView(async () => (await import("./alerts")).Alerts);
const AppAuthConsole = lazyView(
  async () => (await import("./app_auth")).AppAuthConsole,
);
const Appearance = lazyView(
  async () => (await import("./appearance")).Appearance,
);
const AuditConsole = lazyView(
  async () => (await import("./audit")).AuditConsole,
);
const Backups = lazyView(async () => (await import("./backups")).Backups);
const Catalog = lazyView(async () => (await import("./catalog")).Catalog);
const Deployments = lazyView(
  async () => (await import("./catalog")).Deployments,
);
const Compute = lazyView(async () => (await import("./compute")).Compute);
const LmStudio = lazyView(async () => (await import("./lmstudio")).LmStudio);
const McpConsole = lazyView(async () => (await import("./mcp")).McpConsole);
const ModelInventory = lazyView(
  async () => (await import("./models")).ModelInventory,
);
const Network = lazyView(async () => (await import("./network")).Network);
const Nodes = lazyView(async () => (await import("./nodes")).Nodes);
const OllamaConsole = lazyView(
  async () => (await import("./ollama")).OllamaConsole,
);
const OpenListConsole = lazyView(
  async () => (await import("./openlist")).OpenListConsole,
);
const Passwords = lazyView(async () => (await import("./passwords")).Passwords);
const SecurityConsole = lazyView(
  async () => (await import("./security")).SecurityConsole,
);
const StatusMonitor = lazyView(
  async () => (await import("./status")).StatusMonitor,
);
const TavernSyncConsole = lazyView(
  async () => (await import("./tavern_sync")).TavernSyncConsole,
);
const Workflows = lazyView(async () => (await import("./workflows")).Workflows);

class ViewBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return (
        <div role="alert" className="error-banner">
          <p>{t("viewFailed")}</p>
          <button
            type="button"
            className="button"
            onClick={() => window.location.reload()}
          >
            {t("reloadPage")}
          </button>
        </div>
      );
    }
    return (
      <Suspense
        fallback={
          <p role="status" className="muted">
            {t("loading")}
          </p>
        }
      >
        {this.props.children}
      </Suspense>
    );
  }
}

export type View =
  | "overview"
  | "statusMonitor"
  | "alerts"
  | "applications"
  | "passwords"
  | "catalog"
  | "deployments"
  | "aiGateway"
  | "lmstudio"
  | "ollama"
  | "workflows"
  | "tavernSync"
  | "openlist"
  | "modelInventory"
  | "mcpGateway"
  | "networkRules"
  | "appAuth"
  | "nodes"
  | "compute"
  | "backups"
  | "appearance"
  | "security"
  | "audit";
const views: View[] = [
  "overview",
  "statusMonitor",
  "alerts",
  "applications",
  "passwords",
  "catalog",
  "deployments",
  "aiGateway",
  "lmstudio",
  "ollama",
  "workflows",
  "tavernSync",
  "openlist",
  "modelInventory",
  "mcpGateway",
  "networkRules",
  "appAuth",
  "nodes",
  "compute",
  "backups",
  "appearance",
  "security",
  "audit",
];
const viewPaths: Record<View, string> = {
  overview: "/",
  statusMonitor: "/status",
  alerts: "/alerts",
  applications: "/applications",
  passwords: "/passwords",
  catalog: "/catalog",
  deployments: "/deployments",
  aiGateway: "/ai-gateway",
  lmstudio: "/lmstudio",
  ollama: "/ollama",
  workflows: "/workflows",
  tavernSync: "/tavern-sync",
  openlist: "/openlist",
  modelInventory: "/models",
  mcpGateway: "/mcp",
  networkRules: "/network",
  appAuth: "/app-auth",
  nodes: "/nodes",
  compute: "/gpu",
  backups: "/backups",
  appearance: "/appearance",
  security: "/security",
  audit: "/audit",
};

function viewFromPath(pathname: string): View {
  const normalized = pathname.replace(/\/+$/, "") || "/";
  const match = views.find((item) => viewPaths[item] === normalized);
  return match ?? "overview";
}

function formatNumber(value: number): string {
  return new Intl.NumberFormat(language, { maximumFractionDigits: 1 }).format(
    value,
  );
}

function formatBytes(bytes: number): string {
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let index = 0;
  while (bytes >= 1024 && index < units.length - 1) {
    bytes /= 1024;
    index += 1;
  }
  return formatNumber(bytes) + " " + units[index];
}

function OverviewSummary({
  apps,
  statuses,
}: {
  apps: RegisteredApp[];
  statuses: StatusQueries;
}) {
  let online = 0;
  let issues = 0;
  for (const query of statuses) {
    const status = query?.data;
    if (!status) continue;
    const isIssue =
      status.state === "offline" ||
      status.state === "missing" ||
      status.health === "unhealthy" ||
      status.health === "unreachable";
    if (isIssue) {
      issues += 1;
    } else if (status.state === "online" || status.state === "running") {
      online += 1;
    }
  }
  return (
    <section className="summary-grid" aria-label={t("overview")}>
      <article className="resource-card">
        <h3>{t("summaryApps")}</h3>
        <p className="resource-value">{apps.length}</p>
      </article>
      <article className="resource-card">
        <h3>{t("summaryOnline")}</h3>
        <p className="resource-value">{online}</p>
      </article>
      <article className="resource-card">
        <h3>{t("summaryIssues")}</h3>
        <p className="resource-value">{issues}</p>
      </article>
    </section>
  );
}

function ResourceCards({ data }: { data: SystemMetrics }) {
  const { cpu_percent, memory, disk, network } = data;
  const metrics = [
    {
      label: t("cpu"),
      value: cpu_percent === null ? "—" : formatNumber(cpu_percent) + "%",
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
  const [selectedView, setView] = useState<View>(() =>
    viewFromPath(window.location.pathname),
  );
  const [paletteOpen, setPaletteOpen] = useState(false);
  const administrator = account.role === "administrator";
  const allowedViews = administrator
    ? views
    : views.filter(
        (item) =>
          item === "overview" ||
          item === "statusMonitor" ||
          item === "alerts" ||
          item === "applications" ||
          item === "appAuth" ||
          item === "modelInventory" ||
          item === "nodes" ||
          item === "security" ||
          (item === "compute" && account.role === "developer"),
      );
  const view = allowedViews.includes(selectedView) ? selectedView : "overview";
  const currentLanguage = useLanguage();
  const currentTheme = useTheme();
  useEffect(() => {
    const onPopState = () => setView(viewFromPath(window.location.pathname));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);
  function navigate(next: View) {
    setView(next);
    const target = viewPaths[next];
    if (window.location.pathname !== target) {
      window.history.pushState(null, "", target);
    }
  }
  const showApplications = view === "overview" || view === "applications";
  const applications = useQuery({
    queryKey: ["apps"],
    queryFn: ({ signal }) => api<RegisteredApp[]>("/apps", { signal }),
    enabled: showApplications || view === "passwords",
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

  return (
    <div className="console">
      <aside className="sidebar">
        <Brand />
        <CommandPaletteTrigger onOpen={() => setPaletteOpen(true)} />
        <nav aria-label="Nexus">
          {allowedViews.map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => navigate(item)}
              aria-current={item === view ? "page" : undefined}
            >
              {t(item)}
            </button>
          ))}
        </nav>
        <div className="sidebar-prefs">
          <select
            aria-label={t("languageLabel")}
            value={currentLanguage}
            onChange={(event) => setLanguage(event.target.value as Language)}
          >
            <option value="en">English</option>
            <option value="zh-CN">简体中文</option>
          </select>
          <select
            aria-label={t("themeLabel")}
            value={currentTheme}
            onChange={(event) => setTheme(event.target.value as Theme)}
          >
            <option value="system">{t("themeSystem")}</option>
            <option value="light">{t("themeLight")}</option>
            <option value="dark">{t("themeDark")}</option>
          </select>
        </div>
        <div className="sidebar-account">
          <div>
            <strong>{account.username}</strong>
            <small>{t(account.role)}</small>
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
            {applications.data && (
              <OverviewSummary apps={apps} statuses={statuses} />
            )}
            {system.isPending && (
              <p role="status" className="muted">
                {t("loading")}
              </p>
            )}
            {system.isError && <ErrorBanner error={system.error} />}
            {system.data && <ResourceCards data={system.data} />}
            <MetricHistoryPanel mode="host" />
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
                editable={view === "applications" && administrator}
                operable={
                  view === "applications" &&
                  (administrator || account.role === "operator")
                }
              />
            )}
          </>
        )}
        <ViewBoundary key={view}>
          {view === "statusMonitor" && (
            <StatusMonitor
              operable={administrator || account.role === "operator"}
            />
          )}
          {view === "alerts" && <Alerts administrator={administrator} />}
          {view === "passwords" && <Passwords apps={apps} />}
          {view === "catalog" && (
            <Catalog onQueued={() => navigate("deployments")} />
          )}
          {view === "deployments" && <Deployments />}
          {view === "aiGateway" && <AiGateway />}
          {view === "lmstudio" && <LmStudio />}
          {view === "ollama" && <OllamaConsole />}
          {view === "workflows" && <Workflows />}
          {view === "tavernSync" && <TavernSyncConsole />}
          {view === "openlist" && <OpenListConsole />}
          {view === "modelInventory" && (
            <ModelInventory administrator={administrator} />
          )}
          {view === "mcpGateway" && <McpConsole />}
          {view === "networkRules" && <Network />}
          {view === "appAuth" && (
            <AppAuthConsole administrator={administrator} />
          )}
          {view === "nodes" && <Nodes administrator={administrator} />}
          {view === "compute" && <Compute administrator={administrator} />}
          {view === "backups" && <Backups />}
          {view === "appearance" && <Appearance />}
          {view === "security" && (
            <SecurityConsole administrator={administrator} />
          )}
          {view === "audit" && <AuditConsole />}
        </ViewBoundary>
      </main>
      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        allowedViews={allowedViews}
        currentView={view}
        onNavigate={navigate}
        onSignOut={onSignOut}
        canOperateMonitor={administrator || account.role === "operator"}
      />
    </div>
  );
}
