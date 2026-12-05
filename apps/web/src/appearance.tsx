import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { api } from "./api";
import type { AppearanceConfig, AppearanceInput } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";
import {
  applyVisualTokensToCss,
  CSS_PRESETS,
  CSS_REFERENCE_VARS,
  CSS_SNIPPETS,
  inspectCustomCss,
  isSafeCssMode,
  MAX_CUSTOM_CSS_BYTES,
  mountSavedCustomCss,
  removeVisualTokensFromCss,
  setLivePreviewCss,
} from "./customCss";
import type { CssDiagnosticKind, VisualTokens } from "./customCss";

const appearanceKey = ["appearance"];

const defaultTokens: VisualTokens = {
  targetTheme: "all",
  accent: "#2563eb",
  useCustomBackgrounds: false,
  canvas: "#f1f5f9",
  surface: "#ffffff",
  rail: "#e7eff8",
  radius: "default",
  sidebarWidth: "default",
  font: "default",
};

function diagnosticText(kind: CssDiagnosticKind): string {
  switch (kind) {
    case "sizeLimit":
      return t("appearanceDiagSizeLimit");
    case "unbalancedBraces":
      return t("appearanceDiagUnbalancedBraces");
    case "forbiddenImport":
      return t("appearanceDiagForbiddenImport");
    case "forbiddenUrl":
      return t("appearanceDiagForbiddenUrl");
    case "forbiddenLegacy":
      return t("appearanceDiagForbiddenLegacy");
    case "forbiddenTag":
      return t("appearanceDiagForbiddenTag");
  }
}

export function Appearance() {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [safeMode, setSafeMode] = useState<boolean>(() => isSafeCssMode());
  const [draft, setDraft] = useState<{
    enabled: boolean;
    custom_css: string;
  } | null>(null);
  const [livePreview, setLivePreview] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [tokens, setTokens] = useState<VisualTokens>(defaultTokens);

  const previewSupported =
    typeof CSSStyleSheet !== "undefined" && "adoptedStyleSheets" in document;

  const query = useQuery({
    queryKey: appearanceKey,
    queryFn: ({ signal }) => api<AppearanceConfig>("/appearance", { signal }),
  });

  const saved = query.data;
  const maxBytes = saved?.max_bytes ?? MAX_CUSTOM_CSS_BYTES;
  const enabled = draft ? draft.enabled : (saved?.enabled ?? false);
  const customCss = draft ? draft.custom_css : (saved?.custom_css ?? "");
  const dirty =
    saved !== undefined &&
    draft !== null &&
    (draft.enabled !== saved.enabled || draft.custom_css !== saved.custom_css);

  const inspection = inspectCustomCss(customCss, maxBytes);
  const hasBlockingErrors = inspection.errors.length > 0;

  useEffect(() => {
    if (safeMode || !livePreview || !saved) {
      setLivePreviewCss(null);
      return;
    }
    setLivePreviewCss(enabled ? customCss : "");
    return () => {
      setLivePreviewCss(null);
    };
  }, [customCss, enabled, livePreview, safeMode, saved]);

  const saveMutation = useMutation({
    mutationFn: (payload: AppearanceInput) =>
      api<AppearanceConfig>("/appearance", { method: "PUT", body: payload }),
    onSuccess: (updated) => {
      queryClient.setQueryData(appearanceKey, updated);
      setDraft(null);
      setImportError(null);
      setNotice(t("appearanceSaved"));
      if (!safeMode) {
        mountSavedCustomCss(updated.etag);
      }
    },
  });

  const resetMutation = useMutation({
    mutationFn: () =>
      api<AppearanceConfig>("/appearance", { method: "DELETE" }),
    onSuccess: (updated) => {
      queryClient.setQueryData(appearanceKey, updated);
      setDraft(null);
      setImportError(null);
      setNotice(t("appearanceResetDone"));
      if (!safeMode) {
        mountSavedCustomCss(updated.etag);
      }
    },
  });

  function updateDraft(next: { enabled: boolean; custom_css: string }) {
    setNotice(null);
    setImportError(null);
    saveMutation.reset();
    resetMutation.reset();
    setDraft(next);
  }

  function applyPreset(presetCss: string) {
    updateDraft({
      enabled: presetCss.trim().length > 0,
      custom_css: presetCss,
    });
  }

  function applyTokens() {
    const nextCss = applyVisualTokensToCss(customCss, tokens);
    updateDraft({ enabled: true, custom_css: nextCss });
  }

  function clearTokensBlock() {
    const nextCss = removeVisualTokensFromCss(customCss);
    updateDraft({ enabled, custom_css: nextCss });
  }

  function insertSnippet(code: string) {
    const trimmed = customCss.trimEnd();
    const nextCss = trimmed ? `${trimmed}\n\n${code}` : code;
    updateDraft({ enabled: true, custom_css: nextCss });
  }

  function exitSafeMode() {
    const url = new URL(window.location.href);
    url.searchParams.delete("safe-css");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    setSafeMode(false);
    mountSavedCustomCss(saved?.etag);
  }

  function handleSave() {
    saveMutation.mutate({ enabled, custom_css: customCss });
  }

  function handleReset() {
    if (!window.confirm(t("appearanceConfirmReset"))) return;
    resetMutation.mutate();
  }

  function handleExport() {
    const blob = new Blob([customCss], { type: "text/css;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "nexus-custom.css";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  }

  async function handleImport(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > maxBytes) {
      setImportError(t("appearanceImportTooLarge"));
      return;
    }
    const text = await file.text();
    if (new TextEncoder().encode(text).length > maxBytes) {
      setImportError(t("appearanceImportTooLarge"));
      return;
    }
    updateDraft({ enabled: true, custom_css: text });
  }

  if (query.isPending) {
    return (
      <p role="status" className="muted">
        {t("loading")}
      </p>
    );
  }

  if (query.isError) {
    return <ErrorBanner error={query.error} />;
  }

  const busy = saveMutation.isPending || resetMutation.isPending;
  const activePresetId =
    CSS_PRESETS.find((preset) => preset.css.trim() === customCss.trim())?.id ??
    null;

  return (
    <div className="appearance-stack">
      <p className="muted">{t("appearanceSubtitle")}</p>

      {safeMode && (
        <div className="appearance-warn-banner" role="status">
          <span>{t("appearanceSafeModeBanner")}</span>
          <button type="button" className="small-button" onClick={exitSafeMode}>
            {t("appearanceExitSafeMode")}
          </button>
        </div>
      )}

      <section className="panel editor" aria-label={t("appearance")}>
        <div className="appearance-toolbar">
          <div className="appearance-status-group">
            <Badge tone={enabled ? "good" : "muted"}>
              {t(enabled ? "appearanceActive" : "appearanceDisabled")}
            </Badge>
            {dirty && <Badge tone="warn">{t("appearanceUnsaved")}</Badge>}
            {saved?.updated_at && (
              <span className="muted appearance-meta">
                {t("appearanceLastUpdated")}{" "}
                <Timestamp value={saved.updated_at} />
                {saved.updated_by
                  ? ` · ${t("appearanceUpdatedBy")} ${saved.updated_by}`
                  : ""}
              </span>
            )}
          </div>
          <div className="row-actions">
            <label className="network-checkbox">
              <input
                type="checkbox"
                checked={enabled}
                disabled={busy}
                onChange={(event) =>
                  updateDraft({
                    enabled: event.target.checked,
                    custom_css: customCss,
                  })
                }
              />
              {t("appearanceEnabled")}
            </label>
            <label className="network-checkbox">
              <input
                type="checkbox"
                checked={livePreview}
                disabled={!previewSupported || safeMode}
                onChange={(event) => setLivePreview(event.target.checked)}
              />
              {t("appearanceLivePreview")}
            </label>
          </div>
        </div>

        {!previewSupported && (
          <p className="muted appearance-note">
            {t("appearancePreviewUnsupported")}
          </p>
        )}

        <div className="button-row">
          <button
            type="button"
            className="button primary"
            disabled={busy || hasBlockingErrors}
            onClick={handleSave}
          >
            {t(saveMutation.isPending ? "fetching" : "save")}
          </button>
          <button
            type="button"
            className="button"
            disabled={busy || !dirty}
            onClick={() => {
              setDraft(null);
              setNotice(null);
              setImportError(null);
            }}
          >
            {t("appearanceDiscard")}
          </button>
          <button
            type="button"
            className="button"
            disabled={
              busy ||
              (!enabled &&
                customCss.length === 0 &&
                !saved?.enabled &&
                (saved?.custom_css.length ?? 0) === 0)
            }
            onClick={handleReset}
          >
            {t("appearanceReset")}
          </button>
        </div>

        {notice && (
          <p className="appearance-notice" role="status">
            {notice}
          </p>
        )}
        {importError && (
          <p className="error-banner" role="alert">
            {importError}
          </p>
        )}
        {saveMutation.isError && <ErrorBanner error={saveMutation.error} />}
        {resetMutation.isError && <ErrorBanner error={resetMutation.error} />}
      </section>

      <section className="panel editor" aria-labelledby="presets-heading">
        <h2 id="presets-heading">{t("appearancePresets")}</h2>
        <div className="appearance-presets">
          {CSS_PRESETS.map((preset) => {
            const isSelected = activePresetId === preset.id;
            const label =
              language === "zh-CN" ? preset.labelZh : preset.labelEn;
            const desc =
              language === "zh-CN"
                ? preset.descriptionZh
                : preset.descriptionEn;
            return (
              <button
                key={preset.id}
                type="button"
                className={
                  isSelected
                    ? "appearance-preset-card active"
                    : "appearance-preset-card"
                }
                aria-pressed={isSelected}
                onClick={() => applyPreset(preset.css)}
              >
                <strong>{label}</strong>
                <span className="muted">{desc}</span>
              </button>
            );
          })}
        </div>
      </section>

      <details className="panel editor appearance-details">
        <summary>{t("appearanceTokensTitle")}</summary>
        <div className="fields appearance-tokens-grid">
          <label>
            {t("appearanceTokensTarget")}
            <select
              value={tokens.targetTheme}
              onChange={(event) =>
                setTokens({
                  ...tokens,
                  targetTheme: event.target
                    .value as VisualTokens["targetTheme"],
                })
              }
            >
              <option value="all">{t("appearanceTokensTargetAll")}</option>
              <option value="light">{t("appearanceTokensTargetLight")}</option>
              <option value="dark">{t("appearanceTokensTargetDark")}</option>
            </select>
          </label>

          <label>
            {t("appearanceTokensAccent")}
            <div className="appearance-color-row">
              <input
                type="color"
                aria-label={t("appearanceTokensAccent")}
                value={tokens.accent}
                onChange={(event) =>
                  setTokens({ ...tokens, accent: event.target.value })
                }
              />
              <span className="mono muted">{tokens.accent}</span>
            </div>
          </label>

          <label>
            {t("appearanceTokensRadius")}
            <select
              value={tokens.radius}
              onChange={(event) =>
                setTokens({
                  ...tokens,
                  radius: event.target.value as VisualTokens["radius"],
                })
              }
            >
              <option value="default">
                {t("appearanceTokensRadiusDefault")}
              </option>
              <option value="sharp">{t("appearanceTokensRadiusSharp")}</option>
              <option value="rounded">
                {t("appearanceTokensRadiusRounded")}
              </option>
            </select>
          </label>

          <label>
            {t("appearanceTokensSidebar")}
            <select
              value={tokens.sidebarWidth}
              onChange={(event) =>
                setTokens({
                  ...tokens,
                  sidebarWidth: event.target
                    .value as VisualTokens["sidebarWidth"],
                })
              }
            >
              <option value="default">
                {t("appearanceTokensSidebarDefault")}
              </option>
              <option value="compact">
                {t("appearanceTokensSidebarCompact")}
              </option>
              <option value="wide">{t("appearanceTokensSidebarWide")}</option>
            </select>
          </label>

          <label>
            {t("appearanceTokensFont")}
            <select
              value={tokens.font}
              onChange={(event) =>
                setTokens({
                  ...tokens,
                  font: event.target.value as VisualTokens["font"],
                })
              }
            >
              <option value="default">
                {t("appearanceTokensFontDefault")}
              </option>
              <option value="sans">{t("appearanceTokensFontSans")}</option>
              <option value="mono">{t("appearanceTokensFontMono")}</option>
              <option value="serif">{t("appearanceTokensFontSerif")}</option>
            </select>
          </label>

          <div className="appearance-bg-toggle">
            <label className="network-checkbox">
              <input
                type="checkbox"
                checked={tokens.useCustomBackgrounds}
                onChange={(event) =>
                  setTokens({
                    ...tokens,
                    useCustomBackgrounds: event.target.checked,
                  })
                }
              />
              {t("appearanceTokensBgToggle")}
            </label>
          </div>
        </div>

        {tokens.useCustomBackgrounds && (
          <div className="fields appearance-bg-colors">
            <label>
              {t("appearanceTokensCanvas")}
              <div className="appearance-color-row">
                <input
                  type="color"
                  aria-label={t("appearanceTokensCanvas")}
                  value={tokens.canvas}
                  onChange={(event) =>
                    setTokens({ ...tokens, canvas: event.target.value })
                  }
                />
                <span className="mono muted">{tokens.canvas}</span>
              </div>
            </label>
            <label>
              {t("appearanceTokensSurface")}
              <div className="appearance-color-row">
                <input
                  type="color"
                  aria-label={t("appearanceTokensSurface")}
                  value={tokens.surface}
                  onChange={(event) =>
                    setTokens({ ...tokens, surface: event.target.value })
                  }
                />
                <span className="mono muted">{tokens.surface}</span>
              </div>
            </label>
            <label>
              {t("appearanceTokensRail")}
              <div className="appearance-color-row">
                <input
                  type="color"
                  aria-label={t("appearanceTokensRail")}
                  value={tokens.rail}
                  onChange={(event) =>
                    setTokens({ ...tokens, rail: event.target.value })
                  }
                />
                <span className="mono muted">{tokens.rail}</span>
              </div>
            </label>
          </div>
        )}

        <div className="button-row">
          <button
            type="button"
            className="button primary"
            onClick={applyTokens}
          >
            {t("appearanceTokensApply")}
          </button>
          <button type="button" className="button" onClick={clearTokensBlock}>
            {t("appearanceTokensClear")}
          </button>
        </div>
      </details>

      <div className="appearance-workbench">
        <section className="panel editor" aria-labelledby="css-editor-heading">
          <div className="appearance-editor-head">
            <h2 id="css-editor-heading">{t("appearanceEditorTitle")}</h2>
            <div className="row-actions">
              <span className="muted mono appearance-counter">
                {inspection.bytes.toLocaleString()} /{" "}
                {maxBytes.toLocaleString()} {t("appearanceBytes")}
              </span>
              <input
                ref={fileInputRef}
                type="file"
                accept=".css,text/css"
                className="appearance-file-input"
                onChange={(event) => void handleImport(event)}
              />
              <button
                type="button"
                className="small-button"
                onClick={() => fileInputRef.current?.click()}
              >
                {t("appearanceImport")}
              </button>
              <button
                type="button"
                className="small-button"
                disabled={customCss.length === 0}
                onClick={handleExport}
              >
                {t("appearanceExport")}
              </button>
            </div>
          </div>

          <label className="appearance-textarea-label">
            <span className="sr-only">{t("appearanceEditorTitle")}</span>
            <textarea
              className="appearance-textarea mono"
              rows={16}
              spellCheck={false}
              placeholder={t("appearanceEditorPlaceholder")}
              value={customCss}
              onChange={(event) =>
                updateDraft({
                  enabled,
                  custom_css: event.target.value,
                })
              }
            />
          </label>

          {inspection.errors.map((kind) => (
            <p key={kind} className="error-banner" role="alert">
              {diagnosticText(kind)}
            </p>
          ))}
          {inspection.warnings.map((kind) => (
            <p key={kind} className="appearance-warn-banner" role="status">
              {diagnosticText(kind)}
            </p>
          ))}
        </section>

        <section
          className="panel editor appearance-preview-panel"
          aria-labelledby="css-preview-heading"
        >
          <h2 id="css-preview-heading">{t("appearancePreviewTitle")}</h2>
          <article className="resource-card appearance-sample-card">
            <h3>{t("appearancePreviewCardTitle")}</h3>
            <p className="muted appearance-sample-body">
              {t("appearancePreviewCardBody")}
            </p>
            <div className="row-actions">
              <Badge tone="good">{t("healthy")}</Badge>
              <Badge tone="warn">{t("pending")}</Badge>
              <Badge tone="bad">{t("unhealthy")}</Badge>
              <Badge tone="muted">{t("unknown")}</Badge>
            </div>
            <div className="appearance-sample-metric">
              <div className="appearance-sample-metric-head">
                <span className="muted">{t("cpu")}</span>
                <strong className="mono">42.5%</strong>
              </div>
              <meter value={42.5} max={100} aria-label={t("cpu")} />
            </div>
            <label>
              {t("appearancePreviewInputLabel")}
              <input
                type="text"
                readOnly
                value=""
                placeholder={t("appearancePreviewInputPlaceholder")}
              />
            </label>
            <div className="row-actions">
              <button type="button" className="button primary">
                {t("appearancePreviewPrimaryBtn")}
              </button>
              <button type="button" className="button">
                {t("appearancePreviewSecondaryBtn")}
              </button>
            </div>
          </article>
        </section>
      </div>

      <details className="panel editor appearance-details">
        <summary>{t("appearanceReferenceTitle")}</summary>
        <div className="appearance-reference-grid">
          <div>
            <h3>{t("appearanceVariablesHeading")}</h3>
            <ul className="appearance-var-list">
              {CSS_REFERENCE_VARS.map((item) => (
                <li key={item.name}>
                  <code className="mono">{item.name}</code>
                  <span className="muted">
                    {language === "zh-CN" ? item.descZh : item.descEn}
                  </span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>{t("appearanceSnippetsHeading")}</h3>
            <div className="appearance-snippet-list">
              {CSS_SNIPPETS.map((snippet) => (
                <button
                  key={snippet.labelEn}
                  type="button"
                  className="small-button"
                  onClick={() => insertSnippet(snippet.code)}
                >
                  + {language === "zh-CN" ? snippet.labelZh : snippet.labelEn}
                </button>
              ))}
            </div>
          </div>
        </div>
      </details>

      <p className="muted appearance-safe-hint">
        {t("appearanceSafeModeHint")}
      </p>
    </div>
  );
}
