import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { useAi } from "./ai";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schema = components["schemas"];
type Run = Schema["RunView"];
type Instance = Schema["InstanceView"];
type Workflow = Schema["WorkflowView"];
type WorkflowParam = Schema["WorkflowParameter"];
type GalleryItem = Schema["GalleryItem"];
type GalleryPage = Schema["GalleryPage"];
type ParamValue = string | number | boolean;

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
  editParams: "Parameters",
  paramCount: "params",
  paramEditorTitle: "Workflow parameter form schema",
  detectParams: "Auto-detect from graph",
  addParam: "Add parameter",
  saveParams: "Save parameters",
  paramKey: "Key",
  paramLabel: "Label",
  paramNode: "Node ID",
  paramInput: "Input key",
  paramKind: "Type",
  paramDefault: "Default",
  paramMin: "Min",
  paramMax: "Max",
  paramOptions: "Options (comma-separated)",
  noParams: "No exposed parameters. Runs will use the stored graph values.",
  runParams: "Workflow parameters",
  gallery: "Works gallery",
  galleryEmpty: "No completed artwork yet.",
  gallerySearch: "Search prompt, filename, or workflow…",
  galleryWorkflowFilter: "Filter gallery by workflow",
  galleryAllWorkflows: "All workflows",
  galleryCount: "works",
  replay: "Replay parameters",
  replayedHint: "Loaded parameters from gallery into the run form.",
  close: "Close",
  preview: "Preview",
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
  editParams: "参数表单",
  paramCount: "个参数",
  paramEditorTitle: "工作流参数表单定义",
  detectParams: "自动提取节点参数",
  addParam: "新增参数",
  saveParams: "保存参数定义",
  paramKey: "参数键",
  paramLabel: "显示名称",
  paramNode: "节点 ID",
  paramInput: "输入字段",
  paramKind: "类型",
  paramDefault: "默认值",
  paramMin: "最小值",
  paramMax: "最大值",
  paramOptions: "下拉选项（逗号分隔）",
  noParams: "尚未配置公开参数，提交时将直接使用工作流默认配置。",
  runParams: "运行参数",
  gallery: "作品画廊",
  galleryEmpty: "暂无已生成的作品。",
  gallerySearch: "搜索提示词、文件名或工作流…",
  galleryWorkflowFilter: "按工作流筛选作品",
  galleryAllWorkflows: "全部工作流",
  galleryCount: "幅作品",
  replay: "复现参数",
  replayedHint: "已将作品参数回填至运行表单。",
  close: "关闭",
  preview: "查看大图",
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

function sanitizeKey(raw: string): string {
  const cleaned = raw
    .replace(/[^A-Za-z0-9_.-]+/g, "_")
    .replace(/^[^A-Za-z0-9]+/, "");
  return (cleaned || "param").slice(0, 60);
}

function detectParametersFromGraph(
  graph: Record<string, Record<string, unknown>>,
): WorkflowParam[] {
  const detected: WorkflowParam[] = [];
  const usedKeys = new Set<string>();
  for (const [nodeId, node] of Object.entries(graph)) {
    const inputs = node?.inputs;
    if (!inputs || typeof inputs !== "object" || Array.isArray(inputs))
      continue;
    for (const [inputKey, value] of Object.entries(
      inputs as Record<string, unknown>,
    )) {
      if (Array.isArray(value) || value === null || typeof value === "object") {
        continue;
      }
      let baseKey = sanitizeKey(`${inputKey}_${nodeId}`);
      if (!usedKeys.has(sanitizeKey(inputKey))) {
        baseKey = sanitizeKey(inputKey);
      }
      let key = baseKey;
      let suffix = 2;
      while (usedKeys.has(key)) {
        key = `${baseKey}_${suffix++}`;
      }
      usedKeys.add(key);

      let kind: WorkflowParam["kind"] = "text";
      let defaultVal: ParamValue | null = null;
      if (typeof value === "boolean") {
        kind = "bool";
        defaultVal = value;
      } else if (typeof value === "number") {
        kind = Number.isInteger(value) ? "int" : "float";
        defaultVal = value;
      } else if (typeof value === "string") {
        const lower = inputKey.toLowerCase();
        kind =
          value.length > 60 ||
          lower.includes("prompt") ||
          lower === "text" ||
          lower.includes("positive") ||
          lower.includes("negative")
            ? "textarea"
            : "text";
        defaultVal = value;
      }
      detected.push({
        key,
        label: `${inputKey} (#${nodeId})`,
        node_id: nodeId,
        input_key: inputKey,
        kind,
        default: defaultVal,
        min_value: null,
        max_value: null,
        options: [],
      });
      if (detected.length >= 20) return detected;
    }
  }
  return detected;
}

function defaultValuesForWorkflow(
  workflow: Workflow | undefined,
): Record<string, ParamValue> {
  if (!workflow) return {};
  const result: Record<string, ParamValue> = {};
  for (const spec of workflow.parameter_schema ?? []) {
    if (spec.default !== undefined && spec.default !== null) {
      result[spec.key] = spec.default;
      continue;
    }
    const node = workflow.graph[spec.node_id] as
      { inputs?: Record<string, unknown> } | undefined;
    const graphVal = node?.inputs?.[spec.input_key];
    if (
      typeof graphVal === "string" ||
      typeof graphVal === "number" ||
      typeof graphVal === "boolean"
    ) {
      result[spec.key] = graphVal;
    } else if (spec.kind === "bool") {
      result[spec.key] = false;
    } else if (spec.kind === "int" || spec.kind === "float") {
      result[spec.key] = spec.min_value ?? 0;
    } else if (spec.kind === "select") {
      result[spec.key] = spec.options?.[0] ?? "";
    } else {
      result[spec.key] = "";
    }
  }
  return result;
}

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

interface EditableParam {
  key: string;
  label: string;
  node_id: string;
  input_key: string;
  kind: NonNullable<WorkflowParam["kind"]>;
  defaultText: string;
  minText: string;
  maxText: string;
  optionsText: string;
}

function toEditable(spec: WorkflowParam): EditableParam {
  return {
    key: spec.key,
    label: spec.label,
    node_id: spec.node_id,
    input_key: spec.input_key,
    kind: spec.kind ?? "text",
    defaultText:
      spec.default === undefined || spec.default === null
        ? ""
        : String(spec.default),
    minText:
      spec.min_value === undefined || spec.min_value === null
        ? ""
        : String(spec.min_value),
    maxText:
      spec.max_value === undefined || spec.max_value === null
        ? ""
        : String(spec.max_value),
    optionsText: (spec.options ?? []).join(", "),
  };
}

function fromEditable(row: EditableParam): WorkflowParam {
  let defaultVal: ParamValue | null = null;
  if (row.defaultText.trim() !== "") {
    if (row.kind === "bool") {
      defaultVal = row.defaultText.trim().toLowerCase() === "true";
    } else if (row.kind === "int") {
      const parsed = Number.parseInt(row.defaultText, 10);
      defaultVal = Number.isNaN(parsed) ? null : parsed;
    } else if (row.kind === "float") {
      const parsed = Number.parseFloat(row.defaultText);
      defaultVal = Number.isNaN(parsed) ? null : parsed;
    } else {
      defaultVal = row.defaultText;
    }
  }
  const minVal =
    row.minText.trim() === "" ? null : Number.parseFloat(row.minText);
  const maxVal =
    row.maxText.trim() === "" ? null : Number.parseFloat(row.maxText);
  const options = row.optionsText
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return {
    key: row.key.trim(),
    label: row.label.trim() || row.key.trim(),
    node_id: row.node_id.trim(),
    input_key: row.input_key.trim(),
    kind: row.kind,
    default: defaultVal,
    min_value: minVal !== null && !Number.isNaN(minVal) ? minVal : null,
    max_value: maxVal !== null && !Number.isNaN(maxVal) ? maxVal : null,
    options,
  };
}

function ParameterSchemaEditor({
  workflow,
  onClose,
}: {
  workflow: Workflow;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [rows, setRows] = useState<EditableParam[]>(() =>
    (workflow.parameter_schema ?? []).map(toEditable),
  );
  const update = useMutation({
    mutationFn: (body: Schema["WorkflowUpdate"]) =>
      api<Workflow>(`${comfyRoot}/workflows/${workflow.id}`, {
        method: "PUT",
        body,
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["ai", "/comfy/workflows"] });
      onClose();
    },
  });

  const updateRow = (index: number, patch: Partial<EditableParam>) => {
    setRows((prev) =>
      prev.map((item, idx) => (idx === index ? { ...item, ...patch } : item)),
    );
  };

  return (
    <section className="panel editor">
      <div className="panel-head">
        <h2>
          {w("paramEditorTitle")}: {workflow.name}
        </h2>
        <div className="actions-row">
          <button
            type="button"
            className="small-button"
            onClick={() =>
              setRows(
                detectParametersFromGraph(
                  workflow.graph as Record<string, Record<string, unknown>>,
                ).map(toEditable),
              )
            }
          >
            {w("detectParams")}
          </button>
          <button
            type="button"
            className="small-button"
            onClick={() =>
              setRows((prev) => [
                ...prev,
                {
                  key: `param_${prev.length + 1}`,
                  label: `Parameter ${prev.length + 1}`,
                  node_id: Object.keys(workflow.graph)[0] ?? "1",
                  input_key: "",
                  kind: "text",
                  defaultText: "",
                  minText: "",
                  maxText: "",
                  optionsText: "",
                },
              ])
            }
          >
            {w("addParam")}
          </button>
          <button type="button" className="small-button" onClick={onClose}>
            {w("close")}
          </button>
        </div>
      </div>
      {rows.length === 0 ? (
        <p className="muted">{w("noParams")}</p>
      ) : (
        <div className="param-editor-list">
          {rows.map((row, idx) => (
            <div className="param-editor-row" key={`${idx}-${row.node_id}`}>
              <label>
                {w("paramKey")}
                <input
                  value={row.key}
                  onChange={(e) => updateRow(idx, { key: e.target.value })}
                />
              </label>
              <label>
                {w("paramLabel")}
                <input
                  value={row.label}
                  onChange={(e) => updateRow(idx, { label: e.target.value })}
                />
              </label>
              <label>
                {w("paramNode")}
                <input
                  value={row.node_id}
                  onChange={(e) => updateRow(idx, { node_id: e.target.value })}
                />
              </label>
              <label>
                {w("paramInput")}
                <input
                  value={row.input_key}
                  onChange={(e) =>
                    updateRow(idx, { input_key: e.target.value })
                  }
                />
              </label>
              <label>
                {w("paramKind")}
                <select
                  value={row.kind}
                  onChange={(e) =>
                    updateRow(idx, {
                      kind: e.target.value as EditableParam["kind"],
                    })
                  }
                >
                  <option value="text">text</option>
                  <option value="textarea">textarea</option>
                  <option value="int">int</option>
                  <option value="float">float</option>
                  <option value="bool">bool</option>
                  <option value="select">select</option>
                </select>
              </label>
              <label>
                {w("paramDefault")}
                <input
                  value={row.defaultText}
                  onChange={(e) =>
                    updateRow(idx, { defaultText: e.target.value })
                  }
                />
              </label>
              {(row.kind === "int" || row.kind === "float") && (
                <>
                  <label>
                    {w("paramMin")}
                    <input
                      type="number"
                      step="any"
                      value={row.minText}
                      onChange={(e) =>
                        updateRow(idx, { minText: e.target.value })
                      }
                    />
                  </label>
                  <label>
                    {w("paramMax")}
                    <input
                      type="number"
                      step="any"
                      value={row.maxText}
                      onChange={(e) =>
                        updateRow(idx, { maxText: e.target.value })
                      }
                    />
                  </label>
                </>
              )}
              {row.kind === "select" && (
                <label>
                  {w("paramOptions")}
                  <input
                    value={row.optionsText}
                    onChange={(e) =>
                      updateRow(idx, { optionsText: e.target.value })
                    }
                  />
                </label>
              )}
              <button
                type="button"
                className="small-button"
                onClick={() =>
                  setRows((prev) => prev.filter((_, i) => i !== idx))
                }
              >
                {w("remove")}
              </button>
            </div>
          ))}
        </div>
      )}
      {update.isError && <ErrorBanner error={update.error} />}
      <div className="button-row">
        <button
          type="button"
          className="button primary"
          disabled={update.isPending}
          onClick={() =>
            update.mutate({
              parameter_schema: rows.map(fromEditable),
            })
          }
        >
          {w("saveParams")}
        </button>
      </div>
    </section>
  );
}

function ImportPanel({
  items,
  onEditParams,
}: {
  items: Workflow[];
  onEditParams: (workflow: Workflow) => void;
}) {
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
              <div>
                <strong>{workflow.name}</strong>
                {(workflow.parameter_schema?.length ?? 0) > 0 && (
                  <small>
                    {workflow.parameter_schema?.length} {w("paramCount")}
                  </small>
                )}
              </div>
              <div className="actions-row">
                <button
                  type="button"
                  className="small-button"
                  onClick={() => onEditParams(workflow)}
                >
                  {w("editParams")}
                </button>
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
              </div>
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

interface ReplayRequest {
  instanceId: string;
  workflowId: string;
  parameters: Record<string, ParamValue>;
  nonce: number;
}

function RunPanel({
  instances,
  workflows,
  replay,
  onRun,
}: {
  instances: Instance[];
  workflows: Workflow[];
  replay: ReplayRequest | null;
  onRun: (row: Run) => void;
}) {
  const [inspection, setInspection] = useState(() => replay?.instanceId ?? "");
  const [workflowId, setWorkflowId] = useState(() => replay?.workflowId ?? "");
  const [paramValues, setParamValues] = useState<Record<string, ParamValue>>(
    () => {
      if (!replay) return {};
      const wf = workflows.find((item) => item.id === replay.workflowId);
      return {
        ...defaultValuesForWorkflow(wf),
        ...replay.parameters,
      };
    },
  );
  const [replayNotice, setReplayNotice] = useState(() => Boolean(replay));
  const [folder, setFolder] = useState("");

  const activeWorkflow = useMemo(
    () => workflows.find((item) => item.id === workflowId),
    [workflows, workflowId],
  );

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
    onSuccess: (row) => {
      setReplayNotice(false);
      onRun(row);
    },
  });

  const schema = activeWorkflow?.parameter_schema ?? [];

  return (
    <section className="panel editor">
      <h2>{w("run")}</h2>
      {!instances.length && <p className="muted">{w("noInstance")}</p>}
      {replayNotice && <p className="appearance-notice">{w("replayedHint")}</p>}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const parameters: Record<string, ParamValue> = {};
          for (const spec of schema) {
            if (Object.hasOwn(paramValues, spec.key)) {
              parameters[spec.key] = paramValues[spec.key];
            }
          }
          run.mutate({
            instance_id: inspection,
            workflow_id: workflowId,
            parameters,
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
              value={inspection}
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
            <select
              name="workflow"
              aria-label={w("workflow")}
              required
              value={workflowId}
              onChange={(event) => {
                const nextId = event.target.value;
                setWorkflowId(nextId);
                setReplayNotice(false);
                const wf = workflows.find((item) => item.id === nextId);
                setParamValues(defaultValuesForWorkflow(wf));
              }}
            >
              <option value="">—</option>
              {workflows.map((item) => (
                <option value={item.id} key={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
        </div>

        {schema.length > 0 && (
          <div className="form-grid" aria-label={w("runParams")}>
            <h3>{w("runParams")}</h3>
            {schema.map((spec) => {
              const current = paramValues[spec.key];
              if (spec.kind === "bool") {
                return (
                  <label className="checkbox-row" key={spec.key}>
                    <input
                      type="checkbox"
                      checked={Boolean(current)}
                      onChange={(e) =>
                        setParamValues((prev) => ({
                          ...prev,
                          [spec.key]: e.target.checked,
                        }))
                      }
                    />
                    <span>{spec.label}</span>
                  </label>
                );
              }
              if (spec.kind === "textarea") {
                return (
                  <label key={spec.key}>
                    {spec.label}
                    <textarea
                      rows={3}
                      value={String(current ?? "")}
                      onChange={(e) =>
                        setParamValues((prev) => ({
                          ...prev,
                          [spec.key]: e.target.value,
                        }))
                      }
                    />
                  </label>
                );
              }
              if (spec.kind === "select") {
                return (
                  <label key={spec.key}>
                    {spec.label}
                    <select
                      value={String(current ?? "")}
                      onChange={(e) =>
                        setParamValues((prev) => ({
                          ...prev,
                          [spec.key]: e.target.value,
                        }))
                      }
                    >
                      {(spec.options ?? []).map((opt) => (
                        <option key={opt} value={opt}>
                          {opt}
                        </option>
                      ))}
                    </select>
                  </label>
                );
              }
              if (spec.kind === "int" || spec.kind === "float") {
                return (
                  <label key={spec.key}>
                    {spec.label}
                    <input
                      type="number"
                      step={spec.kind === "int" ? 1 : "any"}
                      min={spec.min_value ?? undefined}
                      max={spec.max_value ?? undefined}
                      value={typeof current === "number" ? String(current) : ""}
                      onChange={(e) => {
                        const raw = e.target.value;
                        const parsed =
                          spec.kind === "int"
                            ? Number.parseInt(raw, 10)
                            : Number.parseFloat(raw);
                        if (!Number.isNaN(parsed)) {
                          setParamValues((prev) => ({
                            ...prev,
                            [spec.key]: parsed,
                          }));
                        }
                      }}
                    />
                  </label>
                );
              }
              return (
                <label key={spec.key}>
                  {spec.label}
                  <input
                    value={String(current ?? "")}
                    onChange={(e) =>
                      setParamValues((prev) => ({
                        ...prev,
                        [spec.key]: e.target.value,
                      }))
                    }
                  />
                </label>
              );
            })}
          </div>
        )}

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

function GalleryPanel({
  workflows,
  onReplay,
}: {
  workflows: Workflow[];
  onReplay: (item: GalleryItem) => void;
}) {
  const [workflowFilter, setWorkflowFilter] = useState("");
  const [search, setSearch] = useState("");
  const [activeItem, setActiveItem] = useState<GalleryItem | null>(null);

  const query = useQuery({
    queryKey: ["comfy-gallery", workflowFilter, search],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams();
      if (workflowFilter) qs.set("workflow_id", workflowFilter);
      if (search.trim()) qs.set("search", search.trim());
      qs.set("limit", "48");
      return api<GalleryPage>(`${comfyRoot}/gallery?${qs.toString()}`, {
        signal,
      });
    },
  });

  useEffect(() => {
    if (!activeItem) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setActiveItem(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeItem]);

  return (
    <section className="panel editor">
      <div className="panel-head">
        <h2>
          {w("gallery")}{" "}
          {query.data && (
            <Badge tone="muted">
              {query.data.total} {w("galleryCount")}
            </Badge>
          )}
        </h2>
        <div className="actions-row">
          <select
            aria-label={w("galleryWorkflowFilter")}
            value={workflowFilter}
            onChange={(e) => setWorkflowFilter(e.target.value)}
          >
            <option value="">{w("galleryAllWorkflows")}</option>
            {workflows.map((wf) => (
              <option key={wf.id} value={wf.id}>
                {wf.name}
              </option>
            ))}
          </select>
          <input
            type="search"
            aria-label={w("gallerySearch")}
            placeholder={w("gallerySearch")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>
      {query.isError && <ErrorBanner error={query.error} />}
      {query.data && query.data.items.length === 0 && (
        <p className="muted">{w("galleryEmpty")}</p>
      )}
      {query.data && query.data.items.length > 0 && (
        <div className="gallery-grid">
          {query.data.items.map((item) => {
            const entries = Object.entries(item.parameters ?? {});
            return (
              <article
                className="gallery-card"
                key={`${item.run_id}-${item.artifact_index}`}
              >
                <button
                  type="button"
                  className="gallery-thumb"
                  aria-label={`${w("preview")} ${item.filename}`}
                  onClick={() => setActiveItem(item)}
                >
                  <img
                    src={item.image_url}
                    alt={item.filename}
                    loading="lazy"
                  />
                </button>
                <div className="gallery-meta">
                  <strong>{item.workflow_name}</strong>
                  <span className="muted">{item.filename}</span>
                  <small className="muted">
                    <Timestamp
                      value={new Date(item.created_at * 1000).toISOString()}
                    />
                  </small>
                </div>
                {entries.length > 0 && (
                  <div className="gallery-params">
                    {entries.slice(0, 4).map(([k, v]) => (
                      <span className="gallery-chip" key={k}>
                        {k}: {String(v)}
                      </span>
                    ))}
                  </div>
                )}
                <div className="actions-row">
                  <button
                    type="button"
                    className="small-button"
                    onClick={() => onReplay(item)}
                  >
                    {w("replay")}
                  </button>
                  <a
                    className="small-button"
                    href={item.image_url}
                    download={item.filename}
                  >
                    {w("download")}
                  </a>
                </div>
              </article>
            );
          })}
        </div>
      )}
      {activeItem && (
        <div
          className="lightbox-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={activeItem.filename}
          onClick={() => setActiveItem(null)}
        >
          <div className="lightbox-dialog" onClick={(e) => e.stopPropagation()}>
            <div className="panel-head">
              <div>
                <strong>{activeItem.workflow_name}</strong>{" "}
                <span className="muted">({activeItem.instance_name})</span>
              </div>
              <button
                type="button"
                className="small-button"
                onClick={() => setActiveItem(null)}
              >
                {w("close")}
              </button>
            </div>
            <img
              className="lightbox-image"
              src={activeItem.image_url}
              alt={activeItem.filename}
            />
            {Object.keys(activeItem.parameters ?? {}).length > 0 && (
              <div className="gallery-params">
                {Object.entries(activeItem.parameters ?? {}).map(([k, v]) => (
                  <span className="gallery-chip" key={k}>
                    {k}: {String(v)}
                  </span>
                ))}
              </div>
            )}
            <div className="actions-row">
              <button
                type="button"
                className="button primary"
                onClick={() => {
                  onReplay(activeItem);
                  setActiveItem(null);
                }}
              >
                {w("replay")}
              </button>
              <a
                className="button"
                href={activeItem.image_url}
                download={activeItem.filename}
              >
                {w("download")}
              </a>
            </div>
          </div>
        </div>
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
          if (!active(row.state)) {
            void client.invalidateQueries({ queryKey: ["ai", "/comfy/runs"] });
            void client.invalidateQueries({ queryKey: ["comfy-gallery"] });
          }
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
  const paramEntries = Object.entries(row.parameters ?? {});
  return (
    <section
      className="panel editor"
      aria-labelledby="workflow-progress-heading"
    >
      <h2 id="workflow-progress-heading">{w("progress")}</h2>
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
      {paramEntries.length > 0 && (
        <div className="gallery-params">
          {paramEntries.map(([k, v]) => (
            <span className="gallery-chip" key={k}>
              {k}: {String(v)}
            </span>
          ))}
        </div>
      )}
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
  const [editingWorkflowId, setEditingWorkflowId] = useState<string | null>(
    null,
  );
  const [replay, setReplay] = useState<ReplayRequest | null>(null);
  const client = useQueryClient();
  const failing = [instances, workflows, history].find((item) => item.isError);
  const editingWorkflow = useMemo(
    () => workflows.data?.find((item) => item.id === editingWorkflowId) ?? null,
    [workflows.data, editingWorkflowId],
  );

  return (
    <>
      {failing && <ErrorBanner error={failing.error} />}
      <div className="ai-grid">
        <InstancePanel items={instances.data ?? []} />
        <ImportPanel
          items={workflows.data ?? []}
          onEditParams={(wf) => setEditingWorkflowId(wf.id)}
        />
      </div>
      {editingWorkflow && (
        <ParameterSchemaEditor
          key={editingWorkflow.id}
          workflow={editingWorkflow}
          onClose={() => setEditingWorkflowId(null)}
        />
      )}
      <RunPanel
        key={replay ? replay.nonce : 0}
        instances={instances.data ?? []}
        workflows={workflows.data ?? []}
        replay={replay}
        onRun={(row) => {
          client.setQueryData(["comfy-run", row.id], row);
          setSelected(row.id);
          void client.invalidateQueries({ queryKey: ["ai", "/comfy/runs"] });
        }}
      />
      {selected && <RunDetail key={selected} identity={selected} />}
      <GalleryPanel
        workflows={workflows.data ?? []}
        onReplay={(item) => {
          setReplay({
            instanceId: item.instance_id,
            workflowId: item.workflow_id,
            parameters: item.parameters ?? {},
            nonce: Date.now(),
          });
        }}
      />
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
