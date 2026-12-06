import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { t, useLanguage } from "./copy";

type AuditSearchResponse = components["schemas"]["AuditSearchResponse"];
type AuditEntry = components["schemas"]["AuditEntry"];

const PAGE_SIZE = 50;
const ACTION_PREFIXES = [
  "",
  "auth.",
  "portal.",
  "app_auth.",
  "user.",
  "session.",
  "app.",
  "catalog.",
  "password.",
  "ai.",
  "mcp.",
  "node.",
  "alert.",
  "backup.",
  "tavern_sync.",
  "appearance.",
  "audit.",
];

const en = {
  searchLabel: "Search",
  searchPlaceholder: "Search actor, action, subject...",
  actorLabel: "Actor",
  actionPrefix: "Action group",
  allActions: "All actions",
  outcomeLabel: "Outcome",
  allOutcomes: "All outcomes",
  sinceLabel: "From",
  untilLabel: "To",
  resetFilters: "Reset",
  exportCsv: "Export CSV",
  exportJson: "Export JSON",
  summary: (start: number, end: number, total: number) =>
    `Showing ${start}–${end} of ${total} events`,
  emptySummary: "0 matching events",
  prevPage: "Previous",
  nextPage: "Next",
  eventId: "ID",
};

const zh = {
  searchLabel: "搜索",
  searchPlaceholder: "搜索操作者、动作或对象...",
  actorLabel: "操作者",
  actionPrefix: "动作分组",
  allActions: "全部动作",
  outcomeLabel: "结果",
  allOutcomes: "全部结果",
  sinceLabel: "开始时间",
  untilLabel: "结束时间",
  resetFilters: "重置筛选",
  exportCsv: "导出 CSV",
  exportJson: "导出 JSON",
  summary: (start: number, end: number, total: number) =>
    `第 ${start}–${end} 条，共 ${total} 条审计记录`,
  emptySummary: "0 条匹配记录",
  prevPage: "上一页",
  nextPage: "下一页",
  eventId: "编号",
};

function toEpoch(localValue: string): number | null {
  if (!localValue) return null;
  const ms = Date.parse(localValue);
  return Number.isNaN(ms) ? null : Math.floor(ms / 1000);
}

export function AuditConsole() {
  const currentLanguage = useLanguage();
  const copy = currentLanguage === "zh-CN" ? zh : en;
  const [q, setQ] = useState("");
  const [actor, setActor] = useState("");
  const [actionPrefix, setActionPrefix] = useState("");
  const [outcome, setOutcome] = useState("");
  const [sinceInput, setSinceInput] = useState("");
  const [untilInput, setUntilInput] = useState("");
  const [offset, setOffset] = useState(0);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const buildParams = (includePaging: boolean) => {
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (actor.trim()) params.set("actor", actor.trim());
    if (actionPrefix) params.set("action_prefix", actionPrefix);
    if (outcome) params.set("outcome", outcome);
    const since = toEpoch(sinceInput);
    const until = toEpoch(untilInput);
    if (since !== null) params.set("since", String(since));
    if (until !== null) params.set("until", String(until));
    if (includePaging) {
      params.set("limit", String(PAGE_SIZE));
      params.set("offset", String(offset));
    }
    return params;
  };

  const queryParams = buildParams(true).toString();
  const audit = useQuery({
    queryKey: ["audit-search", queryParams],
    queryFn: ({ signal }) =>
      api<AuditSearchResponse>("/audit/search?" + queryParams, { signal }),
    staleTime: 0,
  });

  const exportUrl = (format: "csv" | "json") => {
    const params = buildParams(false);
    params.set("format", format);
    return "/api/v1/audit/export?" + params.toString();
  };

  const total = audit.data?.total ?? 0;
  const items: AuditEntry[] = audit.data?.items ?? [];
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(offset + items.length, total);

  function resetAll() {
    setQ("");
    setActor("");
    setActionPrefix("");
    setOutcome("");
    setSinceInput("");
    setUntilInput("");
    setOffset(0);
  }

  return (
    <section className="panel" aria-label={t("audit")}>
      <div
        className="fields"
        style={{ marginBottom: "0.75rem", alignItems: "end" }}
      >
        <label>
          {copy.searchLabel}
          <input
            type="search"
            value={q}
            placeholder={copy.searchPlaceholder}
            onChange={(event) => {
              setQ(event.target.value);
              setOffset(0);
            }}
          />
        </label>
        <label>
          {copy.actorLabel}
          <input
            value={actor}
            maxLength={64}
            onChange={(event) => {
              setActor(event.target.value);
              setOffset(0);
            }}
          />
        </label>
        <label>
          {copy.actionPrefix}
          <select
            aria-label={copy.actionPrefix}
            value={actionPrefix}
            onChange={(event) => {
              setActionPrefix(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">{copy.allActions}</option>
            {ACTION_PREFIXES.filter(Boolean).map((prefix) => (
              <option key={prefix} value={prefix}>
                {prefix}*
              </option>
            ))}
          </select>
        </label>
        <label>
          {copy.outcomeLabel}
          <select
            aria-label={copy.outcomeLabel}
            value={outcome}
            onChange={(event) => {
              setOutcome(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">{copy.allOutcomes}</option>
            <option value="success">{t("success")}</option>
            <option value="failed">{t("failed")}</option>
            <option value="denied">{t("denied")}</option>
            <option value="pending">{t("pending")}</option>
          </select>
        </label>
        <label>
          {copy.sinceLabel}
          <input
            type="datetime-local"
            value={sinceInput}
            onChange={(event) => {
              setSinceInput(event.target.value);
              setOffset(0);
            }}
          />
        </label>
        <label>
          {copy.untilLabel}
          <input
            type="datetime-local"
            value={untilInput}
            onChange={(event) => {
              setUntilInput(event.target.value);
              setOffset(0);
            }}
          />
        </label>
      </div>

      <div
        className="button-row"
        style={{
          justifyContent: "space-between",
          marginBottom: "0.75rem",
          flexWrap: "wrap",
        }}
      >
        <div className="button-row">
          <button type="button" className="button compact" onClick={resetAll}>
            {copy.resetFilters}
          </button>
          <a
            className="button compact"
            href={exportUrl("csv")}
            download="nexus-audit.csv"
          >
            {copy.exportCsv}
          </a>
          <a
            className="button compact"
            href={exportUrl("json")}
            download="nexus-audit.json"
          >
            {copy.exportJson}
          </a>
        </div>
        <div className="button-row">
          <span className="muted" role="status">
            {total === 0 ? copy.emptySummary : copy.summary(start, end, total)}
          </span>
          <button
            type="button"
            className="button compact"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            {copy.prevPage}
          </button>
          <button
            type="button"
            className="button compact"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            {copy.nextPage}
          </button>
        </div>
      </div>

      {audit.isPending && (
        <p role="status" className="muted">
          {t("loading")}
        </p>
      )}
      {audit.isError && <ErrorBanner error={audit.error} />}
      {audit.data && items.length === 0 && (
        <p className="empty">{t("noEvents")}</p>
      )}
      {audit.data && items.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">{copy.eventId}</th>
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
              {items.map((event) => {
                const status = event.outcome;
                const expanded = expandedId === event.id;
                return (
                  <tr
                    key={event.id}
                    onClick={() => setExpandedId(expanded ? null : event.id)}
                    style={{ cursor: "pointer" }}
                  >
                    <td className="mono">#{event.id}</td>
                    <td>
                      <Timestamp value={event.at} />
                      {expanded && (
                        <div
                          className="muted mono"
                          style={{ fontSize: "0.75rem" }}
                        >
                          {event.at}
                        </div>
                      )}
                    </td>
                    <td>{event.actor ?? "—"}</td>
                    <td className="mono">{event.action}</td>
                    <td className="mono">{event.subject ?? "—"}</td>
                    <td>
                      <Badge
                        tone={
                          status === "success"
                            ? "good"
                            : status === "pending"
                              ? "warn"
                              : "bad"
                        }
                      >
                        {status === "success" ||
                        status === "failed" ||
                        status === "denied" ||
                        status === "pending"
                          ? t(status)
                          : status}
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
