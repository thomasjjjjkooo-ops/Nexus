import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schema = components["schemas"];
type Inventory = Schema["ModelInventoryView"];
type RescanResult = Schema["ModelRescanResult"];

const en = {
  hint: "Unified read-only inventory of local and remote node model weights (.gguf, .safetensors, .ckpt, .pt, .bin, .onnx). Configure NEXUS_MODEL_DIRS on the control plane and --model-dirs / NEXUS_AGENT_MODEL_DIRS on remote Go agents.",
  rescan: "Rescan local directories",
  rescanned: "Local scan complete",
  totalFiles: "Total model files",
  totalStorage: "Total disk footprint",
  duplicates: "Duplicate groups",
  reclaimable: "Reclaimable copies",
  storageByNode: "Storage by node",
  storageByCategory: "Storage by category",
  allNodes: "All nodes",
  allCategories: "All categories",
  duplicatesOnly: "Duplicates only",
  search: "Search model name, path, node, or fingerprint…",
  empty: "No model files discovered yet.",
  configuredDirs: "Configured local directories",
  noLocalDirs: "No local NEXUS_MODEL_DIRS configured.",
  colModel: "Model",
  colNode: "Node",
  colCategory: "Category",
  colSize: "Size",
  colFingerprint: "Fingerprint",
  colModified: "Modified",
  copies: "copies",
  localHost: "Control plane host",
  files: "files",
};

const zh: Record<keyof typeof en, string> = {
  hint: "统一清点控制平面宿主机与各远程节点上的本地模型权重（.gguf / .safetensors / .ckpt / .pt / .bin / .onnx）。控制平面通过 NEXUS_MODEL_DIRS 配置只读目录，远程 Go Agent 通过 --model-dirs 或 NEXUS_AGENT_MODEL_DIRS 配置。",
  rescan: "重新扫描本机目录",
  rescanned: "本机目录扫描完成",
  totalFiles: "模型文件总数",
  totalStorage: "总磁盘占用",
  duplicates: "跨机重复组",
  reclaimable: "可回收副本空间",
  storageByNode: "按节点存储分布",
  storageByCategory: "按模型分类分布",
  allNodes: "全部节点",
  allCategories: "全部分类",
  duplicatesOnly: "仅显示重复模型",
  search: "搜索模型名称、路径、节点或指纹…",
  empty: "尚未扫描到任何模型文件。",
  configuredDirs: "已配置的本机目录",
  noLocalDirs: "未配置本机 NEXUS_MODEL_DIRS 目录。",
  colModel: "模型文件",
  colNode: "所属节点",
  colCategory: "分类",
  colSize: "大小",
  colFingerprint: "指纹摘要",
  colModified: "修改时间",
  copies: "份副本",
  localHost: "控制平面宿主机",
  files: "个文件",
};

const m = (key: keyof typeof en) => (language === "zh-CN" ? zh : en)[key];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let val = bytes / 1024;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val.toFixed(val >= 100 ? 0 : val >= 10 ? 1 : 2)} ${units[idx]}`;
}

export function ModelInventory({ administrator }: { administrator: boolean }) {
  const client = useQueryClient();
  const [nodeFilter, setNodeFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [search, setSearch] = useState("");
  const [duplicatesOnly, setDuplicatesOnly] = useState(false);
  const [rescanBanner, setRescanBanner] = useState<string | null>(null);

  const inventory = useQuery({
    queryKey: [
      "model-inventory",
      nodeFilter,
      categoryFilter,
      search,
      duplicatesOnly,
    ],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams();
      if (nodeFilter) qs.set("node_id", nodeFilter);
      if (categoryFilter) qs.set("category", categoryFilter);
      if (search.trim()) qs.set("search", search.trim());
      if (duplicatesOnly) qs.set("duplicates_only", "true");
      const suffix = qs.toString() ? `?${qs.toString()}` : "";
      return api<Inventory>(`/models/inventory${suffix}`, { signal });
    },
  });

  const rescan = useMutation({
    mutationFn: () => api<RescanResult>("/models/rescan", { method: "POST" }),
    onSuccess: (res) => {
      setRescanBanner(
        `${m("rescanned")}: ${res.scanned_files} ${m("files")} (${formatBytes(res.total_bytes)})`,
      );
      void client.invalidateQueries({ queryKey: ["model-inventory"] });
    },
  });

  const data = inventory.data;
  const maxNodeBytes = Math.max(
    1,
    ...(data?.by_node.map((row) => row.total_bytes) ?? [1]),
  );

  return (
    <div className="stack">
      <section className="panel editor">
        <div className="panel-head">
          <p className="muted">{m("hint")}</p>
          {administrator && (
            <button
              type="button"
              className="button primary"
              disabled={rescan.isPending}
              onClick={() => rescan.mutate()}
            >
              {m("rescan")}
            </button>
          )}
        </div>
        {rescanBanner && <p className="appearance-notice">{rescanBanner}</p>}
        {rescan.isError && <ErrorBanner error={rescan.error} />}
        {inventory.isError && <ErrorBanner error={inventory.error} />}
        {inventory.isPending && (
          <p role="status" className="muted">
            {t("loading")}
          </p>
        )}
        {data && (
          <>
            <div className="status-kpi-grid">
              <div className="status-kpi">
                <small className="muted">{m("totalFiles")}</small>
                <strong>{data.total_files}</strong>
              </div>
              <div className="status-kpi">
                <small className="muted">{m("totalStorage")}</small>
                <strong>{formatBytes(data.total_bytes)}</strong>
              </div>
              <div className="status-kpi">
                <small className="muted">{m("duplicates")}</small>
                <strong>{data.duplicate_groups}</strong>
              </div>
              <div className="status-kpi">
                <small className="muted">{m("reclaimable")}</small>
                <strong>{formatBytes(data.duplicate_reclaimable_bytes)}</strong>
              </div>
            </div>
            <p className="muted" style={{ marginTop: "0.75rem" }}>
              {m("configuredDirs")}:{" "}
              {data.configured_local_dirs.length > 0 ? (
                data.configured_local_dirs.map((label) => (
                  <code key={label} style={{ marginInlineEnd: "0.4rem" }}>
                    {label}
                  </code>
                ))
              ) : (
                <span>{m("noLocalDirs")}</span>
              )}
            </p>
          </>
        )}
      </section>

      {data && (data.by_node.length > 0 || data.by_category.length > 0) && (
        <div className="ai-grid">
          <section className="panel editor">
            <h2>{m("storageByNode")}</h2>
            <div className="quota-bars">
              {data.by_node.map((node) => {
                const pct = Math.min(
                  100,
                  Math.round((node.total_bytes / maxNodeBytes) * 100),
                );
                return (
                  <div className="quota-item" key={node.node_id}>
                    <div className="quota-meta">
                      <strong>
                        {node.node_id === "local"
                          ? m("localHost")
                          : node.node_name}
                      </strong>
                      <span>
                        {node.file_count} {m("files")} ·{" "}
                        {formatBytes(node.total_bytes)}
                      </span>
                    </div>
                    <div className="quota-track">
                      <div
                        className="quota-fill"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
          <section className="panel editor">
            <h2>{m("storageByCategory")}</h2>
            <ul className="ai-list">
              {data.by_category.map((cat) => (
                <li key={cat.category}>
                  <div>
                    <Badge tone="muted">{cat.category}</Badge>
                  </div>
                  <span>
                    {cat.file_count} {m("files")} ·{" "}
                    {formatBytes(cat.total_bytes)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}

      <section className="panel editor">
        <div className="panel-head">
          <h2>{t("modelInventory")}</h2>
          <div className="actions-row">
            <select
              aria-label={m("colNode")}
              value={nodeFilter}
              onChange={(e) => setNodeFilter(e.target.value)}
            >
              <option value="">{m("allNodes")}</option>
              {(data?.by_node ?? []).map((node) => (
                <option key={node.node_id} value={node.node_id}>
                  {node.node_id === "local" ? m("localHost") : node.node_name}
                </option>
              ))}
            </select>
            <select
              aria-label={m("colCategory")}
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
            >
              <option value="">{m("allCategories")}</option>
              {(data?.by_category ?? []).map((cat) => (
                <option key={cat.category} value={cat.category}>
                  {cat.category}
                </option>
              ))}
            </select>
            <input
              type="search"
              aria-label={m("search")}
              placeholder={m("search")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={duplicatesOnly}
                onChange={(e) => setDuplicatesOnly(e.target.checked)}
              />
              <span>{m("duplicatesOnly")}</span>
            </label>
          </div>
        </div>

        {data && data.items.length === 0 && (
          <p className="muted">{m("empty")}</p>
        )}
        {data && data.items.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{m("colModel")}</th>
                  <th>{m("colNode")}</th>
                  <th>{m("colCategory")}</th>
                  <th>{m("colSize")}</th>
                  <th>{m("colFingerprint")}</th>
                  <th>{m("colModified")}</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <strong>{item.name}</strong>
                      <div>
                        <small className="muted">
                          {item.root_label}/{item.rel_path}
                        </small>
                      </div>
                    </td>
                    <td>
                      {item.node_id === "local"
                        ? m("localHost")
                        : item.node_name}
                    </td>
                    <td>
                      <Badge tone="muted">{item.category}</Badge>{" "}
                      <small className="muted">{item.extension}</small>
                    </td>
                    <td>{formatBytes(item.size_bytes)}</td>
                    <td>
                      <code>{item.fingerprint.slice(0, 12)}</code>{" "}
                      {item.duplicate_count > 1 && (
                        <Badge tone="warn">
                          {item.duplicate_count} {m("copies")}
                        </Badge>
                      )}
                    </td>
                    <td>
                      <Timestamp
                        value={new Date(item.modified_at * 1000).toISOString()}
                      />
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
