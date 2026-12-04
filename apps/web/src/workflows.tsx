import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { useAi } from "./ai";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schema = components["schemas"];
type Run = Schema["RunView"];
type Instance = Schema["InstanceView"];
type Workflow = Schema["WorkflowView"];

const en = {
  instances: "ComfyUI instances",
  base: "ComfyUI base URL",
  register: "Register instance",
  import: "Import workflow",
  graph: "API-format workflow JSON",
  example: "Use sample graph",
  save: "Save workflow",
  invalid: "Use a ComfyUI API-format JSON graph under 1 MiB.",
  run: "Submit workflow",
  instance: "Instance",
  workflow: "Workflow",
  history: "Run history",
  noRuns: "No workflow runs yet.",
  result: "Generated images",
  progress: "Live progress",
  node: "Node",
  events: "Upstream events",
  cancel: "Cancel queued run",
  download: "Download",
  queued: "Queued",
  submitting: "Submitting",
  submitted: "Waiting on ComfyUI",
  running: "Running",
  succeeded: "Completed",
  failed: "Failed",
  canceled: "Canceled",
  models: "Installed models",
  folder: "Model directory",
  noModels: "No models in this directory.",
  noInstance:
    "Register an allowed ComfyUI address before submitting a workflow.",
  remove: "Remove",
  confirmRemove: "Remove this item from Nexus?",
  savedWorkflows: "Saved workflows",
};
const zh: Record<keyof typeof en, string> = {
  instances: "ComfyUI 实例",
  base: "ComfyUI 基础地址",
  register: "注册实例",
  import: "导入工作流",
  graph: "API 格式工作流 JSON",
  example: "使用示例工作流",
  save: "保存工作流",
  invalid: "请提供小于 1 MiB 的 ComfyUI API 格式 JSON 工作流。",
  run: "提交工作流",
  instance: "实例",
  workflow: "工作流",
  history: "运行历史",
  noRuns: "暂无工作流运行记录。",
  result: "生成的图像",
  progress: "实时进度",
  node: "节点",
  events: "上游事件",
  cancel: "取消排队",
  download: "下载",
  queued: "排队中",
  submitting: "正在提交",
  submitted: "等待 ComfyUI",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  canceled: "已取消",
  models: "已安装模型",
  folder: "模型目录",
  noModels: "此目录暂无模型。",
  noInstance: "提交工作流前，请先注册允许列表中的 ComfyUI 地址。",
  remove: "移除",
  confirmRemove: "从 Nexus 中移除该项？",
  savedWorkflows: "已保存工作流",
};
const w = (key: keyof typeof en) => (language === "zh-CN" ? zh : en)[key];
const status = (value: string) =>
  Object.hasOwn(en, value) ? w(value as keyof typeof en) : value;
const active = (state: string) =>
  ["queued", "submitting", "submitted", "running"].includes(state);
const comfyRoot = "/ai/comfy";
const sample = {
  "1": {
    class_type: "EmptyImage",
    inputs: { width: 256, height: 160, batch_size: 1, color: 1598527 },
  },
  "2": {
    class_type: "SaveImage",
    inputs: { filename_prefix: "Nexus", images: ["1", 0] },
  },
};

function InstancePanel({ items }: { items: Instance[] }) {
  const client = useQueryClient();
  const add = useMutation({
    mutationFn: (body: Schema["InstanceInput"]) =>
      api<Instance>(comfyRoot + "/instances", { method: "POST", body }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ["ai", "/comfy/instances"] }),
  });
  const remove = useMutation({
    mutationFn: (id: string) =>
      api<void>(comfyRoot + "/instances/" + id, { method: "DELETE" }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ["ai", "/comfy/instances"] }),
  });
  return (
    <section className="panel editor">
      <h2>{w("instances")}</h2>
      <ul className="ai-list">
        {items.map((instance) => (
          <li key={instance.id}>
            <div>
              <strong>{instance.name}</strong>
              <small>{instance.base_url}</small>
            </div>
            <button
              type="button"
              className="small-button"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(w("confirmRemove")))
                  remove.mutate(instance.id);
              }}
            >
              {w("remove")}
            </button>
          </li>
        ))}
      </ul>
      {remove.isError && <ErrorBanner error={remove.error} />}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          add.mutate({
            name: String(fields.get("name")),
            base_url: String(fields.get("base")),
          });
        }}
      >
        <div className="fields">
          <label>
            {t("name")}
            <input name="name" required maxLength={100} />
          </label>
          <label>
            {w("base")}
            <input
              type="url"
              name="base"
              required
              placeholder="http://comfyui:8188"
            />
          </label>
        </div>
        {add.isError && <ErrorBanner error={add.error} />}
        <div className="button-row">
          <button className="button primary" disabled={add.isPending}>
            {w("register")}
          </button>
        </div>
      </form>
    </section>
  );
}

function ImportPanel({ items }: { items: Workflow[] }) {
  const [graph, setGraph] = useState("");
  const [invalid, setInvalid] = useState(false);
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (body: Schema["WorkflowInput"]) =>
      api<Workflow>(comfyRoot + "/workflows", { method: "POST", body }),
    onSuccess: () => {
      setGraph("");
      void client.invalidateQueries({ queryKey: ["ai", "/comfy/workflows"] });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) =>
      api<void>(comfyRoot + "/workflows/" + id, { method: "DELETE" }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ["ai", "/comfy/workflows"] }),
  });
  return (
    <section className="panel editor">
      <h2>{w("import")}</h2>
      {items.length > 0 && (
        <ul className="ai-list" aria-label={w("savedWorkflows")}>
          {items.map((workflow) => (
            <li key={workflow.id}>
              <strong>{workflow.name}</strong>
              <button
                type="button"
                className="small-button"
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(w("confirmRemove")))
                    remove.mutate(workflow.id);
                }}
              >
                {w("remove")}
              </button>
            </li>
          ))}
        </ul>
      )}
      {remove.isError && <ErrorBanner error={remove.error} />}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          setInvalid(false);
          const name = String(new FormData(event.currentTarget).get("name"));
          try {
            const value: Schema["WorkflowInput"]["graph"] = JSON.parse(graph);
            save.mutate({ name, graph: value });
          } catch {
            setInvalid(true);
          }
        }}
      >
        <div className="fields">
          <label>
            {t("name")}
            <input name="name" required maxLength={100} />
          </label>
          <label>
            {w("graph")}
            <input
              type="file"
              accept=".json,application/json"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (!file) return;
                if (file.size > 1024 ** 2) {
                  setInvalid(true);
                  return;
                }
                void file.text().then(
                  (value) => {
                    setGraph(value);
                    setInvalid(false);
                  },
                  () => setInvalid(true),
                );
              }}
            />
          </label>
        </div>
        <label className="ai-json">
          {w("graph")}
          <textarea
            required
            rows={5}
            maxLength={1024 ** 2}
            value={graph}
            onChange={(event) => setGraph(event.target.value)}
          />
        </label>
        {invalid && (
          <p role="alert" className="error-banner">
            {w("invalid")}
          </p>
        )}
        {save.isError && <ErrorBanner error={save.error} />}
        <div className="button-row">
          <button className="button primary" disabled={save.isPending}>
            {w("save")}
          </button>
          <button
            className="button"
            type="button"
            onClick={() => {
              setGraph(JSON.stringify(sample, null, 2));
              setInvalid(false);
            }}
          >
            {w("example")}
          </button>
        </div>
      </form>
    </section>
  );
}

function RunPanel({
  instances,
  workflows,
  onRun,
}: {
  instances: Instance[];
  workflows: Workflow[];
  onRun: (row: Run) => void;
}) {
  const [inspection, setInspection] = useState("");
  const [folder, setFolder] = useState("");
  const directories = useQuery({
    queryKey: ["comfy-models", inspection],
    queryFn: ({ signal }) =>
      api<string[]>(comfyRoot + "/instances/" + inspection + "/models", {
        signal,
      }),
    enabled: Boolean(inspection),
  });
  const files = useQuery({
    queryKey: ["comfy-models", inspection, folder],
    queryFn: ({ signal }) =>
      api<string[]>(
        comfyRoot +
          "/instances/" +
          inspection +
          "/models?folder=" +
          encodeURIComponent(folder),
        { signal },
      ),
    enabled: Boolean(inspection && folder),
  });
  const run = useMutation({
    mutationFn: (body: Schema["StartRun"]) =>
      api<Run>(comfyRoot + "/runs", { method: "POST", body }),
    onSuccess: onRun,
  });
  return (
    <section className="panel editor">
      <h2>{w("run")}</h2>
      {!instances.length && <p className="muted">{w("noInstance")}</p>}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          run.mutate({
            instance_id: String(fields.get("instance")),
            workflow_id: String(fields.get("workflow")),
          });
        }}
      >
        <div className="fields">
          <label>
            {w("instance")}
            <select
              name="instance"
              aria-label={w("instance")}
              required
              onChange={(event) => {
                setInspection(event.target.value);
                setFolder("");
              }}
            >
              <option value="">—</option>
              {instances.map((item) => (
                <option value={item.id} key={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            {w("workflow")}
            <select name="workflow" aria-label={w("workflow")} required>
              <option value="">—</option>
              {workflows.map((item) => (
                <option value={item.id} key={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        {run.isError && <ErrorBanner error={run.error} />}
        <div className="button-row">
          <button
            className="button primary"
            disabled={!workflows.length || !instances.length || run.isPending}
          >
            {w("run")}
          </button>
        </div>
      </form>
      {inspection && (
        <details className="ai-form">
          <summary>{w("models")}</summary>
          {directories.isError && <ErrorBanner error={directories.error} />}
          {directories.data && (
            <label>
              {w("folder")}
              <select
                aria-label={w("folder")}
                value={folder}
                onChange={(event) => setFolder(event.target.value)}
              >
                <option value="">—</option>
                {directories.data.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </label>
          )}
          {files.isError && <ErrorBanner error={files.error} />}
          {files.data &&
            (files.data.length ? (
              <ul className="ai-list">
                {files.data.map((file) => (
                  <li key={file}>{file}</li>
                ))}
              </ul>
            ) : (
              <p>{w("noModels")}</p>
            ))}
        </details>
      )}
    </section>
  );
}

function RunDetail({ identity }: { identity: string }) {
  const client = useQueryClient();
  const path = comfyRoot + "/runs/" + identity;
  const query = useQuery({
    queryKey: ["comfy-run", identity],
    queryFn: ({ signal }) => api<Run>(path, { signal }),
    refetchInterval: (item) =>
      item.state.data && active(item.state.data.state) ? 1500 : false,
  });
  const live = Boolean(query.data && active(query.data.state));
  useEffect(() => {
    if (!live) return;
    const abort = new AbortController();
    let socket: WebSocket | undefined;
    void api<Schema["RunTicket"]>(path + "/ticket", {
      method: "POST",
      signal: abort.signal,
    })
      .then(({ ticket }) => {
        if (abort.signal.aborted) return;
        const protocol = location.protocol === "https:" ? "wss:" : "ws:";
        socket = new WebSocket(
          protocol + "//" + location.host + "/api/v1" + path + "/events",
        );
        socket.onopen = () => socket?.send(ticket);
        socket.onmessage = (event) => {
          const row: Run = JSON.parse(String(event.data));
          client.setQueryData(["comfy-run", identity], row);
          if (!active(row.state))
            void client.invalidateQueries({ queryKey: ["ai", "/comfy/runs"] });
        };
      })
      .catch(() => {
        /* The status query continues if the progress socket is unavailable. */
      });
    return () => {
      abort.abort();
      socket?.close();
    };
  }, [client, identity, live, path]);
  const cancel = useMutation({
    mutationFn: () => api<Run>(path + "/cancel", { method: "POST" }),
    onSuccess: (row) => {
      client.setQueryData(["comfy-run", identity], row);
      void client.invalidateQueries({ queryKey: ["ai", "/comfy/runs"] });
    },
  });
  if (query.isError) return <ErrorBanner error={query.error} />;
  if (!query.data) return <p role="status">{t("loading")}</p>;
  const row = query.data;
  return (
    <section className="panel editor">
      <h2>{w("progress")}</h2>
      <div className="ai-progress" role="status">
        <Badge
          tone={
            row.state === "succeeded"
              ? "good"
              : row.state === "failed"
                ? "bad"
                : "muted"
          }
        >
          {status(row.state)}
        </Badge>
        {row.event && <code>{row.event}</code>}
        {row.node && (
          <span>
            {w("node")} {row.node}
          </span>
        )}
        <span>
          {w("events")} {row.event_count}
        </span>
      </div>
      {row.progress_value !== null && row.progress_max !== null && (
        <progress
          value={row.progress_value}
          max={row.progress_max}
          aria-label={w("progress")}
        />
      )}
      {row.error && (
        <p role="alert" className="error-banner">
          {row.error}
        </p>
      )}
      {cancel.isError && <ErrorBanner error={cancel.error} />}
      {(row.state === "queued" || row.state === "submitted") && (
        <button
          type="button"
          className="button"
          disabled={cancel.isPending}
          onClick={() => cancel.mutate()}
        >
          {w("cancel")}
        </button>
      )}
      {row.artifacts.length > 0 && (
        <div className="ai-artifacts">
          <h3>{w("result")}</h3>
          <div className="ai-grid">
            {row.artifacts.map((image, index) => {
              const url = "/api/v1" + path + "/results/" + index;
              return (
                <figure key={url}>
                  <img src={url} alt={image.filename} loading="lazy" />
                  <figcaption>
                    {image.filename}{" "}
                    <a href={url} download={image.filename}>
                      {w("download")}
                    </a>
                  </figcaption>
                </figure>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

export function Workflows() {
  const instances = useAi<Instance[]>("/comfy/instances");
  const workflows = useAi<Workflow[]>("/comfy/workflows");
  const history = useQuery({
    queryKey: ["ai", "/comfy/runs"],
    queryFn: ({ signal }) => api<Run[]>(comfyRoot + "/runs", { signal }),
    refetchInterval: 5000,
  });
  const [selected, setSelected] = useState(() => {
    const id = new URLSearchParams(location.search).get("run");
    return id && /^[0-9a-f-]{36}$/.test(id) ? id : "";
  });
  const client = useQueryClient();
  const failing = [instances, workflows, history].find((item) => item.isError);
  return (
    <>
      {failing && <ErrorBanner error={failing.error} />}
      <div className="ai-grid">
        <InstancePanel items={instances.data ?? []} />
        <ImportPanel items={workflows.data ?? []} />
      </div>
      <RunPanel
        instances={instances.data ?? []}
        workflows={workflows.data ?? []}
        onRun={(row) => {
          client.setQueryData(["comfy-run", row.id], row);
          setSelected(row.id);
          void client.invalidateQueries({ queryKey: ["ai", "/comfy/runs"] });
        }}
      />
      {selected && <RunDetail key={selected} identity={selected} />}
      <section className="panel editor">
        <h2>{w("history")}</h2>
        {history.data?.length ? (
          <ul className="ai-list">
            {history.data.map((row) => (
              <li key={row.id}>
                <div>
                  <strong>
                    {workflows.data?.find((item) => item.id === row.workflow_id)
                      ?.name ?? row.workflow_id}
                  </strong>
                  <small>
                    <Timestamp
                      value={new Date(row.created_at * 1000).toISOString()}
                    />
                  </small>
                </div>
                <button
                  className="small-button"
                  type="button"
                  onClick={() => setSelected(row.id)}
                >
                  {status(row.state)}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">{w("noRuns")}</p>
        )}
      </section>
    </>
  );
}
