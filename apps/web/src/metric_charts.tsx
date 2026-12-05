import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { ErrorBanner } from "./common";
import { language } from "./copy";

type Schema = components["schemas"];
type MetricHistoryView = Schema["MetricHistoryView"];
type MetricPoint = Schema["MetricPoint"];
type MetricScopeOption = Schema["MetricScopeOption"];
type Window = MetricHistoryView["window"];

const en = {
  hostTitle: "Host & node resource trends",
  gpuTitle: "GPU telemetry trends",
  scope: "Target scope",
  window: "Time range",
  "1h": "1 hour",
  "24h": "24 hours",
  "7d": "7 days",
  noData: "Collecting samples… Check back shortly for trend curves.",
  noGpuScopes: "No GPU telemetry scopes reported yet.",
  cpu: "CPU %",
  memory: "Memory %",
  disk: "Disk %",
  gpuUtil: "GPU Util %",
  gpuVram: "VRAM %",
  gpuTemp: "Temp °C",
  samples: "samples",
};

const zh: Record<keyof typeof en, string> = {
  hostTitle: "主机与节点历史资源趋势",
  gpuTitle: "GPU 遥测历史曲线",
  scope: "监控对象",
  window: "时间窗口",
  "1h": "近 1 小时",
  "24h": "近 24 小时",
  "7d": "近 7 天",
  noData: "正在采集历史采样点，稍后展示时序曲线。",
  noGpuScopes: "尚未上报任何 GPU 遥测设备。",
  cpu: "CPU %",
  memory: "内存 %",
  disk: "磁盘 %",
  gpuUtil: "GPU 利用率 %",
  gpuVram: "显存 %",
  gpuTemp: "温度 °C",
  samples: "个采样点",
};

const mc = (key: keyof typeof en) => (language === "zh-CN" ? zh : en)[key];

interface SeriesSpec {
  label: string;
  color: string;
  unit: string;
  maxY: number;
  extract: (point: MetricPoint) => number | null | undefined;
}

function TrendSvg({
  points,
  series,
  title,
}: {
  points: MetricPoint[];
  series: SeriesSpec[];
  title: string;
}) {
  const width = 680;
  const height = 180;
  const padL = 36;
  const padR = 14;
  const padT = 14;
  const padB = 24;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const xFor = (idx: number) =>
    points.length <= 1
      ? padL + innerW / 2
      : padL + (idx / (points.length - 1)) * innerW;

  const yFor = (val: number, maxY: number) => {
    const clamped = Math.max(0, Math.min(maxY, val));
    return padT + innerH - (clamped / maxY) * innerH;
  };

  const firstTs = points[0]?.sampled_at;
  const lastTs = points[points.length - 1]?.sampled_at;
  const fmtTime = (iso?: string) =>
    iso
      ? new Intl.DateTimeFormat(language, {
          hour: "2-digit",
          minute: "2-digit",
        }).format(new Date(iso))
      : "";

  return (
    <div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={title}
        style={{ width: "100%", height: "auto", maxHeight: "200px" }}
      >
        {[0, 25, 50, 75, 100].map((tick) => {
          const y = yFor(tick, 100);
          return (
            <g key={tick}>
              <line
                x1={padL}
                x2={width - padR}
                y1={y}
                y2={y}
                stroke="currentColor"
                strokeOpacity={0.14}
                strokeDasharray="3 3"
              />
              <text
                x={padL - 6}
                y={y + 4}
                textAnchor="end"
                fontSize="10"
                fill="currentColor"
                opacity={0.65}
              >
                {tick}
              </text>
            </g>
          );
        })}
        {series.map((spec) => {
          const coords: string[] = [];
          points.forEach((pt, idx) => {
            const val = spec.extract(pt);
            if (val != null) {
              coords.push(
                `${xFor(idx).toFixed(1)},${yFor(val, spec.maxY).toFixed(1)}`,
              );
            }
          });
          if (coords.length === 0) return null;
          if (coords.length === 1) {
            const [cx, cy] = coords[0].split(",");
            return (
              <circle
                key={spec.label}
                cx={cx}
                cy={cy}
                r="4"
                fill={spec.color}
              />
            );
          }
          return (
            <polyline
              key={spec.label}
              fill="none"
              stroke={spec.color}
              strokeWidth="2.2"
              strokeLinejoin="round"
              strokeLinecap="round"
              points={coords.join(" ")}
            />
          );
        })}
        <text
          x={padL}
          y={height - 6}
          fontSize="10"
          fill="currentColor"
          opacity={0.65}
        >
          {fmtTime(firstTs)}
        </text>
        <text
          x={width - padR}
          y={height - 6}
          textAnchor="end"
          fontSize="10"
          fill="currentColor"
          opacity={0.65}
        >
          {fmtTime(lastTs)}
        </text>
      </svg>
      <div
        className="row-actions"
        style={{ marginTop: "0.4rem", flexWrap: "wrap" }}
      >
        {series.map((spec) => {
          const latest = [...points]
            .reverse()
            .map((p) => spec.extract(p))
            .find((v) => v != null);
          return (
            <small
              key={spec.label}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.35rem",
              }}
            >
              <span
                aria-hidden="true"
                style={{
                  width: "10px",
                  height: "10px",
                  borderRadius: "50%",
                  background: spec.color,
                  display: "inline-block",
                }}
              />
              {spec.label}:{" "}
              <strong>
                {latest != null ? `${latest.toFixed(1)}${spec.unit}` : "—"}
              </strong>
            </small>
          );
        })}
        <small className="muted">
          ({points.length} {mc("samples")})
        </small>
      </div>
    </div>
  );
}

export function MetricHistoryPanel({ mode }: { mode: "host" | "gpu" }) {
  const [windowRange, setWindowRange] = useState<Window>("1h");
  const [chosenScope, setChosenScope] = useState<string>("");

  const scopes = useQuery({
    queryKey: ["metric-scopes"],
    queryFn: ({ signal }) =>
      api<MetricScopeOption[]>("/metrics/scopes", { signal }),
    refetchInterval: 30000,
  });

  const filteredScopes = (scopes.data ?? []).filter((item) =>
    mode === "gpu" ? item.kind === "gpu" : item.kind !== "gpu",
  );
  const activeScope =
    filteredScopes.find((s) => s.scope === chosenScope)?.scope ??
    filteredScopes[0]?.scope ??
    (mode === "host" ? "host" : "");

  const history = useQuery({
    queryKey: ["metric-history", activeScope, windowRange],
    queryFn: ({ signal }) =>
      api<MetricHistoryView>(
        `/metrics/history?scope=${encodeURIComponent(activeScope)}&window=${windowRange}`,
        { signal },
      ),
    enabled: Boolean(activeScope),
    refetchInterval: 30000,
  });

  const title = mode === "gpu" ? mc("gpuTitle") : mc("hostTitle");
  const series: SeriesSpec[] =
    mode === "gpu"
      ? [
          {
            label: mc("gpuUtil"),
            color: "#10b981",
            unit: "%",
            maxY: 100,
            extract: (p) => p.gpu_util,
          },
          {
            label: mc("gpuVram"),
            color: "#3b82f6",
            unit: "%",
            maxY: 100,
            extract: (p) => p.gpu_vram_percent,
          },
          {
            label: mc("gpuTemp"),
            color: "#f59e0b",
            unit: "°C",
            maxY: 100,
            extract: (p) => p.gpu_temp_c,
          },
        ]
      : [
          {
            label: mc("cpu"),
            color: "#10b981",
            unit: "%",
            maxY: 100,
            extract: (p) => p.cpu_percent,
          },
          {
            label: mc("memory"),
            color: "#3b82f6",
            unit: "%",
            maxY: 100,
            extract: (p) => p.memory_percent,
          },
          {
            label: mc("disk"),
            color: "#f59e0b",
            unit: "%",
            maxY: 100,
            extract: (p) => p.disk_percent,
          },
        ];

  return (
    <section className="panel editor" aria-label={title}>
      <div className="panel-head">
        <h2>{title}</h2>
        <div className="row-actions">
          {filteredScopes.length > 1 && (
            <select
              aria-label={mc("scope")}
              value={activeScope}
              onChange={(event) => setChosenScope(event.target.value)}
            >
              {filteredScopes.map((item) => (
                <option key={item.scope} value={item.scope}>
                  {item.label}
                </option>
              ))}
            </select>
          )}
          <div className="row-actions" role="group" aria-label={mc("window")}>
            {(["1h", "24h", "7d"] as const).map((win) => (
              <button
                key={win}
                type="button"
                className={
                  windowRange === win ? "small-button primary" : "small-button"
                }
                aria-pressed={windowRange === win}
                onClick={() => setWindowRange(win)}
              >
                {mc(win)}
              </button>
            ))}
          </div>
        </div>
      </div>
      {(scopes.isError || history.isError) && (
        <ErrorBanner error={scopes.error || history.error} />
      )}
      {mode === "gpu" && !activeScope ? (
        <p className="muted">{mc("noGpuScopes")}</p>
      ) : history.data && history.data.points.length > 0 ? (
        <TrendSvg points={history.data.points} series={series} title={title} />
      ) : (
        <p className="muted">{mc("noData")}</p>
      )}
    </section>
  );
}
