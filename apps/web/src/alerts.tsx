import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import { api } from "./api";
import type {
  AlertChannelInput,
  AlertChannelView,
  AlertDeliveryView,
  AlertEvaluationResult,
  AlertRuleInput,
  AlertRuleView,
  AlertsOverview,
} from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { t } from "./copy";

type ChannelKind = AlertChannelInput["kind"];
type EventType = AlertRuleInput["event_type"];

const CHANNEL_KINDS: { value: ChannelKind; label: string }[] = [
  { value: "webhook", label: "Webhook" },
  { value: "telegram", label: "Telegram" },
  { value: "discord", label: "Discord" },
  { value: "feishu", label: "Feishu / Lark" },
  { value: "dingtalk", label: "DingTalk" },
  { value: "bark", label: "Bark" },
  { value: "smtp", label: "SMTP" },
];

const EVENT_TYPES: {
  value: EventType;
  labelKey: Parameters<typeof t>[0];
  defaultThreshold?: string;
}[] = [
  {
    value: "service_down",
    labelKey: "alertsEventServiceDown",
    defaultThreshold: "2",
  },
  { value: "service_recovered", labelKey: "alertsEventServiceRecovered" },
  { value: "node_offline", labelKey: "alertsEventNodeOffline" },
  { value: "cpu_high", labelKey: "alertsEventCpuHigh", defaultThreshold: "90" },
  {
    value: "memory_high",
    labelKey: "alertsEventMemoryHigh",
    defaultThreshold: "90",
  },
  {
    value: "disk_high",
    labelKey: "alertsEventDiskHigh",
    defaultThreshold: "90",
  },
  {
    value: "gpu_temp_high",
    labelKey: "alertsEventGpuTempHigh",
    defaultThreshold: "85",
  },
  {
    value: "gpu_vram_high",
    labelKey: "alertsEventGpuVramHigh",
    defaultThreshold: "90",
  },
  { value: "deployment_failed", labelKey: "alertsEventDeploymentFailed" },
  { value: "backup_failed", labelKey: "alertsEventBackupFailed" },
];

function eventLabel(eventType: string): string {
  const found = EVENT_TYPES.find((item) => item.value === eventType);
  if (found) return t(found.labelKey);
  if (eventType === "channel_test") return t("alertsChannelTest");
  return eventType;
}

function statusBadge(status: AlertDeliveryView["status"]) {
  if (status === "sent") {
    return <Badge tone="good">{t("alertsStatusSent")}</Badge>;
  }
  if (status === "suppressed") {
    return <Badge tone="warn">{t("alertsStatusSuppressed")}</Badge>;
  }
  return <Badge tone="bad">{t("alertsStatusFailed")}</Badge>;
}

export function Alerts({ administrator }: { administrator: boolean }) {
  const queryClient = useQueryClient();
  const overview = useQuery({
    queryKey: ["alerts"],
    queryFn: ({ signal }) => api<AlertsOverview>("/alerts", { signal }),
    refetchInterval: 15000,
  });

  const [editingChannel, setEditingChannel] = useState<AlertChannelView | null>(
    null,
  );
  const [channelOpen, setChannelOpen] = useState(false);
  const [chName, setChName] = useState("");
  const [chKind, setChKind] = useState<ChannelKind>("webhook");
  const [chTarget, setChTarget] = useState("");
  const [chSecret, setChSecret] = useState("");
  const [chClearSecret, setChClearSecret] = useState(false);
  const [chEnabled, setChEnabled] = useState(true);
  const [chAuthMode, setChAuthMode] = useState("hmac");
  const [chChatId, setChChatId] = useState("");
  const [chGroup, setChGroup] = useState("Nexus");
  const [chSmtpFrom, setChSmtpFrom] = useState("");
  const [chSmtpTo, setChSmtpTo] = useState("");
  const [chSmtpUser, setChSmtpUser] = useState("");

  const [editingRule, setEditingRule] = useState<AlertRuleView | null>(null);
  const [ruleOpen, setRuleOpen] = useState(false);
  const [ruleName, setRuleName] = useState("");
  const [ruleEvent, setRuleEvent] = useState<EventType>("service_down");
  const [ruleChannelId, setRuleChannelId] = useState("");
  const [ruleFilter, setRuleFilter] = useState("");
  const [ruleThreshold, setRuleThreshold] = useState("2");
  const [ruleCooldown, setRuleCooldown] = useState("300");
  const [ruleSilence, setRuleSilence] = useState(true);
  const [ruleEnabled, setRuleEnabled] = useState(true);

  const [lastEval, setLastEval] = useState<AlertEvaluationResult | null>(null);

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ["alerts"] });

  const saveChannel = useMutation({
    mutationFn: (payload: { id?: string; body: AlertChannelInput }) =>
      payload.id
        ? api<AlertChannelView>(`/alerts/channels/${payload.id}`, {
            method: "PUT",
            body: payload.body,
          })
        : api<AlertChannelView>("/alerts/channels", {
            method: "POST",
            body: payload.body,
          }),
    onSuccess: () => {
      setChannelOpen(false);
      setEditingChannel(null);
      setChSecret("");
      void invalidate();
    },
  });

  const deleteChannel = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/alerts/channels/${id}`, { method: "DELETE" }),
    onSuccess: () => void invalidate(),
  });

  const testChannel = useMutation({
    mutationFn: (id: string) =>
      api<AlertDeliveryView>(`/alerts/channels/${id}/test`, { method: "POST" }),
    onSuccess: () => void invalidate(),
  });

  const saveRule = useMutation({
    mutationFn: (payload: { id?: string; body: AlertRuleInput }) =>
      payload.id
        ? api<AlertRuleView>(`/alerts/rules/${payload.id}`, {
            method: "PUT",
            body: payload.body,
          })
        : api<AlertRuleView>("/alerts/rules", {
            method: "POST",
            body: payload.body,
          }),
    onSuccess: () => {
      setRuleOpen(false);
      setEditingRule(null);
      void invalidate();
    },
  });

  const deleteRule = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/alerts/rules/${id}`, { method: "DELETE" }),
    onSuccess: () => void invalidate(),
  });

  const evaluate = useMutation({
    mutationFn: () =>
      api<AlertEvaluationResult>("/alerts/evaluate", { method: "POST" }),
    onSuccess: (result) => {
      setLastEval(result);
      void invalidate();
    },
  });

  function openNewChannel() {
    setEditingChannel(null);
    setChName("");
    setChKind("webhook");
    setChTarget(overview.data?.allowed_targets[0] ?? "");
    setChSecret("");
    setChClearSecret(false);
    setChEnabled(true);
    setChAuthMode("hmac");
    setChChatId("");
    setChGroup("Nexus");
    setChSmtpFrom("");
    setChSmtpTo("");
    setChSmtpUser("");
    setChannelOpen(true);
  }

  function openEditChannel(channel: AlertChannelView) {
    const cfg = (channel.config ?? {}) as Record<string, unknown>;
    setEditingChannel(channel);
    setChName(channel.name);
    setChKind(channel.kind);
    setChTarget(channel.target);
    setChSecret("");
    setChClearSecret(false);
    setChEnabled(channel.enabled);
    setChAuthMode(String(cfg.auth_mode ?? "hmac"));
    setChChatId(String(cfg.chat_id ?? ""));
    setChGroup(String(cfg.group ?? "Nexus"));
    setChSmtpFrom(String(cfg.from_addr ?? ""));
    setChSmtpTo(
      Array.isArray(cfg.to_addrs)
        ? cfg.to_addrs.join(", ")
        : String(cfg.to_addrs ?? ""),
    );
    setChSmtpUser(String(cfg.username ?? ""));
    setChannelOpen(true);
  }

  function submitChannel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const config: Record<string, string | number | boolean | string[]> = {};
    if (chKind === "webhook") config.auth_mode = chAuthMode;
    if (chKind === "telegram" && chChatId.trim())
      config.chat_id = chChatId.trim();
    if (chKind === "bark" && chGroup.trim()) config.group = chGroup.trim();
    if (chKind === "smtp") {
      if (chSmtpFrom.trim()) config.from_addr = chSmtpFrom.trim();
      if (chSmtpTo.trim()) config.to_addrs = chSmtpTo.trim();
      if (chSmtpUser.trim()) config.username = chSmtpUser.trim();
    }
    const body: AlertChannelInput = {
      name: chName.trim(),
      kind: chKind,
      target: chTarget.trim(),
      config,
      secret: chSecret ? chSecret : null,
      clear_secret: chClearSecret,
      enabled: chEnabled,
    };
    saveChannel.mutate({ id: editingChannel?.id, body });
  }

  function openNewRule() {
    const firstChannel = overview.data?.channels[0]?.id ?? "";
    setEditingRule(null);
    setRuleName("");
    setRuleEvent("service_down");
    setRuleChannelId(firstChannel);
    setRuleFilter("");
    setRuleThreshold("2");
    setRuleCooldown("300");
    setRuleSilence(true);
    setRuleEnabled(true);
    setRuleOpen(true);
  }

  function openEditRule(rule: AlertRuleView) {
    setEditingRule(rule);
    setRuleName(rule.name);
    setRuleEvent(rule.event_type);
    setRuleChannelId(rule.channel_id);
    setRuleFilter(rule.target_filter ?? "");
    setRuleThreshold(
      rule.threshold === null || rule.threshold === undefined
        ? ""
        : String(rule.threshold),
    );
    setRuleCooldown(String(rule.cooldown_seconds));
    setRuleSilence(rule.silence_during_maintenance);
    setRuleEnabled(rule.enabled);
    setRuleOpen(true);
  }

  function submitRule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const parsedThreshold =
      ruleThreshold.trim() === "" ? null : Number(ruleThreshold);
    const body: AlertRuleInput = {
      name: ruleName.trim(),
      event_type: ruleEvent,
      channel_id: ruleChannelId,
      enabled: ruleEnabled,
      target_filter: ruleFilter.trim() ? ruleFilter.trim() : null,
      threshold:
        parsedThreshold !== null && Number.isFinite(parsedThreshold)
          ? parsedThreshold
          : null,
      cooldown_seconds: Math.max(0, Number(ruleCooldown) || 0),
      silence_during_maintenance: ruleSilence,
    };
    saveRule.mutate({ id: editingRule?.id, body });
  }

  if (overview.isPending) {
    return (
      <p role="status" className="muted">
        {t("loading")}
      </p>
    );
  }
  if (overview.isError) return <ErrorBanner error={overview.error} />;
  const data = overview.data;

  const activeChannels = data.channels.filter((item) => item.enabled).length;
  const activeRules = data.rules.filter((item) => item.enabled).length;
  const sentCount = data.deliveries.filter(
    (item) => item.status === "sent",
  ).length;
  const suppressedCount = data.deliveries.filter(
    (item) => item.status === "suppressed",
  ).length;
  const failedCount = data.deliveries.filter(
    (item) => item.status === "failed",
  ).length;

  return (
    <div className="stack">
      <p className="muted">{t("alertsHint")}</p>

      <section className="summary-grid" aria-label={t("alerts")}>
        <article className="resource-card">
          <h3>{t("alertsSummaryChannels")}</h3>
          <p className="resource-value">{activeChannels}</p>
        </article>
        <article className="resource-card">
          <h3>{t("alertsSummaryRules")}</h3>
          <p className="resource-value">{activeRules}</p>
        </article>
        <article className="resource-card">
          <h3>{t("alertsSummarySent")}</h3>
          <p className="resource-value">{sentCount}</p>
        </article>
        <article className="resource-card">
          <h3>{t("alertsSummarySuppressed")}</h3>
          <p className="resource-value">{suppressedCount}</p>
        </article>
        <article className="resource-card">
          <h3>{t("alertsSummaryFailed")}</h3>
          <p className="resource-value">{failedCount}</p>
        </article>
      </section>

      {administrator && (
        <div className="actions-row">
          <button
            type="button"
            className="button primary"
            onClick={openNewChannel}
          >
            {t("alertsAddChannel")}
          </button>
          <button
            type="button"
            className="button"
            disabled={data.channels.length === 0}
            onClick={openNewRule}
          >
            {t("alertsAddRule")}
          </button>
          <button
            type="button"
            className="button"
            disabled={evaluate.isPending}
            onClick={() => evaluate.mutate()}
          >
            {t("alertsEvaluateNow")}
          </button>
        </div>
      )}

      {lastEval && (
        <p role="status" className="muted">
          {t("alertsEvaluatedBanner")}: {t("alertsSummarySent")}{" "}
          {lastEval.triggered} · {t("alertsSummarySuppressed")}{" "}
          {lastEval.suppressed} · {t("alertsSummaryFailed")} {lastEval.failed}
        </p>
      )}

      {saveChannel.isError && <ErrorBanner error={saveChannel.error} />}
      {deleteChannel.isError && <ErrorBanner error={deleteChannel.error} />}
      {testChannel.isError && <ErrorBanner error={testChannel.error} />}
      {saveRule.isError && <ErrorBanner error={saveRule.error} />}
      {deleteRule.isError && <ErrorBanner error={deleteRule.error} />}
      {evaluate.isError && <ErrorBanner error={evaluate.error} />}

      <section className="panel">
        <div className="panel-head">
          <h2>{t("alertsChannels")}</h2>
        </div>
        {data.allowed_targets.length === 0 &&
        data.allowed_smtp_hosts.length === 0 ? (
          <p className="muted">{t("alertsAllowlistEmpty")}</p>
        ) : (
          <p className="muted">
            {t("alertsAllowlistHint")}:{" "}
            <code>
              {[...data.allowed_targets, ...data.allowed_smtp_hosts].join(", ")}
            </code>
          </p>
        )}

        {channelOpen && administrator && (
          <form className="form-grid" onSubmit={submitChannel}>
            <h3>
              {editingChannel ? t("alertsEditChannel") : t("alertsAddChannel")}
            </h3>
            <label>
              {t("alertsChannelName")}
              <input
                value={chName}
                onChange={(event) => setChName(event.target.value)}
                maxLength={100}
                required
              />
            </label>
            <label>
              {t("alertsChannelKind")}
              <select
                value={chKind}
                onChange={(event) =>
                  setChKind(event.target.value as ChannelKind)
                }
              >
                {CHANNEL_KINDS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("alertsChannelTarget")}
              <input
                value={chTarget}
                onChange={(event) => setChTarget(event.target.value)}
                placeholder={
                  chKind === "smtp"
                    ? "smtp.example.com:587"
                    : "https://hooks.example.com/..."
                }
                maxLength={2048}
                required
              />
            </label>
            {chKind === "webhook" && (
              <label>
                {t("alertsChannelAuthMode")}
                <select
                  value={chAuthMode}
                  onChange={(event) => setChAuthMode(event.target.value)}
                >
                  <option value="hmac">HMAC-SHA256 (X-Nexus-Signature)</option>
                  <option value="bearer">Authorization: Bearer</option>
                </select>
              </label>
            )}
            {chKind === "telegram" && (
              <label>
                {t("alertsChannelChatId")}
                <input
                  value={chChatId}
                  onChange={(event) => setChChatId(event.target.value)}
                  required
                />
              </label>
            )}
            {chKind === "bark" && (
              <label>
                {t("alertsChannelGroup")}
                <input
                  value={chGroup}
                  onChange={(event) => setChGroup(event.target.value)}
                />
              </label>
            )}
            {chKind === "smtp" && (
              <>
                <label>
                  {t("alertsChannelSmtpFrom")}
                  <input
                    value={chSmtpFrom}
                    onChange={(event) => setChSmtpFrom(event.target.value)}
                    required
                  />
                </label>
                <label>
                  {t("alertsChannelSmtpTo")}
                  <input
                    value={chSmtpTo}
                    onChange={(event) => setChSmtpTo(event.target.value)}
                    required
                  />
                </label>
                <label>
                  {t("alertsChannelSmtpUser")}
                  <input
                    value={chSmtpUser}
                    onChange={(event) => setChSmtpUser(event.target.value)}
                  />
                </label>
              </>
            )}
            <label>
              {t("alertsChannelSecret")}
              <input
                type="password"
                value={chSecret}
                onChange={(event) => setChSecret(event.target.value)}
                placeholder={
                  editingChannel?.has_secret
                    ? t("alertsChannelKeepSecret")
                    : undefined
                }
                maxLength={4096}
              />
            </label>
            {editingChannel?.has_secret && (
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={chClearSecret}
                  onChange={(event) => setChClearSecret(event.target.checked)}
                />
                {t("alertsChannelClearSecret")}
              </label>
            )}
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={chEnabled}
                onChange={(event) => setChEnabled(event.target.checked)}
              />
              {t("alertsChannelEnabled")}
            </label>
            <div className="actions-row">
              <button
                type="submit"
                className="button primary"
                disabled={saveChannel.isPending}
              >
                {t("save")}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setChannelOpen(false)}
              >
                {t("cancel")}
              </button>
            </div>
          </form>
        )}

        {data.channels.length === 0 ? (
          <p className="muted">{t("alertsNoChannels")}</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("alertsChannelName")}</th>
                  <th>{t("alertsChannelKind")}</th>
                  <th>{t("alertsChannelTarget")}</th>
                  <th>{t("status")}</th>
                  {administrator && <th>{t("actions")}</th>}
                </tr>
              </thead>
              <tbody>
                {data.channels.map((channel) => (
                  <tr key={channel.id}>
                    <td>
                      <strong>{channel.name}</strong>
                      <div className="muted">
                        {channel.has_secret
                          ? t("alertsChannelSecretSet")
                          : t("alertsChannelNoSecret")}
                      </div>
                    </td>
                    <td>
                      <Badge tone="muted">{channel.kind}</Badge>
                    </td>
                    <td>
                      <code>{channel.target}</code>
                    </td>
                    <td>
                      <Badge tone={channel.enabled ? "good" : "muted"}>
                        {channel.enabled ? t("online") : t("offline")}
                      </Badge>
                    </td>
                    {administrator && (
                      <td className="actions-cell">
                        <button
                          type="button"
                          className="button compact"
                          disabled={testChannel.isPending}
                          onClick={() => testChannel.mutate(channel.id)}
                        >
                          {t("alertsChannelTest")}
                        </button>
                        <button
                          type="button"
                          className="button compact"
                          onClick={() => openEditChannel(channel)}
                        >
                          {t("edit")}
                        </button>
                        <button
                          type="button"
                          className="button compact"
                          onClick={() => {
                            if (window.confirm(t("alertsConfirmDeleteChannel")))
                              deleteChannel.mutate(channel.id);
                          }}
                        >
                          {t("alertsDelete")}
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>{t("alertsRules")}</h2>
        </div>

        {ruleOpen && administrator && (
          <form className="form-grid" onSubmit={submitRule}>
            <h3>{editingRule ? t("alertsEditRule") : t("alertsAddRule")}</h3>
            <label>
              {t("alertsRuleName")}
              <input
                value={ruleName}
                onChange={(event) => setRuleName(event.target.value)}
                maxLength={120}
                required
              />
            </label>
            <label>
              {t("alertsRuleEvent")}
              <select
                value={ruleEvent}
                onChange={(event) => {
                  const next = event.target.value as EventType;
                  setRuleEvent(next);
                  const meta = EVENT_TYPES.find((item) => item.value === next);
                  setRuleThreshold(meta?.defaultThreshold ?? "");
                }}
              >
                {EVENT_TYPES.map((item) => (
                  <option key={item.value} value={item.value}>
                    {t(item.labelKey)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("alertsRuleChannel")}
              <select
                value={ruleChannelId}
                onChange={(event) => setRuleChannelId(event.target.value)}
                required
              >
                {data.channels.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} ({item.kind})
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("alertsRuleFilter")}
              <input
                value={ruleFilter}
                onChange={(event) => setRuleFilter(event.target.value)}
                maxLength={160}
              />
            </label>
            <label>
              {t("alertsRuleThreshold")}
              <input
                type="number"
                step="any"
                min="0"
                value={ruleThreshold}
                onChange={(event) => setRuleThreshold(event.target.value)}
              />
            </label>
            <label>
              {t("alertsRuleCooldown")}
              <input
                type="number"
                min="0"
                max="86400"
                value={ruleCooldown}
                onChange={(event) => setRuleCooldown(event.target.value)}
                required
              />
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={ruleSilence}
                onChange={(event) => setRuleSilence(event.target.checked)}
              />
              {t("alertsRuleSilenceMaintenance")}
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={ruleEnabled}
                onChange={(event) => setRuleEnabled(event.target.checked)}
              />
              {t("alertsRuleEnabled")}
            </label>
            <div className="actions-row">
              <button
                type="submit"
                className="button primary"
                disabled={saveRule.isPending}
              >
                {t("save")}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setRuleOpen(false)}
              >
                {t("cancel")}
              </button>
            </div>
          </form>
        )}

        {data.rules.length === 0 ? (
          <p className="muted">{t("alertsNoRules")}</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("alertsRuleName")}</th>
                  <th>{t("alertsRuleEvent")}</th>
                  <th>{t("alertsRuleChannel")}</th>
                  <th>{t("alertsRuleThreshold")}</th>
                  <th>{t("alertsRuleLastTriggered")}</th>
                  {administrator && <th>{t("actions")}</th>}
                </tr>
              </thead>
              <tbody>
                {data.rules.map((rule) => (
                  <tr key={rule.id}>
                    <td>
                      <strong>{rule.name}</strong>
                      {rule.target_filter && (
                        <div className="muted">{rule.target_filter}</div>
                      )}
                    </td>
                    <td>{eventLabel(rule.event_type)}</td>
                    <td>{rule.channel_name}</td>
                    <td>
                      {rule.threshold !== null && rule.threshold !== undefined
                        ? rule.threshold
                        : "—"}
                    </td>
                    <td>
                      {rule.last_triggered_at ? (
                        <Timestamp value={rule.last_triggered_at} />
                      ) : (
                        "—"
                      )}
                    </td>
                    {administrator && (
                      <td className="actions-cell">
                        <button
                          type="button"
                          className="button compact"
                          onClick={() => openEditRule(rule)}
                        >
                          {t("edit")}
                        </button>
                        <button
                          type="button"
                          className="button compact"
                          onClick={() => {
                            if (window.confirm(t("alertsConfirmDeleteRule")))
                              deleteRule.mutate(rule.id);
                          }}
                        >
                          {t("alertsDelete")}
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>{t("alertsDeliveries")}</h2>
        </div>
        {data.deliveries.length === 0 ? (
          <p className="muted">{t("alertsNoDeliveries")}</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("time")}</th>
                  <th>{t("status")}</th>
                  <th>{t("alertsRuleChannel")}</th>
                  <th>{t("alertsRuleEvent")}</th>
                  <th>{t("alertsDeliverySummary")}</th>
                </tr>
              </thead>
              <tbody>
                {data.deliveries.map((delivery) => (
                  <tr key={delivery.id}>
                    <td>
                      <Timestamp value={delivery.created_at} />
                    </td>
                    <td>{statusBadge(delivery.status)}</td>
                    <td>{delivery.channel_name}</td>
                    <td>{eventLabel(delivery.event_type)}</td>
                    <td>
                      <strong>{delivery.subject}</strong>
                      <div className="muted">{delivery.summary}</div>
                      {delivery.error && (
                        <div className="muted">
                          <code>{delivery.error}</code>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
