import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "./api";
import type {
  HeartbeatPoint,
  MonitorCheckResult,
  MonitorIncident,
  MonitorOverview,
  MonitorStatus,
  MonitorWindow,
  ServiceMonitor,
  ServiceMonitorDetail,
} from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { formatDateTime, language, t } from "./copy";

const WINDOWS: MonitorWindow[] = ["1h", "24h", "7d", "30d"];
const BARS = 48;

type FilterMode = "all" | "up" | "issues";

function statusTone(status: MonitorStatus): "good" | "bad" | "warn" | "muted" {
  if (status === "up") return "good";
  if (status === "down") return "bad";
  if (status === "degraded") return "warn";
  return "muted";
}

function uptimeTone(value: number | null): "good" | "warn" | "bad" | "muted" {
  if (value === null) return "muted";
  if (value >= 99) return "good";
  if (value >= 95) return "warn";
  return "bad";
}

function statusLabel(status: MonitorStatus): string {
  switch (status) {
    case "up":
      return t("monitorUp");
    case "degraded":
      return t("monitorDegradedStatus");
    case "down":
      return t("monitorDown");
    default:
      return t("monitorUnknown");
  }
}

function windowLabel(window: MonitorWindow): string {
  switch (window) {
    case "1h":
      return t("monitorWindow1h");
    case "24h":
      return t("monitorWindow24h");
    case "7d":
      return t("monitorWindow7d");
    case "30d":
      return t("monitorWindow30d");
  }
}

function formatUptime(value: number | null): string {
  if (value === null) return "—";
  const formatted = new Intl.NumberFormat(language, {
    minimumFractionDigits: value === 100 || value === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(value);
  return formatted + "%";
}

function formatLatency(value: number | null): string {
  if (value === null) return "—";
  return (
    new Intl.NumberFormat(language, { maximumFractionDigits: 1 }).format(
      value,
    ) + " ms"
  );
}

function formatDuration(seconds: number): string {
  if (seconds < 1) return "< 1s";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const secs = seconds % 60;
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  if (minutes > 0) return `${minutes}m ${secs}s`;
  return `${secs}s`;
}

function describePoint(point: HeartbeatPoint): string {
  const parts = [formatDateTime(point.checked_at), statusLabel(point.status)];
  if (point.health !== "unknown") parts.push(t(point.health));
  if (point.latency_ms !== null) parts.push(`${point.latency_ms} ms`);
  return parts.join(" · ");
}

function HeartbeatBar({
  heartbeats,
  slots = BARS,
  interactive = false,
}: {
  heartbeats: HeartbeatPoint[];
  slots?: number;
  interactive?: boolean;
}) {
  const [hovered, setHovered] = useState<HeartbeatPoint | null>(null);
  const visible = heartbeats.slice(-slots);
  const padding = Math.max(0, slots - visible.length);
  const latest = visible[visible.length - 1] ?? null;

  return (
    <div className="heartbeat-wrap">
      <div
        className="heartbeat-bar"
        role="img"
        aria-label={
          latest
            ? `${t("monitorHeartbeats")}: ${describePoint(latest)}`
            : t("monitorHeartbeats")
        }
        onMouseLeave={interactive ? () => setHovered(null) : undefined}
      >
        {Array.from({ length: padding }, (_, index) => (
          <span
            key={"empty-" + index}
            className="heartbeat-pill"
            data-status="empty"
            aria-hidden="true"
          />
        ))}
        {visible.map((point, index) => {
          const text = describePoint(point);
          return (
            <span
              key={point.checked_at + "-" + index}
              className={
                interactive ? "heartbeat-pill interactive" : "heartbeat-pill"
              }
              data-status={point.status}
              title={text}
              tabIndex={interactive ? 0 : undefined}
              onMouseEnter={interactive ? () => setHovered(point) : undefined}
              onFocus={interactive ? () => setHovered(point) : undefined}
              onBlur={interactive ? () => setHovered(null) : undefined}
            />
          );
        })}
      </div>
      {interactive && (
        <p className="heartbeat-caption muted">
          {hovered
            ? describePoint(hovered)
            : latest
              ? `${t("lastChecked")}: ${describePoint(latest)}`
              : t("monitorNoData")}
        </p>
      )}
    </div>
  );
}

function LatencyChart({ series }: { series: HeartbeatPoint[] }) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const width = 640;
  const height = 180;
  const padLeft = 48;
  const padRight = 16;
  const padTop = 16;
  const padBottom = 26;
  const plotWidth = width - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;

  const numeric = series
    .map((point, index) =>
      point.latency_ms === null ? null : { index, value: point.latency_ms },
    )
    .filter((item): item is { index: number; value: number } => item !== null);

  if (series.length === 0 || numeric.length === 0) {
    return <p className="empty">{t("monitorNoLatency")}</p>;
  }

  const maxRaw = Math.max(...numeric.map((item) => item.value), 10);
  const maxVal = Math.ceil(maxRaw * 1.15);
  const midVal = Math.round(maxVal / 2);
  const xFor = (index: number) =>
    series.length === 1
      ? padLeft + plotWidth / 2
      : padLeft + (index / (series.length - 1)) * plotWidth;
  const yFor = (val: number) =>
    padTop + plotHeight - (Math.min(val, maxVal) / maxVal) * plotHeight;

  const segments: Array<Array<{ x: number; y: number }>> = [];
  let current: Array<{ x: number; y: number }> = [];
  series.forEach((point, index) => {
    if (point.latency_ms !== null) {
      current.push({ x: xFor(index), y: yFor(point.latency_ms) });
    } else if (current.length > 0) {
      segments.push(current);
      current = [];
    }
  });
  if (current.length > 0) segments.push(current);

  const baselineY = padTop + plotHeight;
  const safeIndex =
    activeIndex !== null && activeIndex < series.length ? activeIndex : null;
  const activePoint = safeIndex !== null ? series[safeIndex] : null;
  const firstTime = formatDateTime(series[0].checked_at);
  const lastTime = formatDateTime(series[series.length - 1].checked_at);

  return (
    <div className="latency-chart">
      <div className="latency-chart-meta muted">
        <span>
          {activePoint
            ? describePoint(activePoint)
            : `${series.length} ${t("monitorChecksCount")}`}
        </span>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="latency-svg"
        role="img"
        aria-label={t("monitorLatencyChart")}
        onMouseLeave={() => setActiveIndex(null)}
      >
        <defs>
          <linearGradient id="nexus-latency-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.28" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0.02" />
          </linearGradient>
        </defs>
        {[maxVal, midVal, 0].map((tick) => {
          const y = yFor(tick);
          return (
            <g key={tick}>
              <line
                x1={padLeft}
                x2={width - padRight}
                y1={y}
                y2={y}
                className="latency-grid"
              />
              <text x={padLeft - 8} y={y + 4} className="latency-axis">
                {tick} ms
              </text>
            </g>
          );
        })}
        {segments.map((segment, index) => {
          const linePath = segment
            .map(
              (pt, idx) =>
                `${idx === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`,
            )
            .join(" ");
          const areaPath =
            segment.length > 1
              ? `${linePath} L${segment[segment.length - 1].x.toFixed(1)},${baselineY} L${segment[0].x.toFixed(1)},${baselineY} Z`
              : "";
          return (
            <g key={index}>
              {areaPath && (
                <path d={areaPath} fill="url(#nexus-latency-fill)" />
              )}
              {segment.length > 1 ? (
                <path d={linePath} className="latency-line" />
              ) : (
                <circle
                  cx={segment[0].x}
                  cy={segment[0].y}
                  r={3.5}
                  className="latency-dot"
                />
              )}
            </g>
          );
        })}
        {series.map((point, index) => {
          if (point.status !== "down") return null;
          const x = xFor(index);
          return (
            <g key={"down-" + index}>
              <line
                x1={x}
                x2={x}
                y1={padTop}
                y2={baselineY}
                className="latency-down-line"
              />
              <circle
                cx={x}
                cy={baselineY - 3}
                r={3.2}
                className="latency-down-dot"
              />
            </g>
          );
        })}
        {safeIndex !== null && activePoint && (
          <g>
            <line
              x1={xFor(safeIndex)}
              x2={xFor(safeIndex)}
              y1={padTop}
              y2={baselineY}
              className="latency-cursor"
            />
            {activePoint.latency_ms !== null && (
              <circle
                cx={xFor(safeIndex)}
                cy={yFor(activePoint.latency_ms)}
                r={4.5}
                className="latency-dot"
              />
            )}
          </g>
        )}
        {series.map((point, index) => {
          const x = xFor(index);
          const slotWidth =
            series.length > 1 ? plotWidth / (series.length - 1) : plotWidth;
          return (
            <rect
              key={"hit-" + index}
              x={Math.max(padLeft, x - slotWidth / 2)}
              y={padTop}
              width={Math.max(6, slotWidth)}
              height={plotHeight}
              fill="transparent"
              onMouseEnter={() => setActiveIndex(index)}
            >
              <title>{describePoint(point)}</title>
            </rect>
          );
        })}
        <text x={padLeft} y={height - 6} className="latency-time start">
          {firstTime}
        </text>
        <text x={width - padRight} y={height - 6} className="latency-time end">
          {lastTime}
        </text>
      </svg>
    </div>
  );
}

function IncidentsTable({ incidents }: { incidents: MonitorIncident[] }) {
  if (incidents.length === 0) {
    return <p className="empty">{t("monitorNoIncidents")}</p>;
  }
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th scope="col">{t("status")}</th>
            <th scope="col">{t("monitorReason")}</th>
            <th scope="col">{t("monitorStarted")}</th>
            <th scope="col">{t("monitorEnded")}</th>
            <th scope="col">{t("monitorDuration")}</th>
          </tr>
        </thead>
        <tbody>
          {incidents.map((incident, index) => (
            <tr key={incident.started_at + "-" + index}>
              <td>
                <Badge
                  tone={
                    incident.ongoing
                      ? incident.status === "down"
                        ? "bad"
                        : "warn"
                      : "muted"
                  }
                >
                  {t(incident.ongoing ? "monitorOngoing" : "monitorResolved")}
                </Badge>
              </td>
              <td>
                {statusLabel(incident.status)}
                {incident.health !== "unknown"
                  ? " · " + t(incident.health)
                  : " · " + t(incident.state)}
              </td>
              <td>
                <Timestamp value={incident.started_at} />
              </td>
              <td>
                {incident.ended_at ? (
                  <Timestamp value={incident.ended_at} />
                ) : (
                  <span className="muted">{t("monitorOngoing")}</span>
                )}
              </td>
              <td className="mono">
                {formatDuration(incident.duration_seconds)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MonitorDetailPane({
  monitor,
  window,
  operable,
  checking,
  onCheckOne,
}: {
  monitor: ServiceMonitor;
  window: MonitorWindow;
  operable: boolean;
  checking: boolean;
  onCheckOne: (appId: string) => void;
}) {
  const detail = useQuery({
    queryKey: ["monitor-detail", monitor.app_id, window],
    queryFn: ({ signal }) =>
      api<ServiceMonitorDetail>(
        `/monitors/${monitor.app_id}?window=${window}&bars=${BARS}&limit=120`,
        { signal },
      ),
    refetchInterval: 10000,
  });

  const active = detail.data?.monitor ?? monitor;

  return (
    <div className="status-detail">
      <section className="panel editor">
        <div className="section-header">
          <div>
            <h2>{active.name}</h2>
            <p className="muted">
              {t(active.kind)}
              {active.health_url ? " · " + active.health_url : ""}
            </p>
          </div>
          <div className="row-actions">
            <Badge tone={statusTone(active.current_status)}>
              {statusLabel(active.current_status)}
            </Badge>
            {active.web_ui && (
              <a
                className="small-button"
                href={active.ui_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                {t("open")}
              </a>
            )}
            {operable && (
              <button
                type="button"
                className="small-button"
                disabled={checking}
                onClick={() => onCheckOne(active.app_id)}
              >
                {t(checking ? "monitorChecking" : "monitorCheckNow")}
              </button>
            )}
          </div>
        </div>

        <HeartbeatBar heartbeats={active.heartbeats} slots={BARS} interactive />

        <div className="status-kpi-grid">
          <article className="status-kpi">
            <h3>{t("monitorCurrentLatency")}</h3>
            <p className="resource-value">
              {formatLatency(active.current_latency_ms)}
            </p>
          </article>
          <article className="status-kpi">
            <h3>
              {t("monitorAvgLatency")} / {t("monitorP95Latency")}
            </h3>
            <p className="resource-value">
              {formatLatency(active.avg_latency_ms)}
            </p>
            <p className="muted resource-foot">
              {t("monitorP95Latency")}:{" "}
              {formatLatency(detail.data?.p95_latency_ms ?? null)}
            </p>
          </article>
          <article className="status-kpi">
            <h3>{t("monitorUptime24h")}</h3>
            <p className="resource-value">{formatUptime(active.uptime_24h)}</p>
          </article>
          <article className="status-kpi">
            <h3>{t("monitorUptime30d")}</h3>
            <p className="resource-value">{formatUptime(active.uptime_30d)}</p>
          </article>
        </div>
      </section>

      <section className="panel editor">
        <div className="section-header">
          <h2>
            {t("monitorLatencyChart")} · {windowLabel(window)}
          </h2>
          {active.last_checked_at && (
            <span className="muted metric-time">
              {t("lastChecked")} <Timestamp value={active.last_checked_at} />
            </span>
          )}
        </div>
        {detail.isError && <ErrorBanner error={detail.error} />}
        {detail.isPending && !detail.data && (
          <p role="status" className="muted">
            {t("loading")}
          </p>
        )}
        {detail.data && <LatencyChart series={detail.data.series} />}
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2>
            {t("monitorIncidents")} · {windowLabel(window)}
          </h2>
        </div>
        {detail.isError && <ErrorBanner error={detail.error} />}
        {detail.data && <IncidentsTable incidents={detail.data.incidents} />}
      </section>
    </div>
  );
}

export function StatusMonitor({ operable }: { operable: boolean }) {
  const client = useQueryClient();
  const [window, setWindow] = useState<MonitorWindow>("24h");
  const [filter, setFilter] = useState<FilterMode>("all");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string>("");

  const overview = useQuery({
    queryKey: ["monitors", window],
    queryFn: ({ signal }) =>
      api<MonitorOverview>(`/monitors?window=${window}&bars=${BARS}`, {
        signal,
      }),
    refetchInterval: 10000,
  });

  const checkNow = useMutation({
    mutationFn: (appId?: string) =>
      api<MonitorCheckResult>("/monitors/check", {
        method: "POST",
        body: appId ? { app_id: appId } : {},
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["monitors"] });
      void client.invalidateQueries({ queryKey: ["monitor-detail"] });
      void client.invalidateQueries({ queryKey: ["app-status"] });
    },
  });

  if (overview.isError) return <ErrorBanner error={overview.error} />;
  if (!overview.data) {
    return (
      <p role="status" className="muted">
        {t("loading")}
      </p>
    );
  }

  const {
    summary,
    monitors,
    interval_seconds: intervalSeconds,
  } = overview.data;
  const bannerTone: "good" | "bad" | "warn" | "muted" =
    summary.total === 0
      ? "muted"
      : summary.down > 0
        ? "bad"
        : summary.degraded > 0
          ? "warn"
          : summary.up > 0
            ? "good"
            : "muted";
  const bannerTitle =
    summary.total === 0
      ? t("monitorEmpty")
      : summary.down > 0
        ? t("monitorPartialOutage")
        : summary.degraded > 0
          ? t("monitorDegraded")
          : summary.up > 0
            ? t("monitorAllUp")
            : t("monitorNoData");

  const queryText = search.trim().toLowerCase();
  const filtered = monitors.filter((item) => {
    if (filter === "up" && item.current_status !== "up") return false;
    if (
      filter === "issues" &&
      item.current_status !== "down" &&
      item.current_status !== "degraded"
    ) {
      return false;
    }
    if (queryText && !item.name.toLowerCase().includes(queryText)) return false;
    return true;
  });

  const selected =
    filtered.find((item) => item.app_id === selectedId) ??
    monitors.find((item) => item.app_id === selectedId) ??
    filtered[0] ??
    monitors[0] ??
    null;

  return (
    <>
      <section className="status-hero" data-tone={bannerTone} role="status">
        <div className="status-hero-main">
          <span className="status-dot" aria-hidden="true" />
          <div>
            <h2>{bannerTitle}</h2>
            <p className="muted">
              {intervalSeconds > 0
                ? `${t("monitorIntervalLabel")}: ${intervalSeconds}s`
                : t("monitorManualOnly")}
              {" · "}
              {t("lastChecked")}{" "}
              <Timestamp value={overview.data.generated_at} />
            </p>
          </div>
        </div>
        <div className="status-hero-controls">
          <div className="segmented" role="group" aria-label={t("time")}>
            {WINDOWS.map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={window === option}
                onClick={() => setWindow(option)}
              >
                {windowLabel(option)}
              </button>
            ))}
          </div>
          {operable && (
            <button
              type="button"
              className="button primary"
              disabled={checkNow.isPending}
              onClick={() => checkNow.mutate(undefined)}
            >
              {t(checkNow.isPending ? "monitorChecking" : "monitorCheckNow")}
            </button>
          )}
        </div>
      </section>

      {checkNow.isError && <ErrorBanner error={checkNow.error} />}

      <section className="resource-grid" aria-label={t("statusMonitor")}>
        <article className="resource-card">
          <h3>
            {t("monitorOverallUptime")} ({windowLabel(window)})
          </h3>
          <p className="resource-value">
            {formatUptime(summary.overall_uptime_percent)}
          </p>
        </article>
        <article className="resource-card">
          <h3>{t("monitorOperational")}</h3>
          <p className="resource-value">
            {summary.up} / {summary.total}
          </p>
        </article>
        <article className="resource-card">
          <h3>{t("summaryIssues")}</h3>
          <p className="resource-value">{summary.down + summary.degraded}</p>
        </article>
        <article className="resource-card">
          <h3>{t("monitorAvgLatency")}</h3>
          <p className="resource-value">
            {formatLatency(summary.avg_latency_ms)}
          </p>
        </article>
      </section>

      {monitors.length === 0 ? (
        <section className="panel">
          <p className="empty">{t("monitorEmpty")}</p>
        </section>
      ) : (
        <div className="status-layout">
          <section
            className="panel status-list-panel"
            aria-label={t("applications")}
          >
            <div className="status-filters">
              <input
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder={t("monitorSearchPlaceholder")}
                aria-label={t("monitorSearchPlaceholder")}
              />
              <div className="segmented" role="group">
                {(
                  [
                    ["all", "monitorFilterAll"],
                    ["up", "monitorFilterUp"],
                    ["issues", "monitorFilterIssues"],
                  ] as const
                ).map(([mode, label]) => (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={filter === mode}
                    onClick={() => setFilter(mode)}
                  >
                    {t(label)}
                  </button>
                ))}
              </div>
            </div>

            {filtered.length === 0 ? (
              <p className="empty">{t("monitorNoMatches")}</p>
            ) : (
              <ul className="monitor-list">
                {filtered.map((item) => {
                  const isSelected = selected?.app_id === item.app_id;
                  return (
                    <li key={item.app_id}>
                      <button
                        type="button"
                        className="monitor-item"
                        aria-current={isSelected ? "true" : undefined}
                        onClick={() => setSelectedId(item.app_id)}
                      >
                        <div className="monitor-item-head">
                          <div className="monitor-item-title">
                            <span
                              className="uptime-pill"
                              data-tone={uptimeTone(item.uptime_window)}
                            >
                              {formatUptime(item.uptime_window)}
                            </span>
                            <strong>{item.name}</strong>
                          </div>
                          <Badge tone={statusTone(item.current_status)}>
                            {statusLabel(item.current_status)}
                          </Badge>
                        </div>
                        <HeartbeatBar heartbeats={item.heartbeats} slots={36} />
                        <div className="monitor-item-foot muted">
                          <span>{t(item.kind)}</span>
                          <span className="mono">
                            {formatLatency(item.current_latency_ms)}
                          </span>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          {selected ? (
            <MonitorDetailPane
              key={selected.app_id}
              monitor={selected}
              window={window}
              operable={operable}
              checking={checkNow.isPending}
              onCheckOne={(appId) => checkNow.mutate(appId)}
            />
          ) : (
            <section className="panel">
              <p className="empty">{t("monitorSelectHint")}</p>
            </section>
          )}
        </div>
      )}
    </>
  );
}
