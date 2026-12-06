import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import { api } from "./api";
import type {
  OllamaInspectView,
  OllamaInstanceInput,
  OllamaInstanceView,
  OllamaLoadResult,
  OllamaPullView,
  OllamaUnloadResult,
} from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { t } from "./copy";

function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined || value < 0) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let num = value;
  let idx = 0;
  while (num >= 1024 && idx < units.length - 1) {
    num /= 1024;
    idx += 1;
  }
  return `${num.toFixed(num >= 10 || idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function suggestAlias(modelName: string): string {
  return (
    modelName
      .replace(/[^A-Za-z0-9_.-]+/g, "-")
      .replace(/^[^A-Za-z0-9]+/, "")
      .slice(0, 99) || "ollama-model"
  );
}

export function OllamaConsole() {
  const queryClient = useQueryClient();
  const instances = useQuery({
    queryKey: ["ollama-instances"],
    queryFn: ({ signal }) =>
      api<OllamaInstanceView[]>("/ai/ollama/instances", { signal }),
  });

  const [selectedId, setSelectedId] = useState<string>("");
  const activeId =
    selectedId && instances.data?.some((item) => item.id === selectedId)
      ? selectedId
      : (instances.data?.[0]?.id ?? "");

  const inspect = useQuery({
    queryKey: ["ollama-inspect", activeId],
    queryFn: ({ signal }) =>
      api<OllamaInspectView>(`/ai/ollama/instances/${activeId}/inspect`, {
        signal,
      }),
    enabled: Boolean(activeId),
  });

  const pulls = useQuery({
    queryKey: ["ollama-pulls", activeId],
    queryFn: ({ signal }) =>
      api<OllamaPullView[]>(`/ai/ollama/instances/${activeId}/pulls`, {
        signal,
      }),
    enabled: Boolean(activeId),
  });

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<OllamaInstanceView | null>(null);
  const [instName, setInstName] = useState("");
  const [instUrl, setInstUrl] = useState("");
  const [instToken, setInstToken] = useState("");
  const [instKeepAlive, setInstKeepAlive] = useState("5m");

  const [pullName, setPullName] = useState("");
  const [syncTarget, setSyncTarget] = useState<string | null>(null);
  const [syncAlias, setSyncAlias] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const saveInstance = useMutation({
    mutationFn: (payload: { id?: string; body: OllamaInstanceInput }) =>
      payload.id
        ? api<OllamaInstanceView>(`/ai/ollama/instances/${payload.id}`, {
            method: "PUT",
            body: payload.body,
          })
        : api<OllamaInstanceView>("/ai/ollama/instances", {
            method: "POST",
            body: payload.body,
          }),
    onSuccess: (saved) => {
      setFormOpen(false);
      setEditing(null);
      setInstToken("");
      setSelectedId(saved.id);
      void queryClient.invalidateQueries({ queryKey: ["ollama-instances"] });
    },
  });

  const deleteInstance = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/ai/ollama/instances/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setSelectedId("");
      void queryClient.invalidateQueries({ queryKey: ["ollama-instances"] });
    },
  });

  const loadModel = useMutation({
    mutationFn: (model: string) =>
      api<OllamaLoadResult>(`/ai/ollama/instances/${activeId}/models/load`, {
        method: "POST",
        body: { model },
      }),
    onSuccess: () =>
      void queryClient.invalidateQueries({
        queryKey: ["ollama-inspect", activeId],
      }),
  });

  const unloadModel = useMutation({
    mutationFn: (model: string) =>
      api<OllamaUnloadResult>(
        `/ai/ollama/instances/${activeId}/models/unload`,
        {
          method: "POST",
          body: { model },
        },
      ),
    onSuccess: () =>
      void queryClient.invalidateQueries({
        queryKey: ["ollama-inspect", activeId],
      }),
  });

  const pullModel = useMutation({
    mutationFn: (model: string) =>
      api<OllamaPullView>(`/ai/ollama/instances/${activeId}/models/pull`, {
        method: "POST",
        body: { model },
        timeoutMs: 120000,
      }),
    onSuccess: () => {
      setPullName("");
      void queryClient.invalidateQueries({
        queryKey: ["ollama-inspect", activeId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["ollama-pulls", activeId],
      });
    },
  });

  const deleteModel = useMutation({
    mutationFn: (model: string) =>
      api<void>(`/ai/ollama/instances/${activeId}/models/delete`, {
        method: "POST",
        body: { model },
      }),
    onSuccess: () =>
      void queryClient.invalidateQueries({
        queryKey: ["ollama-inspect", activeId],
      }),
  });

  const syncGateway = useMutation({
    mutationFn: (payload: { model: string; alias: string }) =>
      api(`/ai/ollama/instances/${activeId}/sync-gateway`, {
        method: "POST",
        body: payload,
      }),
    onSuccess: () => {
      setSyncTarget(null);
      setNotice(t("ollamaSyncedBanner"));
      void queryClient.invalidateQueries({ queryKey: ["ai", "/models"] });
      void queryClient.invalidateQueries({ queryKey: ["ai", "/providers"] });
    },
  });

  function openCreate() {
    setEditing(null);
    setInstName("");
    setInstUrl("");
    setInstToken("");
    setInstKeepAlive("5m");
    setFormOpen(true);
  }

  function openEdit(item: OllamaInstanceView) {
    setEditing(item);
    setInstName(item.name);
    setInstUrl(item.base_url);
    setInstToken("");
    setInstKeepAlive(item.default_keep_alive);
    setFormOpen(true);
  }

  function submitInstance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    saveInstance.mutate({
      id: editing?.id,
      body: {
        name: instName.trim(),
        base_url: instUrl.trim(),
        api_token: instToken.trim() ? instToken.trim() : null,
        clear_token: false,
        default_keep_alive: instKeepAlive.trim() || "5m",
      },
    });
  }

  function submitPull(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!pullName.trim()) return;
    pullModel.mutate(pullName.trim());
  }

  function submitSync(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!syncTarget || !syncAlias.trim()) return;
    syncGateway.mutate({ model: syncTarget, alias: syncAlias.trim() });
  }

  if (instances.isPending) {
    return (
      <p role="status" className="muted">
        {t("loading")}
      </p>
    );
  }
  if (instances.isError) return <ErrorBanner error={instances.error} />;

  return (
    <div className="stack">
      <p className="muted">{t("ollamaHint")}</p>

      <div className="actions-row">
        <button type="button" className="button primary" onClick={openCreate}>
          {t("ollamaAddInstance")}
        </button>
        {activeId && (
          <button
            type="button"
            className="button"
            disabled={inspect.isFetching}
            onClick={() => void inspect.refetch()}
          >
            {t("ollamaInspect")}
          </button>
        )}
      </div>

      {notice && (
        <p role="status" className="muted">
          {notice}
        </p>
      )}

      {saveInstance.isError && <ErrorBanner error={saveInstance.error} />}
      {deleteInstance.isError && <ErrorBanner error={deleteInstance.error} />}
      {loadModel.isError && <ErrorBanner error={loadModel.error} />}
      {unloadModel.isError && <ErrorBanner error={unloadModel.error} />}
      {pullModel.isError && <ErrorBanner error={pullModel.error} />}
      {deleteModel.isError && <ErrorBanner error={deleteModel.error} />}
      {syncGateway.isError && <ErrorBanner error={syncGateway.error} />}

      {formOpen && (
        <form className="form-grid" onSubmit={submitInstance}>
          <h3>{editing ? t("ollamaEditInstance") : t("ollamaAddInstance")}</h3>
          <label>
            {t("ollamaInstanceName")}
            <input
              value={instName}
              onChange={(event) => setInstName(event.target.value)}
              maxLength={100}
              required
            />
          </label>
          <label>
            {t("ollamaBaseUrl")}
            <input
              value={instUrl}
              onChange={(event) => setInstUrl(event.target.value)}
              placeholder="http://127.0.0.1:11434"
              required
            />
          </label>
          <label>
            {t("ollamaKeepAlive")}
            <input
              value={instKeepAlive}
              onChange={(event) => setInstKeepAlive(event.target.value)}
              placeholder="5m"
              maxLength={32}
              required
            />
          </label>
          <label>
            {t("ollamaApiToken")}
            <input
              type="password"
              value={instToken}
              onChange={(event) => setInstToken(event.target.value)}
            />
          </label>
          <div className="actions-row">
            <button
              type="submit"
              className="button primary"
              disabled={saveInstance.isPending}
            >
              {t("save")}
            </button>
            <button
              type="button"
              className="button"
              onClick={() => setFormOpen(false)}
            >
              {t("cancel")}
            </button>
          </div>
        </form>
      )}

      <section className="panel editor">
        <div className="panel-head">
          <h2>{t("ollamaInstances")}</h2>
        </div>
        {instances.data.length === 0 ? (
          <p className="muted">{t("ollamaNoInstances")}</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("ollamaInstanceName")}</th>
                  <th>{t("ollamaBaseUrl")}</th>
                  <th>{t("ollamaKeepAlive")}</th>
                  <th>{t("actions")}</th>
                </tr>
              </thead>
              <tbody>
                {instances.data.map((inst) => (
                  <tr key={inst.id}>
                    <td>
                      <button
                        type="button"
                        className={
                          inst.id === activeId
                            ? "button compact primary"
                            : "button compact"
                        }
                        onClick={() => setSelectedId(inst.id)}
                      >
                        {inst.name}
                      </button>
                    </td>
                    <td>
                      <code>{inst.base_url}</code>
                    </td>
                    <td>{inst.default_keep_alive}</td>
                    <td className="actions-cell">
                      <button
                        type="button"
                        className="button compact"
                        onClick={() => openEdit(inst)}
                      >
                        {t("edit")}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        onClick={() => {
                          if (window.confirm(t("ollamaConfirmDeleteInstance")))
                            deleteInstance.mutate(inst.id);
                        }}
                      >
                        {t("alertsDelete")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {activeId && (
        <>
          {inspect.isError && <ErrorBanner error={inspect.error} />}
          {inspect.data && (
            <>
              <section className="summary-grid" aria-label={t("ollama")}>
                <article className="resource-card">
                  <h3>{t("ollamaVersion")}</h3>
                  <p className="resource-value">{inspect.data.version}</p>
                </article>
                <article className="resource-card">
                  <h3>{t("ollamaRunningCount")}</h3>
                  <p className="resource-value">{inspect.data.running_count}</p>
                </article>
                <article className="resource-card">
                  <h3>{t("ollamaLatency")}</h3>
                  <p className="resource-value">{inspect.data.latency_ms} ms</p>
                </article>
              </section>

              <section className="panel editor">
                <div className="panel-head">
                  <h2>{t("ollamaModels")}</h2>
                </div>
                <form className="inline-form-row" onSubmit={submitPull}>
                  <input
                    aria-label={t("ollamaPullModel")}
                    value={pullName}
                    onChange={(event) => setPullName(event.target.value)}
                    placeholder={t("ollamaPullPlaceholder")}
                  />
                  <button
                    type="submit"
                    className="button primary"
                    disabled={pullModel.isPending}
                  >
                    {t("ollamaPullModel")}
                  </button>
                </form>

                {syncTarget && (
                  <form className="form-grid" onSubmit={submitSync}>
                    <h3>
                      {t("ollamaSyncGateway")}: {syncTarget}
                    </h3>
                    <label>
                      {t("ollamaSyncAlias")}
                      <input
                        value={syncAlias}
                        onChange={(event) => setSyncAlias(event.target.value)}
                        required
                      />
                    </label>
                    <div className="actions-row">
                      <button
                        type="submit"
                        className="button primary"
                        disabled={syncGateway.isPending}
                      >
                        {t("save")}
                      </button>
                      <button
                        type="button"
                        className="button"
                        onClick={() => setSyncTarget(null)}
                      >
                        {t("cancel")}
                      </button>
                    </div>
                  </form>
                )}

                {inspect.data.models.length === 0 ? (
                  <p className="muted">{t("ollamaNoModels")}</p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>{t("ollamaModelName")}</th>
                          <th>{t("status")}</th>
                          <th>{t("ollamaDiskSize")}</th>
                          <th>{t("ollamaVram")}</th>
                          <th>{t("actions")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {inspect.data.models.map((model) => (
                          <tr key={model.name}>
                            <td>
                              <strong>{model.name}</strong>
                              <div className="muted">
                                {[
                                  model.family,
                                  model.parameter_size,
                                  model.quantization_level,
                                ]
                                  .filter(Boolean)
                                  .join(" · ")}
                              </div>
                            </td>
                            <td>
                              <Badge tone={model.running ? "good" : "muted"}>
                                {model.running
                                  ? t("ollamaRunning")
                                  : t("ollamaIdle")}
                              </Badge>
                            </td>
                            <td>{formatBytes(model.size_bytes)}</td>
                            <td>{formatBytes(model.size_vram_bytes)}</td>
                            <td className="actions-cell">
                              {model.running ? (
                                <button
                                  type="button"
                                  className="button compact"
                                  disabled={unloadModel.isPending}
                                  onClick={() => unloadModel.mutate(model.name)}
                                >
                                  {t("ollamaUnload")}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="button compact primary"
                                  disabled={loadModel.isPending}
                                  onClick={() => loadModel.mutate(model.name)}
                                >
                                  {t("ollamaLoad")}
                                </button>
                              )}
                              <button
                                type="button"
                                className="button compact"
                                onClick={() => {
                                  setSyncTarget(model.name);
                                  setSyncAlias(suggestAlias(model.name));
                                }}
                              >
                                {t("ollamaSyncGateway")}
                              </button>
                              <button
                                type="button"
                                className="button compact"
                                disabled={deleteModel.isPending}
                                onClick={() => {
                                  if (
                                    window.confirm(
                                      t("ollamaConfirmDeleteModel"),
                                    )
                                  )
                                    deleteModel.mutate(model.name);
                                }}
                              >
                                {t("ollamaDeleteModel")}
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}

          <section className="panel editor">
            <div className="panel-head">
              <h2>{t("ollamaPullHistory")}</h2>
            </div>
            {!pulls.data || pulls.data.length === 0 ? (
              <p className="muted">{t("ollamaNoPulls")}</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{t("time")}</th>
                      <th>{t("ollamaModelName")}</th>
                      <th>{t("status")}</th>
                      <th>{t("alertsDeliverySummary")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pulls.data.map((row) => (
                      <tr key={row.id}>
                        <td>
                          <Timestamp value={row.created_at} />
                        </td>
                        <td>
                          <code>{row.model}</code>
                        </td>
                        <td>
                          <Badge
                            tone={
                              row.status === "completed"
                                ? "good"
                                : row.status === "failed"
                                  ? "bad"
                                  : "warn"
                            }
                          >
                            {row.status}
                          </Badge>
                        </td>
                        <td>{row.detail ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
