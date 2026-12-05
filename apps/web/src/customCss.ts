export const MAX_CUSTOM_CSS_BYTES = 65536;
const LINK_ID = "nexus-custom-css";
const TOKEN_START = "/* nexus-tokens:start */";
const TOKEN_END = "/* nexus-tokens:end */";

let previewSheet: CSSStyleSheet | null = null;
let previewAttached = false;

export function isSafeCssMode(): boolean {
  try {
    return new URLSearchParams(window.location.search).get("safe-css") === "1";
  } catch {
    return false;
  }
}

function getSavedLink(): HTMLLinkElement | null {
  const element = document.getElementById(LINK_ID);
  return element instanceof HTMLLinkElement ? element : null;
}

export function mountSavedCustomCss(etag?: string): void {
  const existing = getSavedLink();
  if (isSafeCssMode()) {
    existing?.remove();
    return;
  }
  const href = etag
    ? "/api/v1/appearance/custom.css?v=" + encodeURIComponent(etag)
    : "/api/v1/appearance/custom.css";
  if (existing) {
    if (existing.getAttribute("href") !== href) {
      existing.setAttribute("href", href);
    }
    if (existing !== document.head.lastElementChild) {
      document.head.appendChild(existing);
    }
    return;
  }
  const link = document.createElement("link");
  link.id = LINK_ID;
  link.rel = "stylesheet";
  link.href = href;
  document.head.appendChild(link);
}

export function setLivePreviewCss(css: string | null): boolean {
  const savedLink = getSavedLink();
  if (css === null || isSafeCssMode()) {
    if (previewAttached && previewSheet && "adoptedStyleSheets" in document) {
      document.adoptedStyleSheets = document.adoptedStyleSheets.filter(
        (sheet) => sheet !== previewSheet,
      );
      previewAttached = false;
    }
    if (savedLink) savedLink.disabled = false;
    return true;
  }
  if (
    typeof CSSStyleSheet === "undefined" ||
    !("adoptedStyleSheets" in document)
  ) {
    return false;
  }
  try {
    if (!previewSheet) previewSheet = new CSSStyleSheet();
    previewSheet.replaceSync(css);
    if (!previewAttached) {
      document.adoptedStyleSheets = [
        ...document.adoptedStyleSheets.filter((s) => s !== previewSheet),
        previewSheet,
      ];
      previewAttached = true;
    }
    if (savedLink) savedLink.disabled = true;
    return true;
  } catch {
    return false;
  }
}

export type CssDiagnosticKind =
  | "sizeLimit"
  | "unbalancedBraces"
  | "forbiddenImport"
  | "forbiddenUrl"
  | "forbiddenLegacy"
  | "forbiddenTag";

export interface CssInspection {
  bytes: number;
  warnings: CssDiagnosticKind[];
  errors: CssDiagnosticKind[];
}

function stripCommentsForInspect(css: string): string {
  let out = "";
  let i = 0;
  let quote: string | null = null;
  while (i < css.length) {
    const ch = css[i];
    if (quote !== null) {
      if (ch === "\\" && i + 1 < css.length) {
        out += ch + css[i + 1];
        i += 2;
        continue;
      }
      if (ch === quote) quote = null;
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "/" && css[i + 1] === "*") {
      const end = css.indexOf("*/", i + 2);
      if (end === -1) break;
      out += " ";
      i = end + 2;
      continue;
    }
    if (ch === '"' || ch === "'") quote = ch;
    out += ch;
    i += 1;
  }
  return out;
}

export function inspectCustomCss(
  css: string,
  maxBytes = MAX_CUSTOM_CSS_BYTES,
): CssInspection {
  const bytes = new TextEncoder().encode(css).length;
  const errors: CssDiagnosticKind[] = [];
  const warnings: CssDiagnosticKind[] = [];

  if (bytes > maxBytes) errors.push("sizeLimit");
  if (/<\/style/i.test(css)) errors.push("forbiddenTag");

  const stripped = stripCommentsForInspect(css);
  if (/@import(?![a-z0-9_-])/i.test(stripped)) {
    errors.push("forbiddenImport");
  }
  if (
    /(?<![a-z0-9_-])(?:expression\s*\(|(?:-moz-binding|behavior)\s*:)|(?:javascript|vbscript)\s*:/i.test(
      stripped,
    )
  ) {
    errors.push("forbiddenLegacy");
  }

  const urlRegex = /(?<![a-z0-9_-])url\(\s*([^)]*)\)/gi;
  let match: RegExpExecArray | null;
  while ((match = urlRegex.exec(stripped)) !== null) {
    let target = (match[1] ?? "").trim();
    if (
      target.length >= 2 &&
      ((target.startsWith('"') && target.endsWith('"')) ||
        (target.startsWith("'") && target.endsWith("'")))
    ) {
      target = target.slice(1, -1).trim();
    }
    const safe =
      target === "" ||
      target.startsWith("#") ||
      (target.startsWith("/") && !target.startsWith("//")) ||
      /^data:image\/(?:png|jpeg|jpg|webp|gif|avif);base64,[a-z0-9+/=\s]+$/i.test(
        target,
      );
    if (!safe) {
      errors.push("forbiddenUrl");
      break;
    }
  }

  let depth = 0;
  let quote: string | null = null;
  let unbalanced = false;
  for (let i = 0; i < stripped.length; i += 1) {
    const ch = stripped[i];
    if (quote !== null) {
      if (ch === "\\") {
        i += 1;
        continue;
      }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === "{") {
      depth += 1;
    } else if (ch === "}") {
      depth -= 1;
      if (depth < 0) {
        unbalanced = true;
        break;
      }
    }
  }
  if (unbalanced || depth !== 0) warnings.push("unbalancedBraces");

  return { bytes, warnings, errors };
}

export interface CssPreset {
  id: string;
  labelEn: string;
  labelZh: string;
  descriptionEn: string;
  descriptionZh: string;
  css: string;
}

export const CSS_PRESETS: CssPreset[] = [
  {
    id: "default",
    labelEn: "Nexus Emerald",
    labelZh: "默认翡翠绿",
    descriptionEn: "Built-in Nexus console theme without custom overrides.",
    descriptionZh: "恢复 Nexus 原生主题，不附加任何自定义覆盖。",
    css: "",
  },
  {
    id: "ocean",
    labelEn: "Ocean Cobalt",
    labelZh: "深海钴蓝",
    descriptionEn: "Crisp slate surfaces paired with cobalt blue accents.",
    descriptionZh: "清爽蓝灰面板搭配深海钴蓝强调色，适配浅色与深色模式。",
    css: `/* Ocean Cobalt Theme */
:root {
  --canvas: #f1f5f9;
  --surface: #ffffff;
  --rail: #e7eff8;
  --line: #cbd5e1;
  --text: #0f172a;
  --muted: #475569;
  --accent: #1d4ed8;
  --accent-fill: #2563eb;
  --on-accent: #ffffff;
  --selected: #dbeafe;
}

@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --canvas: #0b1220;
    --surface: #111c30;
    --rail: #0e1729;
    --line: #24344f;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #60a5fa;
    --accent-fill: #3b82f6;
    --on-accent: #081225;
    --selected: #1b2d4d;
  }
}

:root[data-theme="dark"] {
  --canvas: #0b1220;
  --surface: #111c30;
  --rail: #0e1729;
  --line: #24344f;
  --text: #e2e8f0;
  --muted: #94a3b8;
  --accent: #60a5fa;
  --accent-fill: #3b82f6;
  --on-accent: #081225;
  --selected: #1b2d4d;
}

.panel,
.resource-card {
  border-radius: 0.85rem;
}
`,
  },
  {
    id: "amber",
    labelEn: "Amber Terminal",
    labelZh: "琥珀终端",
    descriptionEn: "Warm charcoal & amber accents with monospace headings.",
    descriptionZh: "暖炭黑与琥珀金配色，搭配等宽标题，适合工程控制台。",
    css: `/* Amber Terminal Theme */
:root {
  --canvas: #f7f4ee;
  --surface: #fffdf9;
  --rail: #efe9dc;
  --line: #d8cebc;
  --text: #221d15;
  --muted: #6b5f4b;
  --accent: #b45309;
  --accent-fill: #c25e0b;
  --on-accent: #ffffff;
  --selected: #f6e4c6;
}

@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --canvas: #141210;
    --surface: #1d1a16;
    --rail: #181512;
    --line: #3a332a;
    --text: #f3ede2;
    --muted: #b5a892;
    --accent: #fbbf24;
    --accent-fill: #f59e0b;
    --on-accent: #1c1406;
    --selected: #342917;
  }
}

:root[data-theme="dark"] {
  --canvas: #141210;
  --surface: #1d1a16;
  --rail: #181512;
  --line: #3a332a;
  --text: #f3ede2;
  --muted: #b5a892;
  --accent: #fbbf24;
  --accent-fill: #f59e0b;
  --on-accent: #1c1406;
  --selected: #342917;
}

h1,
h2,
.brand {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.panel,
.resource-card,
.button,
.small-button {
  border-radius: 0.3rem;
}
`,
  },
  {
    id: "nordic",
    labelEn: "Nordic Slate",
    labelZh: "北欧极简",
    descriptionEn: "Cool indigo-tinted surfaces with softer rounded cards.",
    descriptionZh: "冷冽靛蓝灰调与柔和圆角卡片，视觉舒展通透。",
    css: `/* Nordic Slate Theme */
:root {
  --canvas: #f4f4f8;
  --surface: #ffffff;
  --rail: #ececf4;
  --line: #d7d7e6;
  --text: #1c1d2b;
  --muted: #5c5e75;
  --accent: #4338ca;
  --accent-fill: #4f46e5;
  --on-accent: #ffffff;
  --selected: #e3e5fb;
}

@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --canvas: #12131c;
    --surface: #1a1c28;
    --rail: #161722;
    --line: #31344a;
    --text: #eceef8;
    --muted: #a1a6c2;
    --accent: #a5b4fc;
    --accent-fill: #818cf8;
    --on-accent: #131526;
    --selected: #282b45;
  }
}

:root[data-theme="dark"] {
  --canvas: #12131c;
  --surface: #1a1c28;
  --rail: #161722;
  --line: #31344a;
  --text: #eceef8;
  --muted: #a1a6c2;
  --accent: #a5b4fc;
  --accent-fill: #818cf8;
  --on-accent: #131526;
  --selected: #282b45;
}

.panel,
.resource-card,
.login-card {
  border-radius: 1rem;
}

.button,
.small-button {
  border-radius: 0.65rem;
}
`,
  },
  {
    id: "compact",
    labelEn: "Compact Ops",
    labelZh: "紧凑运维",
    descriptionEn: "Higher information density for wide monitoring screens.",
    descriptionZh: "收窄侧栏与表格行距，提升大屏监控信息密度。",
    css: `/* Compact Operations Layout */
.console {
  grid-template-columns: 12.25rem minmax(0, 1fr);
}

.sidebar {
  gap: 1rem;
  padding: 0.9rem 0.75rem;
}

.sidebar nav button {
  padding: 0.48rem 0.6rem;
  font-size: 0.82rem;
}

.workspace {
  gap: 0.95rem;
  padding: clamp(0.85rem, 2.2vw, 1.75rem);
}

th,
td {
  padding: 0.45rem 0.65rem;
}

.resource-card {
  padding: 0.7rem;
}
`,
  },
];

export interface VisualTokens {
  targetTheme: "all" | "light" | "dark";
  accent: string;
  useCustomBackgrounds: boolean;
  canvas: string;
  surface: string;
  rail: string;
  radius: "default" | "sharp" | "rounded";
  sidebarWidth: "default" | "compact" | "wide";
  font: "default" | "sans" | "mono" | "serif";
}

function readableOnColor(hex: string): string {
  const clean = hex.replace("#", "");
  if (!/^[0-9a-f]{6}$/i.test(clean)) return "#ffffff";
  const r = parseInt(clean.slice(0, 2), 16) / 255;
  const g = parseInt(clean.slice(2, 4), 16) / 255;
  const b = parseInt(clean.slice(4, 6), 16) / 255;
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.56 ? "#111827" : "#ffffff";
}

export function buildTokenCssBlock(tokens: VisualTokens): string {
  const varLines: string[] = [
    `  --accent: ${tokens.accent};`,
    `  --accent-fill: ${tokens.accent};`,
    `  --on-accent: ${readableOnColor(tokens.accent)};`,
    `  --selected: color-mix(in srgb, ${tokens.accent} 16%, var(--surface));`,
  ];
  if (tokens.useCustomBackgrounds) {
    varLines.push(`  --canvas: ${tokens.canvas};`);
    varLines.push(`  --surface: ${tokens.surface};`);
    varLines.push(`  --rail: ${tokens.rail};`);
  }
  const fontMap: Record<VisualTokens["font"], string | null> = {
    default: null,
    sans: '"Inter", "Segoe UI", system-ui, -apple-system, sans-serif',
    mono: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
    serif: 'Georgia, "Noto Serif SC", Cambria, serif',
  };
  const chosenFont = fontMap[tokens.font];
  if (chosenFont) {
    varLines.push(`  font-family: ${chosenFont};`);
  }

  const blocks: string[] = [];
  if (tokens.targetTheme === "light") {
    blocks.push(`:root[data-theme="light"] {\n${varLines.join("\n")}\n}`);
    blocks.push(
      `@media (prefers-color-scheme: light) {\n  :root:not([data-theme="dark"]) {\n${varLines.map((l) => "  " + l).join("\n")}\n  }\n}`,
    );
  } else if (tokens.targetTheme === "dark") {
    blocks.push(`:root[data-theme="dark"] {\n${varLines.join("\n")}\n}`);
    blocks.push(
      `@media (prefers-color-scheme: dark) {\n  :root:not([data-theme="light"]) {\n${varLines.map((l) => "  " + l).join("\n")}\n  }\n}`,
    );
  } else {
    blocks.push(
      `:root,\n:root[data-theme="light"],\n:root[data-theme="dark"] {\n${varLines.join("\n")}\n}`,
    );
  }

  if (tokens.radius === "sharp") {
    blocks.push(
      `.panel, .resource-card, .login-card {\n  border-radius: 0.25rem;\n}\n.button, .small-button, input, select {\n  border-radius: 0.2rem;\n}`,
    );
  } else if (tokens.radius === "rounded") {
    blocks.push(
      `.panel, .resource-card, .login-card {\n  border-radius: 1.05rem;\n}\n.button, .small-button, input, select {\n  border-radius: 0.7rem;\n}`,
    );
  }

  if (tokens.sidebarWidth === "compact") {
    blocks.push(
      `@media (min-width: 681px) {\n  .console {\n    grid-template-columns: 12rem minmax(0, 1fr);\n  }\n}`,
    );
  } else if (tokens.sidebarWidth === "wide") {
    blocks.push(
      `@media (min-width: 681px) {\n  .console {\n    grid-template-columns: 16.5rem minmax(0, 1fr);\n  }\n}`,
    );
  }

  return `${TOKEN_START}\n${blocks.join("\n\n")}\n${TOKEN_END}`;
}

export function applyVisualTokensToCss(
  existingCss: string,
  tokens: VisualTokens,
): string {
  const block = buildTokenCssBlock(tokens);
  const startIdx = existingCss.indexOf(TOKEN_START);
  const endIdx = existingCss.indexOf(TOKEN_END);
  if (startIdx !== -1 && endIdx !== -1 && endIdx > startIdx) {
    const before = existingCss.slice(0, startIdx).trimEnd();
    const after = existingCss.slice(endIdx + TOKEN_END.length).trimStart();
    return [before, block, after].filter(Boolean).join("\n\n") + "\n";
  }
  const rest = existingCss.trim();
  return rest ? `${block}\n\n${rest}\n` : `${block}\n`;
}

export function removeVisualTokensFromCss(existingCss: string): string {
  const startIdx = existingCss.indexOf(TOKEN_START);
  const endIdx = existingCss.indexOf(TOKEN_END);
  if (startIdx === -1 || endIdx === -1 || endIdx <= startIdx) {
    return existingCss;
  }
  const before = existingCss.slice(0, startIdx).trimEnd();
  const after = existingCss.slice(endIdx + TOKEN_END.length).trimStart();
  const merged = [before, after].filter(Boolean).join("\n\n");
  return merged ? merged + "\n" : "";
}

export const CSS_REFERENCE_VARS: ReadonlyArray<{
  name: string;
  descEn: string;
  descZh: string;
}> = [
  { name: "--canvas", descEn: "Page background", descZh: "页面画布背景" },
  {
    name: "--surface",
    descEn: "Card & panel background",
    descZh: "卡片与面板背景",
  },
  { name: "--rail", descEn: "Sidebar background", descZh: "侧边栏背景" },
  {
    name: "--line",
    descEn: "Border & divider color",
    descZh: "边框与分割线颜色",
  },
  { name: "--text", descEn: "Primary text color", descZh: "主文字颜色" },
  {
    name: "--muted",
    descEn: "Secondary text color",
    descZh: "次要说明文字颜色",
  },
  {
    name: "--accent",
    descEn: "Highlight & active link",
    descZh: "强调色与激活项",
  },
  {
    name: "--accent-fill",
    descEn: "Primary button fill",
    descZh: "主按钮填充色",
  },
  {
    name: "--on-accent",
    descEn: "Text on primary button",
    descZh: "主按钮文字色",
  },
  {
    name: "--selected",
    descEn: "Hover & selected fill",
    descZh: "悬停与选中背景",
  },
  { name: "--good", descEn: "Healthy status color", descZh: "正常状态色" },
  { name: "--warn", descEn: "Warning status color", descZh: "警告状态色" },
  { name: "--bad", descEn: "Error status color", descZh: "异常状态色" },
];

export const CSS_SNIPPETS: ReadonlyArray<{
  labelEn: string;
  labelZh: string;
  code: string;
}> = [
  {
    labelEn: "Accent color",
    labelZh: "强调色变量",
    code: `:root {\n  --accent: #2563eb;\n  --accent-fill: #2563eb;\n}\n`,
  },
  {
    labelEn: "Soft card shadow",
    labelZh: "卡片柔和阴影",
    code: `.panel,\n.resource-card {\n  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.06);\n}\n`,
  },
  {
    labelEn: "Sidebar width",
    labelZh: "调整侧栏宽度",
    code: `@media (min-width: 681px) {\n  .console {\n    grid-template-columns: 16rem minmax(0, 1fr);\n  }\n}\n`,
  },
  {
    labelEn: "Rounded buttons",
    labelZh: "胶囊圆角按钮",
    code: `.button,\n.small-button {\n  border-radius: 999px;\n}\n`,
  },
  {
    labelEn: "Login card backdrop",
    labelZh: "登录卡片样式",
    code: `.login-card {\n  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.12);\n}\n`,
  },
];
