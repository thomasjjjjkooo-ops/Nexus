import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { fetchHealth } from "./health";
import "./styles.css";

const language = navigator.language.toLowerCase().startsWith("zh")
  ? "zh-CN"
  : "en";
document.documentElement.lang = language;

const copy = {
  en: {
    title: "Control plane",
    checking: "Checking status",
    ready: "Operational",
    unavailable: "Unavailable",
    readyDetail: "The API is reachable and the database is ready.",
    unavailableDetail:
      "Nexus could not confirm that the API and database are ready.",
    refresh: "Refresh status",
    checked: "Last checked",
  },
  "zh-CN": {
    title: "控制平面",
    checking: "正在检查状态",
    ready: "运行正常",
    unavailable: "暂不可用",
    readyDetail: "API 可以访问，数据库已就绪。",
    unavailableDetail: "Nexus 暂时无法确认 API 和数据库是否就绪。",
    refresh: "刷新状态",
    checked: "最近检查",
  },
}[language];

const dateFormat = new Intl.DateTimeFormat(language, {
  dateStyle: "medium",
  timeStyle: "medium",
});
const client = new QueryClient();

function App() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => fetchHealth(signal),
    retry: false,
  });
  const state = health.isFetching
    ? "checking"
    : health.isSuccess
      ? "ready"
      : "unavailable";
  const checkedAt = Math.max(health.dataUpdatedAt, health.errorUpdatedAt);

  return (
    <>
      <header className="masthead">
        <div className="shell brand">Nexus</div>
      </header>
      <main className="shell pt-12 sm:pt-20">
        <h1 className="mb-7 text-3xl font-semibold tracking-tight sm:text-4xl">
          {copy.title}
        </h1>
        <section className="panel">
          <div className="min-w-0" role="status" aria-live="polite">
            <div className="flex items-center gap-3 font-semibold">
              <span
                className="indicator"
                data-state={state}
                aria-hidden="true"
              />
              {copy[state]}
            </div>
            {state !== "checking" && (
              <p className="mt-2 text-sm text-(--muted)">
                {state === "ready" ? copy.readyDetail : copy.unavailableDetail}
              </p>
            )}
            {checkedAt > 0 && (
              <p className="mt-4 text-xs text-(--muted)">
                {copy.checked}{" "}
                <time dateTime={new Date(checkedAt).toISOString()}>
                  {dateFormat.format(checkedAt)}
                </time>
              </p>
            )}
          </div>
          <button
            type="button"
            className="refresh"
            disabled={health.isFetching}
            onClick={() => void health.refetch()}
          >
            {copy.refresh}
          </button>
        </section>
      </main>
    </>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing application root");

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
