import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import type { RegisteredApp } from "./api";
import { setLanguage, setTheme, t, useLanguage, useTheme } from "./copy";
import type { View } from "./dashboard";

type Schemas = components["schemas"];
type RegistryView = Schemas["RegistryView"];
type ModelInventoryView = Schemas["ModelInventoryView"];

interface CommandItem {
  id: string;
  group: "navigation" | "applications" | "nodes" | "models" | "actions";
  title: string;
  subtitle?: string;
  badge?: string;
  keywords: string;
  run: () => void;
}

const VIEW_META: Record<
  View,
  { path: string; en: string; zh: string; keywords: string }
> = {
  overview: {
    path: "/",
    en: "Overview",
    zh: "总览",
    keywords: "dashboard home host metrics zonglan shouye",
  },
  statusMonitor: {
    path: "/status",
    en: "Status",
    zh: "运行状态",
    keywords: "uptime monitor heartbeat latency incidents zhuangtai jiankong",
  },
  alerts: {
    path: "/alerts",
    en: "Alerts",
    zh: "告警通知",
    keywords:
      "alert rules notification webhook telegram discord feishu dingtalk bark smtp gaojing tongzhi",
  },
  applications: {
    path: "/applications",
    en: "Applications",
    zh: "应用",
    keywords: "apps services docker containers logs stats yingyong rongqi",
  },
  passwords: {
    path: "/passwords",
    en: "Password manager",
    zh: "密码管理器",
    keywords: "vault secrets credentials mima miyao",
  },
  catalog: {
    path: "/catalog",
    en: "Catalog",
    zh: "应用目录",
    keywords: "templates yaml install deploy vllm n8n qdrant mulu moban",
  },
  deployments: {
    path: "/deployments",
    en: "Deployments",
    zh: "部署",
    keywords: "compose stack release rollback bushu",
  },
  aiGateway: {
    path: "/ai-gateway",
    en: "Model gateway",
    zh: "模型网关",
    keywords:
      "llm litellm openai providers keys quota budget cost fallback moxing wangguan",
  },
  lmstudio: {
    path: "/lmstudio",
    en: "LM Studio",
    zh: "LM Studio",
    keywords: "lms local models chat download reasoning",
  },
  ollama: {
    path: "/ollama",
    en: "Ollama",
    zh: "Ollama",
    keywords: "local models vram pull keep_alive",
  },
  workflows: {
    path: "/workflows",
    en: "Workflows",
    zh: "工作流",
    keywords: "comfyui gallery image prompt parameters gongzuoliu huaku",
  },
  tavernSync: {
    path: "/tavern-sync",
    en: "SillyTavern sync",
    zh: "SillyTavern 同步",
    keywords:
      "syncthing device chats characters worlds 酒馆 多设备 聊天记录 tongbu jiuguan",
  },
  openlist: {
    path: "/openlist",
    en: "OpenList / AList",
    zh: "OpenList 网盘",
    keywords:
      "alist openlist webdav storage cloud drive mount tasks offline download wangpan cunchu",
  },
  modelInventory: {
    path: "/models",
    en: "Model assets",
    zh: "模型资产",
    keywords:
      "inventory gguf safetensors checkpoints lora duplicates weights moxing zichan",
  },
  mcpGateway: {
    path: "/mcp",
    en: "MCP gateway",
    zh: "MCP 网关",
    keywords: "mcp servers tools sse streamable http tokens",
  },
  networkRules: {
    path: "/network",
    en: "Network rules",
    zh: "网络规则",
    keywords: "caddy mihomo sing-box proxy tls ingress egress wangluo daili",
  },
  appAuth: {
    path: "/app-auth",
    en: "App login portal",
    zh: "应用登录网关",
    keywords:
      "comfyui login portal forward auth sso gate password qdrant searxng denglu wangguan menhu",
  },
  nodes: {
    path: "/nodes",
    en: "Nodes",
    zh: "节点",
    keywords: "agents enrollment remote docker maintenance version jiedian",
  },
  compute: {
    path: "/gpu",
    en: "GPU & tasks",
    zh: "GPU 与任务",
    keywords: "cuda metal rocm intel vram scheduler jobs suanli xianka",
  },
  backups: {
    path: "/backups",
    en: "Backups",
    zh: "备份",
    keywords:
      "snapshot restore schedule webdav openlist encryption beifen huifu",
  },
  appearance: {
    path: "/appearance",
    en: "Appearance",
    zh: "界面外观",
    keywords: "css custom theme preset style waiguan yangshi",
  },
  security: {
    path: "/security",
    en: "Security",
    zh: "账户与安全",
    keywords: "users sessions mfa totp 2fa password iam anquan yonghu huihua",
  },
  audit: {
    path: "/audit",
    en: "Audit log",
    zh: "审计日志",
    keywords: "audit search export csv json events shenji rizhi",
  },
};

const copyEn = {
  title: "Command palette",
  trigger: "Quick jump…",
  placeholder: "Search pages, apps, nodes, models, or actions…",
  empty: "No matching commands.",
  groups: {
    navigation: "Pages",
    applications: "Applications",
    nodes: "Nodes",
    models: "Model assets",
    actions: "Quick actions",
  },
  current: "Current",
  openExternal: "Open UI",
  actions: {
    langEn: "Switch language to English",
    langZh: "Switch language to 简体中文",
    themeSystem: "Theme: System",
    themeLight: "Theme: Light",
    themeDark: "Theme: Dark",
    refresh: "Refresh console data",
    probeNow: "Run status check now",
    safeCss: "Open CSS safe mode (?safe-css=1)",
    signOut: "Sign out",
  },
  hintMove: "Navigate",
  hintRun: "Select",
  hintClose: "Close",
};

const copyZh = {
  title: "全局命令面板",
  trigger: "快捷搜索…",
  placeholder: "搜索页面、应用、节点、模型或快捷操作…",
  empty: "没有匹配的命令。",
  groups: {
    navigation: "页面导航",
    applications: "已注册应用",
    nodes: "分布式节点",
    models: "模型资产",
    actions: "快捷操作",
  },
  current: "当前页",
  openExternal: "打开界面",
  actions: {
    langEn: "切换语言为 English",
    langZh: "切换语言为 简体中文",
    themeSystem: "切换主题：跟随系统",
    themeLight: "切换主题：浅色模式",
    themeDark: "切换主题：深色模式",
    refresh: "刷新当前数据",
    probeNow: "立即执行服务巡检",
    safeCss: "以 CSS 安全模式打开 (?safe-css=1)",
    signOut: "退出登录",
  },
  hintMove: "上下选择",
  hintRun: "执行",
  hintClose: "关闭",
};

function fuzzySubsequence(haystack: string, needle: string): boolean {
  let pos = 0;
  for (let i = 0; i < haystack.length && pos < needle.length; i += 1) {
    if (haystack[i] === needle[pos]) pos += 1;
  }
  return pos === needle.length;
}

function scoreItem(item: CommandItem, query: string): number {
  const trimmed = query.trim().toLowerCase();
  if (!trimmed) return 1;
  const titleLower = item.title.toLowerCase();
  const subLower = (item.subtitle ?? "").toLowerCase();
  const full = `${titleLower} ${subLower} ${item.keywords.toLowerCase()}`;
  const tokens = trimmed.split(/\s+/).filter(Boolean);
  let score = 0;
  for (const token of tokens) {
    if (titleLower.startsWith(token)) {
      score += 50;
    } else if (titleLower.includes(token)) {
      score += 30;
    } else if (subLower.includes(token)) {
      score += 20;
    } else if (full.includes(token)) {
      score += 12;
    } else if (token.length >= 2 && fuzzySubsequence(full, token)) {
      score += 5;
    } else {
      return 0;
    }
  }
  return score;
}

export function CommandPaletteTrigger({ onOpen }: { onOpen: () => void }) {
  const currentLanguage = useLanguage();
  const copy = currentLanguage === "zh-CN" ? copyZh : copyEn;
  const isMac =
    typeof navigator !== "undefined" && /mac/i.test(navigator.platform);
  return (
    <button
      type="button"
      className="cmd-trigger"
      onClick={onOpen}
      aria-keyshortcuts="Control+K Meta+K"
    >
      <span>{copy.trigger}</span>
      <kbd>{isMac ? "⌘K" : "Ctrl+K"}</kbd>
    </button>
  );
}

export function CommandPalette({
  open,
  onOpenChange,
  allowedViews,
  currentView,
  onNavigate,
  onSignOut,
  canOperateMonitor,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  allowedViews: readonly View[];
  currentView: View;
  onNavigate: (view: View) => void;
  onSignOut: () => void;
  canOperateMonitor: boolean;
}) {
  const currentLanguage = useLanguage();
  const currentTheme = useTheme();
  const queryClient = useQueryClient();
  const copy = currentLanguage === "zh-CN" ? copyZh : copyEn;
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (
        (event.ctrlKey || event.metaKey) &&
        !event.altKey &&
        event.key.toLowerCase() === "k"
      ) {
        event.preventDefault();
        setQuery("");
        setActiveIndex(0);
        onOpenChange(!open);
      } else if (event.key === "Escape" && open) {
        event.preventDefault();
        setQuery("");
        setActiveIndex(0);
        onOpenChange(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (open) {
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;
      requestAnimationFrame(() => inputRef.current?.focus());
    } else if (previousFocusRef.current) {
      previousFocusRef.current.focus();
      previousFocusRef.current = null;
    }
  }, [open]);

  function closePalette() {
    setQuery("");
    setActiveIndex(0);
    onOpenChange(false);
  }

  const appsQuery = useQuery({
    queryKey: ["apps"],
    queryFn: ({ signal }) => api<RegisteredApp[]>("/apps", { signal }),
    enabled: open,
    staleTime: 30_000,
    retry: false,
  });

  const nodesQuery = useQuery({
    queryKey: ["nodes"],
    queryFn: ({ signal }) => api<RegistryView>("/nodes", { signal }),
    enabled: open && allowedViews.includes("nodes"),
    staleTime: 30_000,
    retry: false,
  });

  const modelsQuery = useQuery({
    queryKey: ["model-inventory"],
    queryFn: ({ signal }) =>
      api<ModelInventoryView>("/models/inventory", { signal }),
    enabled: open && allowedViews.includes("modelInventory"),
    staleTime: 30_000,
    retry: false,
  });

  const allItems = useMemo<CommandItem[]>(() => {
    const items: CommandItem[] = [];

    for (const view of allowedViews) {
      const meta = VIEW_META[view];
      items.push({
        id: `nav-${view}`,
        group: "navigation",
        title: t(view),
        subtitle: meta.path,
        badge: view === currentView ? copy.current : undefined,
        keywords: `${meta.en} ${meta.zh} ${meta.path} ${meta.keywords}`,
        run: () => onNavigate(view),
      });
    }

    for (const app of appsQuery.data ?? []) {
      const hasUrl = app.web_ui && Boolean(app.ui_url);
      items.push({
        id: `app-${app.id}`,
        group: "applications",
        title: app.name,
        subtitle: hasUrl ? app.ui_url : app.kind,
        badge: hasUrl ? copy.openExternal : undefined,
        keywords: `app application ${app.name} ${app.kind} ${app.ui_url}`,
        run: () => {
          if (hasUrl) {
            window.open(app.ui_url, "_blank", "noopener,noreferrer");
          } else {
            onNavigate("applications");
          }
        },
      });
    }

    for (const node of nodesQuery.data?.nodes ?? []) {
      const metaParts = [node.status, node.group_name].filter(Boolean);
      items.push({
        id: `node-${node.id}`,
        group: "nodes",
        title: node.name,
        subtitle: metaParts.join(" · "),
        keywords: `node agent ${node.name} ${node.status} ${node.group_name ?? ""} ${(node.tags ?? []).join(" ")}`,
        run: () => onNavigate("nodes"),
      });
    }

    for (const asset of (modelsQuery.data?.items ?? []).slice(0, 60)) {
      items.push({
        id: `model-${asset.id}`,
        group: "models",
        title: asset.name,
        subtitle: `${asset.node_name} · ${asset.category}`,
        keywords: `model weight ${asset.name} ${asset.rel_path} ${asset.node_name} ${asset.category}`,
        run: () => onNavigate("modelInventory"),
      });
    }

    if (currentLanguage !== "en") {
      items.push({
        id: "action-lang-en",
        group: "actions",
        title: copy.actions.langEn,
        keywords: "language english en yuyan yingwen 切换英文",
        run: () => setLanguage("en"),
      });
    }
    if (currentLanguage !== "zh-CN") {
      items.push({
        id: "action-lang-zh",
        group: "actions",
        title: copy.actions.langZh,
        keywords: "language chinese zh 简体中文 中文 zhongwen yuyan",
        run: () => setLanguage("zh-CN"),
      });
    }

    if (currentTheme !== "system") {
      items.push({
        id: "action-theme-system",
        group: "actions",
        title: copy.actions.themeSystem,
        keywords: "theme system auto zhuti xitong",
        run: () => setTheme("system"),
      });
    }
    if (currentTheme !== "light") {
      items.push({
        id: "action-theme-light",
        group: "actions",
        title: copy.actions.themeLight,
        keywords: "theme light mode zhuti qianse 浅色",
        run: () => setTheme("light"),
      });
    }
    if (currentTheme !== "dark") {
      items.push({
        id: "action-theme-dark",
        group: "actions",
        title: copy.actions.themeDark,
        keywords: "theme dark mode zhuti shense 深色 暗色",
        run: () => setTheme("dark"),
      });
    }

    items.push({
      id: "action-refresh",
      group: "actions",
      title: copy.actions.refresh,
      keywords: "refresh reload invalidate sync shuaxin",
      run: () => {
        void queryClient.invalidateQueries();
      },
    });

    if (canOperateMonitor && allowedViews.includes("statusMonitor")) {
      items.push({
        id: "action-probe",
        group: "actions",
        title: copy.actions.probeNow,
        keywords: "status check probe monitor xunjian tance",
        run: () => {
          onNavigate("statusMonitor");
          void api("/monitor/check", { method: "POST" }).finally(() => {
            void queryClient.invalidateQueries({ queryKey: ["monitor"] });
          });
        },
      });
    }

    items.push({
      id: "action-safe-css",
      group: "actions",
      title: copy.actions.safeCss,
      keywords: "safe css mode appearance rescue anquan moshi",
      run: () => {
        const url = new URL(window.location.href);
        url.searchParams.set("safe-css", "1");
        window.location.assign(url.toString());
      },
    });

    items.push({
      id: "action-signout",
      group: "actions",
      title: copy.actions.signOut,
      keywords: "sign out logout exit tuichu dengchu",
      run: () => onSignOut(),
    });

    return items;
  }, [
    allowedViews,
    appsQuery.data,
    canOperateMonitor,
    copy,
    currentLanguage,
    currentTheme,
    currentView,
    modelsQuery.data,
    nodesQuery.data,
    onNavigate,
    onSignOut,
    queryClient,
  ]);

  const filtered = useMemo(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      const grouped: CommandItem[] = [];
      let appCount = 0;
      let nodeCount = 0;
      let modelCount = 0;
      for (const item of allItems) {
        if (item.group === "applications") {
          if (appCount >= 5) continue;
          appCount += 1;
        } else if (item.group === "nodes") {
          if (nodeCount >= 5) continue;
          nodeCount += 1;
        } else if (item.group === "models") {
          if (modelCount >= 4) continue;
          modelCount += 1;
        }
        grouped.push(item);
      }
      return grouped;
    }
    return allItems
      .map((item) => ({ item, score: scoreItem(item, trimmed) }))
      .filter((entry) => entry.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 30)
      .map((entry) => entry.item);
  }, [allItems, query]);

  const clampedIndex =
    filtered.length === 0 ? -1 : Math.min(activeIndex, filtered.length - 1);
  const activeItem = clampedIndex >= 0 ? filtered[clampedIndex] : undefined;

  useEffect(() => {
    if (!open || !activeItem) return;
    const el = document.getElementById(`cmd-opt-${activeItem.id}`);
    el?.scrollIntoView({ block: "nearest" });
  }, [open, activeItem]);

  if (!open) return null;

  function execute(item: CommandItem) {
    closePalette();
    item.run();
  }

  function handleInputKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev + 1) % filtered.length);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex(
          (prev) => (prev - 1 + filtered.length) % filtered.length,
        );
      }
    } else if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      if (filtered.length > 0) setActiveIndex(filtered.length - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (activeItem) execute(activeItem);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closePalette();
    }
  }

  return (
    <div
      className="cmd-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) closePalette();
      }}
    >
      <div
        className="cmd-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={copy.title}
      >
        <div className="cmd-search-bar">
          <input
            ref={inputRef}
            type="search"
            className="cmd-input"
            role="combobox"
            aria-label={copy.title}
            aria-expanded="true"
            aria-controls="nexus-cmd-list"
            aria-autocomplete="list"
            aria-activedescendant={
              activeItem ? `cmd-opt-${activeItem.id}` : undefined
            }
            placeholder={copy.placeholder}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={handleInputKeyDown}
          />
          <kbd className="cmd-esc">Esc</kbd>
        </div>

        {filtered.length === 0 ? (
          <p className="cmd-empty muted" role="status">
            {copy.empty}
          </p>
        ) : (
          <ul
            id="nexus-cmd-list"
            role="listbox"
            aria-label={copy.title}
            className="cmd-list"
          >
            {filtered.map((item, index) => {
              const showGroup =
                index === 0 || filtered[index - 1].group !== item.group;
              const selected = index === clampedIndex;
              return (
                <li
                  key={item.id}
                  id={`cmd-opt-${item.id}`}
                  role="option"
                  aria-selected={selected}
                  className={selected ? "cmd-option active" : "cmd-option"}
                  onPointerMove={(event) => {
                    if (event.movementX !== 0 || event.movementY !== 0) {
                      setActiveIndex(index);
                    }
                  }}
                  onMouseDown={(event) => {
                    event.preventDefault();
                    execute(item);
                  }}
                >
                  {showGroup && (
                    <span className="cmd-group-label" aria-hidden="true">
                      {copy.groups[item.group]}
                    </span>
                  )}
                  <div className="cmd-option-row">
                    <span className="cmd-option-title">{item.title}</span>
                    <span className="cmd-option-meta">
                      {item.subtitle && (
                        <span className="muted mono">{item.subtitle}</span>
                      )}
                      {item.badge && (
                        <span className="cmd-badge">{item.badge}</span>
                      )}
                    </span>
                  </div>
                </li>
              );
            })}
          </ul>
        )}

        <div className="cmd-footer muted">
          <span>
            <kbd>↑</kbd> <kbd>↓</kbd> {copy.hintMove}
          </span>
          <span>
            <kbd>↵</kbd> {copy.hintRun}
          </span>
          <span>
            <kbd>Esc</kbd> {copy.hintClose}
          </span>
        </div>
      </div>
    </div>
  );
}
