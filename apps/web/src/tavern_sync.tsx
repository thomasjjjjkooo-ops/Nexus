import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { components } from "@nexus/contracts";
import { type FormEvent, useState } from "react";
import { api } from "./api";
import { Badge, ErrorBanner } from "./common";
import { t, useLanguage } from "./copy";

type Schema = components["schemas"];
type Overview = Schema["TavernSyncView"];
type Device = Schema["SyncDeviceView"];
type Dataset = Schema["SyncDatasetView"];
type PairRequest = Schema["PairSyncDevice"];

const base = "/tavern-sync";
const queryKey = ["tavern-sync"];
const guide = "https://docs.syncthing.net/intro/getting-started.html";

const en = {
  enable:
    "Enable the optional hub with compose.tavern-sync.yaml to pair your SillyTavern devices.",
  guide: "Syncthing guide",
  hub: "Hub device ID",
  setup: "Set up a device",
  steps: [
    "Run Syncthing on the device with access to your SillyTavern user folder. Copy its device ID and pair it here.",
    "On the device, add the hub ID above as a remote device. Set its address to tcp://<private-hub-host>:22000 (or your configured port).",
    "Accept each shared folder on the device. Use the matching directory under your SillyTavern data/<user> folder and choose Send & Receive. Back up existing content before pairing.",
  ],
  pair: "Pair device",
  name: "Device name",
  id: "Syncthing device ID",
  devices: "Paired devices",
  noDevices: "Pair your first SillyTavern device to start syncing.",
  pause: "Pause",
  resume: "Resume",
  unpair: "Unpair",
  confirm: (name: string) =>
    `Unpair ${name}? Its existing local files will be kept.`,
  select: "Select the folders to share with this device",
  selectError: "Select at least one folder to pair the device.",
  datasets: "Sync folders",
  directory: "Directory under data/<user>",
  folderId: "Folder ID",
  pending: "Items pending on hub",
  errors: "Hub pull errors",
  rescan: "Rescan",
  state: {
    unshared: "Not set up",
    idle: "Idle",
    scanning: "Scanning",
    syncing: "Syncing",
    "sync-preparing": "Preparing",
    "scan-waiting": "Waiting to scan",
    "sync-waiting": "Waiting to sync",
    cleaning: "Cleaning",
    paused: "Paused",
    error: "Error",
    unknown: "Unknown",
  },
};

const zh: typeof en = {
  enable:
    "通过 compose.tavern-sync.yaml 启用中枢后，即可配对 SillyTavern 设备。",
  guide: "Syncthing 指南",
  hub: "中枢设备 ID",
  setup: "配置新设备",
  steps: [
    "在设备上运行能够访问酒馆用户目录的 Syncthing，复制该设备的 ID，在此处配对。",
    "在设备端添加上述中枢 ID，将地址设为 tcp://<中枢私网主机>:22000，或使用你配置的端口。",
    "在设备端逐个接受共享文件夹，路径选择酒馆 data/<用户> 下的对应目录，类型选双向同步。首次配对前请备份已有数据。",
  ],
  pair: "配对设备",
  name: "设备名称",
  id: "Syncthing 设备 ID",
  devices: "已配对设备",
  noDevices: "配对第一台 SillyTavern 设备以开始同步。",
  pause: "暂停",
  resume: "恢复",
  unpair: "解除配对",
  confirm: (name) => `解除 ${name} 的配对？设备上的现有文件会保留。`,
  select: "选择向此设备共享的目录",
  selectError: "请至少选择一个目录。",
  datasets: "同步目录",
  directory: "data/<用户> 下的目录",
  folderId: "文件夹 ID",
  pending: "中枢待同步项",
  errors: "中枢接收错误",
  rescan: "重新扫描",
  state: {
    unshared: "未配置",
    idle: "空闲",
    scanning: "扫描中",
    syncing: "同步中",
    "sync-preparing": "准备同步",
    "scan-waiting": "等待扫描",
    "sync-waiting": "等待同步",
    cleaning: "清理中",
    paused: "已暂停",
    error: "错误",
    unknown: "未知",
  },
};

type SyncAction =
  | { type: "pair"; body: PairRequest }
  | { type: "pause"; device: Device }
  | { type: "unpair"; device: Device }
  | { type: "scan"; dataset: Dataset };

function changeSync(action: SyncAction) {
  switch (action.type) {
    case "pair":
      return api<void>(`${base}/devices`, {
        method: "POST",
        body: action.body,
      });
    case "pause":
      return api<void>(`${base}/devices/${action.device.id}`, {
        method: "PUT",
        body: { paused: !action.device.paused },
      });
    case "unpair":
      return api<void>(`${base}/devices/${action.device.id}`, {
        method: "DELETE",
      });
    case "scan":
      return api<void>(`${base}/datasets/${action.dataset.id}/scan`, {
        method: "POST",
      });
  }
}

export function TavernSyncConsole() {
  const text = useLanguage() === "zh-CN" ? zh : en;
  const [selectionError, setSelectionError] = useState(false);
  const cache = useQueryClient();
  const overview = useQuery({
    queryKey,
    queryFn: ({ signal }) => api<Overview>(base, { signal }),
    refetchInterval: (query) =>
      query.state.data?.configured === false ? false : 10000,
  });
  const change = useMutation({
    mutationFn: changeSync,
    onSettled: () => cache.invalidateQueries({ queryKey }),
  });
  const info = overview.data;

  function pair(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const datasets = (info?.datasets ?? []).filter((dataset) =>
      fields.has(dataset.id),
    );
    if (datasets.length === 0) {
      setSelectionError(true);
      return;
    }
    change.mutate(
      {
        type: "pair",
        body: {
          name: String(fields.get("name")).trim(),
          device_id: String(fields.get("device_id")).trim().toUpperCase(),
          datasets: datasets.map((dataset) => dataset.id),
        },
      },
      { onSuccess: () => form.reset() },
    );
  }

  return (
    <section className="stack" aria-label={t("tavernSync")}>
      <div className="actions-row">
        <a
          className="button compact"
          href={guide}
          target="_blank"
          rel="noreferrer"
        >
          {text.guide}
        </a>
        <button
          type="button"
          className="button compact"
          disabled={overview.isFetching}
          onClick={() => void overview.refetch()}
        >
          {t("refresh")}
        </button>
      </div>
      {overview.isPending && <p role="status">{t("fetching")}</p>}
      {overview.isError && <ErrorBanner error={overview.error} />}
      {change.isError && <ErrorBanner error={change.error} />}
      {info && !info.configured && (
        <section className="panel editor">
          <p className="muted">{text.enable}</p>
        </section>
      )}
      {info?.configured && (
        <>
          <section className="panel editor">
            <p>
              <strong>{text.hub}:</strong>{" "}
              <code className="sync-device-id">{info.hub_id}</code>
            </p>
            <details className="lms-preset-details">
              <summary>{text.setup}</summary>
              <ol
                style={{
                  paddingLeft: "1.25rem",
                  display: "grid",
                  gap: "0.35rem",
                  fontSize: "0.84rem",
                }}
              >
                {text.steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </details>
          </section>

          <form className="form-grid" style={{ margin: 0 }} onSubmit={pair}>
            <h3>{text.pair}</h3>
            <label>
              {text.name}
              <input name="name" required maxLength={80} />
            </label>
            <label>
              {text.id}
              <input
                name="device_id"
                required
                maxLength={63}
                autoCapitalize="characters"
                spellCheck={false}
              />
            </label>
            <fieldset className="sync-dataset-options">
              <legend>{text.select}</legend>
              {info.datasets.map((dataset) => (
                <label key={dataset.id} className="checkbox-row">
                  <input
                    type="checkbox"
                    name={dataset.id}
                    defaultChecked
                    onChange={() => setSelectionError(false)}
                  />
                  {dataset.directory}
                </label>
              ))}
              {selectionError && (
                <p className="error-banner" role="alert">
                  {text.selectError}
                </p>
              )}
            </fieldset>
            <div className="actions-row">
              <button
                type="submit"
                className="button primary"
                disabled={change.isPending || overview.isError}
              >
                {text.pair}
              </button>
            </div>
          </form>

          <section className="panel editor">
            <div className="panel-head">
              <h2>{text.devices}</h2>
            </div>
            {info.devices.length === 0 && (
              <p className="muted">{text.noDevices}</p>
            )}
            {info.devices.length > 0 && (
              <ul className="sync-devices">
                {info.devices.map((device) => (
                  <li key={device.id}>
                    <div>
                      <strong>{device.name}</strong>{" "}
                      <Badge
                        tone={
                          device.connected && !device.paused ? "good" : "muted"
                        }
                      >
                        {t(
                          device.paused
                            ? "paused"
                            : device.connected
                              ? "online"
                              : "offline",
                        )}
                      </Badge>
                    </div>
                    <code className="sync-device-id">{device.id}</code>
                    <small className="muted">
                      {info.datasets
                        .filter((dataset) =>
                          device.datasets.includes(dataset.id),
                        )
                        .map((dataset) => dataset.directory)
                        .join(", ")}
                    </small>
                    <div className="actions-row">
                      <button
                        type="button"
                        className="button compact"
                        disabled={change.isPending || overview.isError}
                        onClick={() => change.mutate({ type: "pause", device })}
                      >
                        {device.paused ? text.resume : text.pause}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        disabled={change.isPending || overview.isError}
                        onClick={() => {
                          if (window.confirm(text.confirm(device.name)))
                            change.mutate({ type: "unpair", device });
                        }}
                      >
                        {text.unpair}
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel editor">
            <div className="panel-head">
              <h2>{text.datasets}</h2>
            </div>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>{text.directory}</th>
                    <th>{text.folderId}</th>
                    <th>{t("status")}</th>
                    <th>{text.pending}</th>
                    <th>{text.errors}</th>
                    <th>{t("actions")}</th>
                  </tr>
                </thead>
                <tbody>
                  {info.datasets.map((dataset) => {
                    const state = dataset.state ?? "unshared";
                    const label = Object.hasOwn(text.state, state)
                      ? text.state[state as keyof typeof text.state]
                      : text.state.unknown;
                    return (
                      <tr key={dataset.id}>
                        <td>{dataset.directory}</td>
                        <td>
                          <code>{dataset.id}</code>
                        </td>
                        <td>{label}</td>
                        <td>{dataset.pending_items ?? "—"}</td>
                        <td>{dataset.pull_errors ?? "—"}</td>
                        <td>
                          {dataset.state && state !== "paused" && (
                            <button
                              type="button"
                              className="button compact"
                              disabled={change.isPending || overview.isError}
                              aria-label={`${text.rescan} ${dataset.directory}`}
                              onClick={() =>
                                change.mutate({ type: "scan", dataset })
                              }
                            >
                              {text.rescan}
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </section>
  );
}
