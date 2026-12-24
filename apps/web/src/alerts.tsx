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
import { t, useLanguage } from "./copy";

type ChannelKind = AlertChannelInput["kind"];
type EventType = AlertRuleInput["event_type"];
type SmtpTlsMode = "auto" | "starttls" | "ssl" | "plain";

interface ChannelMeta {
  label: string;
  zhLabel: string;
  targetLabel: string;
  zhTargetLabel: string;
  targetPlaceholder: string;
  targetHint: string;
  zhTargetHint: string;
  guide: string;
  zhGuide: string;
  allowlistEnv: "NEXUS_ALERT_TARGETS" | "NEXUS_ALERT_SMTP_HOSTS";
  allowlistExample: string;
  defaultTarget?: string;
  usesSecret: boolean;
  secretRequiredOnCreate?: boolean;
  secretLabel?: string;
  zhSecretLabel?: string;
  secretPlaceholder?: string;
  secretHint?: string;
  zhSecretHint?: string;
}

const CHANNEL_META: Record<ChannelKind, ChannelMeta> = {
  webhook: {
    label: "Webhook",
    zhLabel: "通用 Webhook",
    targetLabel: "Webhook URL",
    zhTargetLabel: "Webhook 地址",
    targetPlaceholder: "https://hooks.example.com/nexus",
    targetHint:
      "HTTP(S) endpoint without query parameters. Receives JSON alert payloads via POST.",
    zhTargetHint:
      "填写不带查询参数的 HTTP(S) 地址，Nexus 将以 JSON POST 推送告警。",
    guide:
      "Sends a structured JSON payload (event_type, severity, subject, summary, occurred_at, metadata). Optionally sign requests with HMAC-SHA256 (X-Nexus-Signature) or Authorization: Bearer.",
    zhGuide:
      "发送标准 JSON 告警体（event_type、severity、subject、summary、occurred_at、metadata）。可选配置 HMAC-SHA256（X-Nexus-Signature）或 Bearer Token 鉴权。",
    allowlistEnv: "NEXUS_ALERT_TARGETS",
    allowlistExample: "https://hooks.example.com",
    usesSecret: true,
    secretLabel: "Signing secret / Bearer token (optional)",
    zhSecretLabel: "签名密钥或 Bearer 令牌（可选）",
    secretPlaceholder: "Leave empty for unsigned requests",
    secretHint:
      "Stored encrypted. Leave empty if the receiver requires no auth.",
    zhSecretHint: "加密保存；如果接收端无需鉴权可留空。",
  },
  telegram: {
    label: "Telegram",
    zhLabel: "Telegram 机器人",
    targetLabel: "Telegram Bot API base URL",
    zhTargetLabel: "Telegram API 基础地址",
    targetPlaceholder: "https://api.telegram.org",
    targetHint:
      "Base URL only — do NOT include /bot<token>/sendMessage (Nexus appends it automatically).",
    zhTargetHint:
      "仅填基础地址，不要包含 /bot<token>/sendMessage，系统会自动拼接。",
    guide:
      "Create a bot via @BotFather to get the Bot Token, then add the bot to your chat/group and fill in its Chat ID (groups usually start with -100). Allowlist https://api.telegram.org (or your reverse proxy) in NEXUS_ALERT_TARGETS.",
    zhGuide:
      "通过 @BotFather 创建机器人获取 Bot Token，将机器人拉入对话或群组后填写 Chat ID（超级群通常以 -100 开头）。需在 NEXUS_ALERT_TARGETS 中加入 https://api.telegram.org（或自建反代地址）。",
    allowlistEnv: "NEXUS_ALERT_TARGETS",
    allowlistExample: "https://api.telegram.org",
    defaultTarget: "https://api.telegram.org",
    usesSecret: true,
    secretRequiredOnCreate: true,
    secretLabel: "Bot token",
    zhSecretLabel: "机器人 Token（必填）",
    secretPlaceholder: "123456789:AAH...",
    secretHint: "Issued by @BotFather. Stored encrypted in Nexus.",
    zhSecretHint: "由 @BotFather 生成，将在 Nexus 中加密保存。",
  },
  discord: {
    label: "Discord",
    zhLabel: "Discord Webhook",
    targetLabel: "Discord Webhook URL",
    zhTargetLabel: "Discord Webhook 地址",
    targetPlaceholder: "https://discord.com/api/webhooks/1234567890/abcdef...",
    targetHint:
      "Paste the full webhook URL from Discord Server Settings → Integrations → Webhooks.",
    zhTargetHint:
      "在 Discord 服务器设置 → 整合 → Webhook 中复制完整 Webhook 地址。",
    guide:
      "Discord authenticates via the webhook URL path itself, so no separate secret is needed. Allowlist https://discord.com/api/webhooks in NEXUS_ALERT_TARGETS.",
    zhGuide:
      "Discord Webhook 已通过地址路径鉴权，无需额外填写密钥。在 NEXUS_ALERT_TARGETS 中加入前缀 https://discord.com/api/webhooks 即可。",
    allowlistEnv: "NEXUS_ALERT_TARGETS",
    allowlistExample: "https://discord.com/api/webhooks",
    usesSecret: false,
  },
  feishu: {
    label: "Feishu / Lark",
    zhLabel: "飞书 / Lark 机器人",
    targetLabel: "Feishu / Lark Webhook URL",
    zhTargetLabel: "飞书 / Lark 机器人 Webhook 地址",
    targetPlaceholder:
      "https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx-xxxx",
    targetHint:
      "Supports both Feishu (open.feishu.cn) and Lark (open.larksuite.com) custom bot hooks.",
    zhTargetHint:
      "支持飞书（open.feishu.cn）与国际版 Lark（open.larksuite.com）群自定义机器人地址。",
    guide:
      "Add a Custom Bot in your Feishu/Lark group settings and copy its Webhook URL. If Signature Verification is enabled on the bot, paste the signing secret below. Allowlist https://open.feishu.cn/open-apis/bot/v2/hook in NEXUS_ALERT_TARGETS.",
    zhGuide:
      "在飞书/Lark 群设置中添加「自定义机器人」并复制 Webhook 地址。如在安全设置中启用了「签名校验」，请在下方填入密钥。需在 NEXUS_ALERT_TARGETS 中加入 https://open.feishu.cn/open-apis/bot/v2/hook。",
    allowlistEnv: "NEXUS_ALERT_TARGETS",
    allowlistExample: "https://open.feishu.cn/open-apis/bot/v2/hook",
    usesSecret: true,
    secretLabel: "Signing secret (optional)",
    zhSecretLabel: "签名校验密钥（可选）",
    secretPlaceholder: "Only needed if signature verification is enabled",
    secretHint: "Matches the bot's Security → Signature verification secret.",
    zhSecretHint: "仅当机器人开启「签名校验」时需要填写。",
  },
  dingtalk: {
    label: "DingTalk",
    zhLabel: "钉钉机器人",
    targetLabel: "DingTalk Robot URL",
    zhTargetLabel: "钉钉机器人接口地址",
    targetPlaceholder: "https://oapi.dingtalk.com/robot/send",
    targetHint:
      "Base URL without ?access_token=... — pasting a full DingTalk webhook URL automatically extracts the token below.",
    zhTargetHint:
      "填写不含 ?access_token=... 的基础地址；直接粘贴完整钉钉 Webhook 地址会自动拆分出 Access Token。",
    guide:
      "In DingTalk group settings, add a Custom Robot. Allowlist https://oapi.dingtalk.com/robot/send in NEXUS_ALERT_TARGETS, fill in the robot's access_token, and optionally add the SEC... signing secret if Sign security is enabled.",
    zhGuide:
      "在钉钉群设置中添加「自定义机器人」。在 NEXUS_ALERT_TARGETS 中加入 https://oapi.dingtalk.com/robot/send，填入机器人的 access_token；若启用了「加签」安全设置，请同时填写 SEC 开头的加签密钥。",
    allowlistEnv: "NEXUS_ALERT_TARGETS",
    allowlistExample: "https://oapi.dingtalk.com/robot/send",
    defaultTarget: "https://oapi.dingtalk.com/robot/send",
    usesSecret: true,
    secretLabel: "Signing secret (optional, SEC...)",
    zhSecretLabel: "加签密钥（可选，SEC 开头）",
    secretPlaceholder: "SECxxxxxxxxxxxxxxxx",
    secretHint:
      "Required only if DingTalk robot Sign (加签) security is enabled.",
    zhSecretHint: "仅当钉钉机器人启用了「加签」安全验证时填写。",
  },
  bark: {
    label: "Bark",
    zhLabel: "Bark (iOS 推送)",
    targetLabel: "Bark push URL",
    zhTargetLabel: "Bark 推送地址",
    targetPlaceholder: "https://api.day.app/push",
    targetHint:
      "Use https://api.day.app/push (or your self-hosted /push endpoint) together with Device Key below, or use https://api.day.app/<device_key> directly.",
    zhTargetHint:
      "推荐使用 https://api.day.app/push（或自建 /push 地址）配合下方 Device Key；也可直接填 https://api.day.app/<device_key> 并留空密钥。",
    guide:
      "Bark pushes alerts directly to iOS/macOS devices. Using /push with an encrypted Device Key avoids exposing your key in the URL. Allowlist https://api.day.app (or your Bark server) in NEXUS_ALERT_TARGETS.",
    zhGuide:
      "Bark 用于向 iOS/macOS 推送告警。推荐使用 /push 接口并在下方加密保存 Device Key，避免密钥暴露在地址中。需在 NEXUS_ALERT_TARGETS 中加入 https://api.day.app 或自建服务地址。",
    allowlistEnv: "NEXUS_ALERT_TARGETS",
    allowlistExample: "https://api.day.app",
    defaultTarget: "https://api.day.app/push",
    usesSecret: true,
    secretLabel: "Bark device key (optional if in URL)",
    zhSecretLabel: "Bark Device Key（若地址未包含则必填）",
    secretPlaceholder: "22-character device key from Bark app",
    secretHint: "Sent as JSON device_key when pushing to /push.",
    zhSecretHint: "使用 /push 接口时将作为 device_key 加密发送。",
  },
  smtp: {
    label: "SMTP Email",
    zhLabel: "SMTP 邮件",
    targetLabel: "SMTP server (host:port)",
    zhTargetLabel: "SMTP 服务器（主机:端口）",
    targetPlaceholder: "smtp.example.com:587",
    targetHint:
      "Use host:port format (e.g. 587 for STARTTLS or 465 for SSL/TLS). Must match NEXUS_ALERT_SMTP_HOSTS exactly.",
    zhTargetHint:
      "使用 主机:端口 格式（如 587 用于 STARTTLS、465 用于 SSL/TLS），须与 NEXUS_ALERT_SMTP_HOSTS 完全一致。",
    guide:
      "Sends plain-text alert emails via SMTP. Configure NEXUS_ALERT_SMTP_HOSTS with the exact host:port. For Gmail/QQ/163/iCloud, use an App Password rather than your account login password.",
    zhGuide:
      "通过 SMTP 发送告警邮件。请在 NEXUS_ALERT_SMTP_HOSTS 中配置完全一致的 host:port。QQ/163/Gmail 等邮箱请使用授权码或应用专用密码。",
    allowlistEnv: "NEXUS_ALERT_SMTP_HOSTS",
    allowlistExample: "smtp.example.com:587",
    usesSecret: true,
    secretLabel: "SMTP password / app password (optional)",
    zhSecretLabel: "SMTP 密码 / 授权码（可选）",
    secretPlaceholder: "App password or SMTP credential",
    secretHint:
      "Used together with SMTP username when authentication is required.",
    zhSecretHint: "需要认证时与 SMTP 用户名配合使用，将加密保存。",
  },
};

const CHANNEL_KINDS: ChannelKind[] = [
  "webhook",
  "telegram",
  "discord",
  "feishu",
  "dingtalk",
  "bark",
  "smtp",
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
  { value: "storage_unhealthy", labelKey: "alertsEventStorageUnhealthy" },
  { value: "storage_recovered", labelKey: "alertsEventStorageRecovered" },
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

function targetMatchesAllowlist(
  kind: ChannelKind,
  rawTarget: string,
  allowedTargets: string[],
  allowedSmtpHosts: string[],
): boolean {
  const value = rawTarget.trim().replace(/\/+$/, "");
  if (!value) return true;
  if (kind === "smtp") {
    return allowedSmtpHosts.some(
      (host) => host.toLowerCase() === value.toLowerCase(),
    );
  }
  return allowedTargets.some((allowed) => {
    const prefix = allowed.replace(/\/+$/, "");
    return value === prefix || value.startsWith(prefix + "/");
  });
}

function channelSummary(channel: AlertChannelView, isZh: boolean): string {
  const cfg = (channel.config ?? {}) as Record<string, unknown>;
  const parts: string[] = [];
  if (channel.kind === "webhook") {
    parts.push(cfg.auth_mode === "bearer" ? "Bearer" : "HMAC-SHA256");
  } else if (channel.kind === "telegram" && cfg.chat_id) {
    parts.push(`chat ${String(cfg.chat_id)}`);
    if (cfg.message_thread_id)
      parts.push(`topic ${String(cfg.message_thread_id)}`);
  } else if (channel.kind === "discord" && cfg.username) {
    parts.push(String(cfg.username));
  } else if (channel.kind === "dingtalk" && cfg.has_access_token) {
    parts.push(isZh ? "已填 Token" : "Token set");
  } else if (channel.kind === "bark") {
    if (cfg.group)
      parts.push(`${isZh ? "分组" : "Group"}: ${String(cfg.group)}`);
    if (cfg.level) parts.push(String(cfg.level));
  } else if (channel.kind === "smtp") {
    const to = Array.isArray(cfg.to_addrs)
      ? cfg.to_addrs.join(", ")
      : String(cfg.to_addrs ?? "");
    if (to) parts.push(`→ ${to}`);
  }
  if (CHANNEL_META[channel.kind].usesSecret) {
    parts.push(
      channel.has_secret
        ? t("alertsChannelSecretSet")
        : t("alertsChannelNoSecret"),
    );
  }
  return parts.join(" · ");
}

function inferSmtpTlsMode(cfg: Record<string, unknown>): SmtpTlsMode {
  if (cfg.use_ssl === undefined && cfg.use_starttls === undefined)
    return "auto";
  if (cfg.use_ssl === true) return "ssl";
  if (cfg.use_starttls === true) return "starttls";
  return "plain";
}

export function Alerts({ administrator }: { administrator: boolean }) {
  const isZh = useLanguage() === "zh-CN";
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
  const [chThreadId, setChThreadId] = useState("");
  const [chDiscordUser, setChDiscordUser] = useState("");
  const [chDingTalkToken, setChDingTalkToken] = useState("");
  const [chGroup, setChGroup] = useState("Nexus");
  const [chBarkLevel, setChBarkLevel] = useState("");
  const [chSmtpFrom, setChSmtpFrom] = useState("");
  const [chSmtpTo, setChSmtpTo] = useState("");
  const [chSmtpUser, setChSmtpUser] = useState("");
  const [chSmtpTls, setChSmtpTls] = useState<SmtpTlsMode>("auto");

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
      setChDingTalkToken("");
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

  function suggestedTargetFor(kind: ChannelKind): string {
    const allowedHttp = overview.data?.allowed_targets ?? [];
    const allowedSmtp = overview.data?.allowed_smtp_hosts ?? [];
    if (kind === "smtp") return allowedSmtp[0] ?? "";
    const meta = CHANNEL_META[kind];
    if (meta.defaultTarget) {
      const matched = allowedHttp.find(
        (entry) =>
          meta.defaultTarget === entry ||
          meta.defaultTarget!.startsWith(entry.replace(/\/+$/, "") + "/"),
      );
      if (matched) return meta.defaultTarget;
      return meta.defaultTarget;
    }
    return allowedHttp[0] ?? "";
  }

  function handleKindChange(nextKind: ChannelKind) {
    const prevMeta = CHANNEL_META[chKind];
    setChKind(nextKind);
    if (!editingChannel) {
      const currentTrimmed = chTarget.trim();
      const wasDefaultOrEmpty =
        !currentTrimmed ||
        currentTrimmed === prevMeta.defaultTarget ||
        (overview.data?.allowed_targets ?? []).includes(currentTrimmed) ||
        (overview.data?.allowed_smtp_hosts ?? []).includes(currentTrimmed);
      if (wasDefaultOrEmpty) {
        setChTarget(suggestedTargetFor(nextKind));
      }
    }
    if (nextKind !== chKind) {
      setChSecret("");
      setChDingTalkToken("");
      setChClearSecret(false);
    }
  }

  function handleTargetChange(nextValue: string) {
    if (chKind === "dingtalk" && nextValue.includes("access_token=")) {
      try {
        const parsed = new URL(nextValue.trim());
        const token = parsed.searchParams.get("access_token");
        if (token) {
          setChDingTalkToken(token);
          setChTarget(`${parsed.origin}${parsed.pathname}`);
          return;
        }
      } catch {
        /* Keep user input as-is if not yet a valid URL */
      }
    }
    setChTarget(nextValue);
  }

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
    setChThreadId("");
    setChDiscordUser("");
    setChDingTalkToken("");
    setChGroup("Nexus");
    setChBarkLevel("");
    setChSmtpFrom("");
    setChSmtpTo("");
    setChSmtpUser("");
    setChSmtpTls("auto");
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
    setChThreadId(
      cfg.message_thread_id != null ? String(cfg.message_thread_id) : "",
    );
    setChDiscordUser(String(cfg.username ?? ""));
    setChDingTalkToken("");
    setChGroup(String(cfg.group ?? "Nexus"));
    setChBarkLevel(String(cfg.level ?? ""));
    setChSmtpFrom(String(cfg.from_addr ?? ""));
    setChSmtpTo(
      Array.isArray(cfg.to_addrs)
        ? cfg.to_addrs.join(", ")
        : String(cfg.to_addrs ?? ""),
    );
    setChSmtpUser(String(cfg.username ?? ""));
    setChSmtpTls(inferSmtpTlsMode(cfg));
    setChannelOpen(true);
  }

  function submitChannel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const config: Record<string, string | number | boolean | string[]> = {};
    if (chKind === "webhook") config.auth_mode = chAuthMode;
    if (chKind === "telegram") {
      if (chChatId.trim()) config.chat_id = chChatId.trim();
      if (chThreadId.trim())
        config.message_thread_id = Number(chThreadId.trim());
    }
    if (chKind === "discord" && chDiscordUser.trim()) {
      config.username = chDiscordUser.trim();
    }
    if (chKind === "dingtalk" && chDingTalkToken.trim()) {
      config.access_token = chDingTalkToken.trim();
    }
    if (chKind === "bark") {
      if (chGroup.trim()) config.group = chGroup.trim();
      if (chBarkLevel) config.level = chBarkLevel;
    }
    if (chKind === "smtp") {
      if (chSmtpFrom.trim()) config.from_addr = chSmtpFrom.trim();
      if (chSmtpTo.trim()) config.to_addrs = chSmtpTo.trim();
      if (chSmtpUser.trim()) config.username = chSmtpUser.trim();
      if (chSmtpTls === "ssl") {
        config.use_ssl = true;
        config.use_starttls = false;
      } else if (chSmtpTls === "starttls") {
        config.use_ssl = false;
        config.use_starttls = true;
      } else if (chSmtpTls === "plain") {
        config.use_ssl = false;
        config.use_starttls = false;
      }
    }
    const usesSecret = CHANNEL_META[chKind].usesSecret;
    const body: AlertChannelInput = {
      name: chName.trim(),
      kind: chKind,
      target: chTarget.trim(),
      config,
      secret: usesSecret && chSecret ? chSecret : null,
      clear_secret: usesSecret ? chClearSecret : true,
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

  const activeMeta = CHANNEL_META[chKind];
  const relevantAllowlist =
    chKind === "smtp" ? data.allowed_smtp_hosts : data.allowed_targets;
  const targetAllowed = targetMatchesAllowlist(
    chKind,
    chTarget,
    data.allowed_targets,
    data.allowed_smtp_hosts,
  );
  const sameTarget =
    editingChannel?.kind === chKind &&
    editingChannel.target === chTarget.trim().replace(/\/+$/, "") &&
    (chKind !== "smtp" ||
      String(editingChannel.config.username ?? "") === chSmtpUser.trim());
  const secretRequired =
    Boolean(activeMeta.secretRequiredOnCreate) &&
    (!sameTarget || !editingChannel?.has_secret || chClearSecret);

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

      <section className="panel editor">
        <div className="panel-head">
          <h2>{t("alertsChannels")}</h2>
        </div>
        {data.allowed_targets.length === 0 &&
        data.allowed_smtp_hosts.length === 0 ? (
          <div
            className="callout"
            data-tone="warn"
            style={{ marginBottom: "0.75rem" }}
          >
            <strong>{t("alertsAllowlistEmpty")}</strong>
            <span className="muted">
              {isZh
                ? "示例：NEXUS_ALERT_TARGETS=https://api.telegram.org,https://discord.com/api/webhooks 或 NEXUS_ALERT_SMTP_HOSTS=smtp.example.com:587"
                : "Example: NEXUS_ALERT_TARGETS=https://api.telegram.org,https://discord.com/api/webhooks or NEXUS_ALERT_SMTP_HOSTS=smtp.example.com:587"}
            </span>
          </div>
        ) : (
          <p
            className="muted"
            style={{ marginBottom: "0.75rem", fontSize: "0.84rem" }}
          >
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
                placeholder={isZh ? "例如：运维告警群" : "e.g. Ops Alerts"}
                maxLength={100}
                required
              />
            </label>

            <label>
              {t("alertsChannelKind")}
              <select
                value={chKind}
                onChange={(event) =>
                  handleKindChange(event.target.value as ChannelKind)
                }
              >
                {CHANNEL_KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {isZh
                      ? CHANNEL_META[kind].zhLabel
                      : CHANNEL_META[kind].label}
                  </option>
                ))}
              </select>
            </label>

            <div className="callout form-span-full" role="note">
              <strong>{isZh ? activeMeta.zhLabel : activeMeta.label}</strong>
              <span className="muted">
                {isZh ? activeMeta.zhGuide : activeMeta.guide}
              </span>
            </div>

            <label className="form-span-full">
              {isZh ? activeMeta.zhTargetLabel : activeMeta.targetLabel}
              <input
                value={chTarget}
                onChange={(event) => handleTargetChange(event.target.value)}
                placeholder={activeMeta.targetPlaceholder}
                maxLength={2048}
                required
              />
              <small className="muted">
                {isZh ? activeMeta.zhTargetHint : activeMeta.targetHint}
              </small>
              {relevantAllowlist.length > 0 && (
                <div className="chip-row">
                  <small className="muted">
                    {isZh ? "可用白名单前缀：" : "Allowlisted:"}
                  </small>
                  {relevantAllowlist.map((entry) => (
                    <button
                      key={entry}
                      type="button"
                      className="chip-btn"
                      onClick={() => setChTarget(entry)}
                    >
                      {entry}
                    </button>
                  ))}
                </div>
              )}
              {chTarget.trim() && !targetAllowed && (
                <small style={{ color: "var(--warn)" }}>
                  {isZh
                    ? `当前地址未命中 ${activeMeta.allowlistEnv} 白名单，保存时会返回 403。请先将 ${activeMeta.allowlistExample} 加入 ${activeMeta.allowlistEnv}。`
                    : `Target is not covered by ${activeMeta.allowlistEnv} and will be rejected on save. Add ${activeMeta.allowlistExample} to ${activeMeta.allowlistEnv}.`}
                </small>
              )}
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
              <>
                <label>
                  {t("alertsChannelChatId")}
                  <input
                    value={chChatId}
                    onChange={(event) => setChChatId(event.target.value)}
                    placeholder="-1001234567890"
                    required
                  />
                  <small className="muted">
                    {isZh
                      ? "个人对话为正数 ID，群组/频道通常为 -100 开头的负数。"
                      : "Numeric user ID or negative group/channel ID (e.g. -100...)."}
                  </small>
                </label>
                <label>
                  {isZh ? "话题 ID（可选）" : "Topic / thread ID (optional)"}
                  <input
                    type="number"
                    min={1}
                    value={chThreadId}
                    onChange={(event) => setChThreadId(event.target.value)}
                    placeholder="42"
                  />
                  <small className="muted">
                    {isZh
                      ? "仅用于启用了 Topics 功能的超级群子话题。"
                      : "Optional message_thread_id for Telegram forum supergroups."}
                  </small>
                </label>
              </>
            )}

            {chKind === "discord" && (
              <label>
                {isZh
                  ? "机器人显示名称（可选）"
                  : "Bot display name (optional)"}
                <input
                  value={chDiscordUser}
                  onChange={(event) => setChDiscordUser(event.target.value)}
                  placeholder="Nexus Alerts"
                  maxLength={80}
                />
                <small className="muted">
                  {isZh
                    ? "留空则使用 Discord Webhook 默认名称。"
                    : "Overrides the webhook's default username in Discord."}
                </small>
              </label>
            )}

            {chKind === "dingtalk" && (
              <label>
                {isZh ? "机器人 Access Token" : "Robot access token"}
                <input
                  type="password"
                  autoComplete="new-password"
                  value={chDingTalkToken}
                  onChange={(event) => setChDingTalkToken(event.target.value)}
                  placeholder={
                    sameTarget && editingChannel?.config.has_access_token
                      ? t("alertsChannelKeepSecret")
                      : "xxxxxxxxxxxxxxxxxxxxxxxx"
                  }
                  maxLength={256}
                />
                <small className="muted">
                  {isZh
                    ? "对应钉钉 Webhook URL 中 ?access_token= 后面的值。"
                    : "The access_token parameter from your DingTalk custom robot URL."}
                </small>
              </label>
            )}

            {chKind === "bark" && (
              <>
                <label>
                  {t("alertsChannelGroup")}
                  <input
                    value={chGroup}
                    onChange={(event) => setChGroup(event.target.value)}
                    placeholder="Nexus"
                  />
                </label>
                <label>
                  {isZh
                    ? "推送提醒级别（可选）"
                    : "Notification level (optional)"}
                  <select
                    value={chBarkLevel}
                    onChange={(event) => setChBarkLevel(event.target.value)}
                  >
                    <option value="">
                      {isZh ? "默认（active）" : "Default (active)"}
                    </option>
                    <option value="timeSensitive">
                      {isZh ? "时效性通知（timeSensitive）" : "Time sensitive"}
                    </option>
                    <option value="critical">
                      {isZh
                        ? "重要警告（critical）"
                        : "Critical (bypass silent)"}
                    </option>
                    <option value="passive">
                      {isZh ? "静默通知（passive）" : "Passive"}
                    </option>
                  </select>
                </label>
              </>
            )}

            {chKind === "smtp" && (
              <>
                <label>
                  {isZh ? "TLS 加密模式" : "TLS encryption"}
                  <select
                    value={chSmtpTls}
                    onChange={(event) =>
                      setChSmtpTls(event.target.value as SmtpTlsMode)
                    }
                  >
                    <option value="auto">
                      {isZh
                        ? "自动（465 用 SSL，其余用 STARTTLS）"
                        : "Auto (SSL on 465, STARTTLS otherwise)"}
                    </option>
                    <option value="starttls">STARTTLS (port 587)</option>
                    <option value="ssl">SSL / TLS (port 465)</option>
                    <option value="plain">
                      {isZh
                        ? "不加密（仅内网中继）"
                        : "Plain (internal relay only)"}
                    </option>
                  </select>
                </label>
                <label>
                  {t("alertsChannelSmtpFrom")}
                  <input
                    type="email"
                    value={chSmtpFrom}
                    onChange={(event) => setChSmtpFrom(event.target.value)}
                    placeholder="alerts@example.com"
                    required
                  />
                </label>
                <label>
                  {t("alertsChannelSmtpTo")}
                  <input
                    value={chSmtpTo}
                    onChange={(event) => setChSmtpTo(event.target.value)}
                    placeholder="ops@example.com, admin@example.com"
                    required
                  />
                </label>
                <label>
                  {t("alertsChannelSmtpUser")}
                  <input
                    value={chSmtpUser}
                    onChange={(event) => setChSmtpUser(event.target.value)}
                    placeholder="alerts@example.com"
                  />
                </label>
              </>
            )}

            {activeMeta.usesSecret && (
              <label>
                {isZh ? activeMeta.zhSecretLabel : activeMeta.secretLabel}
                <input
                  type="password"
                  autoComplete="new-password"
                  value={chSecret}
                  onChange={(event) => setChSecret(event.target.value)}
                  placeholder={
                    sameTarget && editingChannel?.has_secret
                      ? t("alertsChannelKeepSecret")
                      : activeMeta.secretPlaceholder
                  }
                  required={secretRequired}
                  maxLength={4096}
                />
                {(isZh ? activeMeta.zhSecretHint : activeMeta.secretHint) && (
                  <small className="muted">
                    {isZh ? activeMeta.zhSecretHint : activeMeta.secretHint}
                  </small>
                )}
                {!data.vault_enabled && (chSecret || secretRequired) && (
                  <small style={{ color: "var(--warn)" }}>
                    {isZh
                      ? "尚未配置 NEXUS_AI_ENCRYPTION_KEY，无法加密保存密钥。"
                      : "Configure NEXUS_AI_ENCRYPTION_KEY before saving encrypted secrets."}
                  </small>
                )}
              </label>
            )}

            {activeMeta.usesSecret && editingChannel?.has_secret && (
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={chClearSecret}
                  onChange={(event) => setChClearSecret(event.target.checked)}
                />
                <span>{t("alertsChannelClearSecret")}</span>
              </label>
            )}

            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={chEnabled}
                onChange={(event) => setChEnabled(event.target.checked)}
              />
              <span>{t("alertsChannelEnabled")}</span>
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
                  {administrator && <th>{t("alertsChannelTarget")}</th>}
                  <th>{t("status")}</th>
                  {administrator && <th>{t("actions")}</th>}
                </tr>
              </thead>
              <tbody>
                {data.channels.map((channel) => (
                  <tr key={channel.id}>
                    <td>
                      <strong>{channel.name}</strong>
                      {administrator && (
                        <div className="muted">
                          {channelSummary(channel, isZh)}
                        </div>
                      )}
                    </td>
                    <td>
                      <Badge tone="muted">
                        {isZh
                          ? CHANNEL_META[channel.kind].zhLabel
                          : CHANNEL_META[channel.kind].label}
                      </Badge>
                    </td>
                    {administrator && (
                      <td>
                        <code>{channel.target}</code>
                      </td>
                    )}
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

      <section className="panel editor">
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
                    {item.name} (
                    {isZh
                      ? CHANNEL_META[item.kind].zhLabel
                      : CHANNEL_META[item.kind].label}
                    )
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
              <span>{t("alertsRuleSilenceMaintenance")}</span>
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={ruleEnabled}
                onChange={(event) => setRuleEnabled(event.target.checked)}
              />
              <span>{t("alertsRuleEnabled")}</span>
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

      <section className="panel editor">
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
