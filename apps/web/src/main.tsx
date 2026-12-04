import {
  QueryCache,
  QueryClient,
  QueryClientProvider,
  useMutation,
  useQuery,
} from "@tanstack/react-query";
import { StrictMode } from "react";
import type { FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, ApiError, getAccount } from "./api";
import type { Account } from "./api";
import { Badge, Brand, ErrorBanner, Timestamp } from "./common";
import { t, useLanguage, useTheme } from "./copy";
import { Dashboard } from "./dashboard";
import { fetchHealth } from "./health";
import "./styles.css";

const accountKey = ["account"];

const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
  queryCache: new QueryCache({
    onError: (error) => {
      if (error instanceof ApiError && error.status === 401) clearAccount();
    },
  }),
});

function clearAccount() {
  void client.cancelQueries({ queryKey: accountKey }, { revert: false });
  client.setQueryData(accountKey, null);
  client.removeQueries({
    predicate: (query) =>
      query.queryKey[0] !== "account" && query.queryKey[0] !== "health",
  });
}

function HealthStrip() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => fetchHealth(signal),
  });
  const state = health.isFetching
    ? "checking"
    : health.isSuccess
      ? "operational"
      : "unavailable";
  const checkedAt = Math.max(health.dataUpdatedAt, health.errorUpdatedAt);
  return (
    <div className="health-strip">
      <div role="status">
        <Badge
          tone={
            state === "operational"
              ? "good"
              : state === "unavailable"
                ? "bad"
                : "muted"
          }
        >
          {t(state)}
        </Badge>
        {checkedAt > 0 && (
          <p className="muted">
            {t("lastChecked")}{" "}
            <Timestamp value={new Date(checkedAt).toISOString()} />
          </p>
        )}
      </div>
      <button
        type="button"
        className="button compact"
        disabled={health.isFetching}
        onClick={() => void health.refetch()}
      >
        {t("refresh")}
      </button>
    </div>
  );
}

function Login({
  pending,
  accountError,
}: {
  pending: boolean;
  accountError: unknown;
}) {
  const signIn = useMutation({
    mutationFn: (body: { username: string; password: string }) =>
      api<Account>("/auth/login", { method: "POST", body }),
    onSuccess: async (account) => {
      await client.cancelQueries({ queryKey: accountKey });
      client.setQueryData(accountKey, account);
    },
    gcTime: 0,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    signIn.mutate({
      username: String(data.get("username")),
      password: String(data.get("password")),
    });
    const password = form.elements.namedItem("password");
    if (password instanceof HTMLInputElement) password.value = "";
  }

  return (
    <main className="login">
      <section className="login-card" aria-labelledby="login-title">
        <Brand />
        <h1 id="login-title">{t("controlPlane")}</h1>
        <form onSubmit={submit}>
          <label>
            {t("username")}
            <input
              name="username"
              autoComplete="username"
              maxLength={64}
              required
            />
          </label>
          <label>
            {t("password")}
            <input
              name="password"
              type="password"
              autoComplete="current-password"
              maxLength={256}
              required
            />
          </label>
          {accountError != null && <ErrorBanner error={accountError} />}
          {signIn.isError && <ErrorBanner error={signIn.error} />}
          <button
            type="submit"
            className="button primary"
            disabled={pending || signIn.isPending}
          >
            {t(signIn.isPending ? "fetching" : "signIn")}
          </button>
        </form>
        <HealthStrip />
      </section>
    </main>
  );
}

function App() {
  useLanguage();
  useTheme();
  const account = useQuery({
    queryKey: accountKey,
    queryFn: ({ signal }) => getAccount(signal),
    refetchInterval: 30000,
  });
  const signOut = useMutation({
    mutationFn: () => api<void>("/auth/logout", { method: "POST" }),
    onSuccess: clearAccount,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 401) clearAccount();
    },
  });
  return account.data ? (
    <Dashboard
      account={account.data}
      onSignOut={() => signOut.mutate()}
      signingOut={signOut.isPending}
      signOutError={signOut.error}
    />
  ) : (
    <Login pending={account.isPending} accountError={account.error} />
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
