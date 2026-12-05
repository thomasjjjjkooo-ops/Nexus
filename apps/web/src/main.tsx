import {
  QueryCache,
  QueryClient,
  QueryClientProvider,
  useMutation,
  useQuery,
} from "@tanstack/react-query";
import { StrictMode, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, ApiError, getAccount } from "./api";
import type { Account } from "./api";
import { Badge, Brand, ErrorBanner, Timestamp } from "./common";
import { t, useLanguage, useTheme } from "./copy";
import { mountSavedCustomCss } from "./customCss";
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

function clearPrivateQueries() {
  client.removeQueries({
    predicate: (query) =>
      !["account", "health", "auth-methods"].includes(
        String(query.queryKey[0]),
      ),
  });
}

function clearAccount() {
  void client.cancelQueries({ queryKey: accountKey }, { revert: false });
  clearPrivateQueries();
  client.setQueryData(accountKey, null);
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
  const methods = useQuery({
    queryKey: ["auth-methods"],
    queryFn: ({ signal }) =>
      api<{ enabled: boolean }>("/auth/methods", { signal }),
  });
  const [oidcFailed] = useState(
    () => new URLSearchParams(window.location.search).get("oidc") === "failed",
  );
  useEffect(() => {
    if (oidcFailed)
      window.history.replaceState(null, "", window.location.pathname);
  }, [oidcFailed]);
  const [mfaStep, setMfaStep] = useState(false);
  const [mfaCode, setMfaCode] = useState("");
  const [savedCreds, setSavedCreds] = useState<{
    username: string;
    password: string;
  } | null>(null);
  const signIn = useMutation({
    mutationFn: (body: {
      username: string;
      password: string;
      totp_code?: string;
    }) => api<Account>("/auth/login", { method: "POST", body }),
    onSuccess: async (account) => {
      setMfaStep(false);
      setMfaCode("");
      setSavedCreds(null);
      await client.cancelQueries({ queryKey: accountKey });
      client.setQueryData(accountKey, account);
    },
    onError: (error, variables) => {
      if (
        error instanceof ApiError &&
        (error.code === "mfa_required" || error.code === "invalid_mfa_code")
      ) {
        setMfaStep(true);
        setSavedCreds({
          username: variables.username,
          password: variables.password,
        });
      }
    },
    gcTime: 0,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const username = String(data.get("username") || savedCreds?.username || "");
    const rawPassword = String(data.get("password") || "");
    const password = rawPassword || savedCreds?.password || "";
    const code = mfaStep ? mfaCode.trim() : "";
    signIn.mutate(
      code ? { username, password, totp_code: code } : { username, password },
    );
    const passwordInput = form.elements.namedItem("password");
    if (passwordInput instanceof HTMLInputElement) passwordInput.value = "";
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
              defaultValue={savedCreds?.username ?? ""}
              required={!mfaStep}
            />
          </label>
          <label>
            {t("password")}
            <input
              name="password"
              type="password"
              autoComplete="current-password"
              maxLength={256}
              required={!mfaStep}
            />
          </label>
          {mfaStep && (
            <label>
              {t("mfaCode")}
              <input
                name="totp_code"
                autoComplete="one-time-code"
                value={mfaCode}
                onChange={(event) => setMfaCode(event.target.value)}
                maxLength={32}
                autoFocus
                required
              />
            </label>
          )}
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
        {methods.data?.enabled && (
          <a className="button" href="/api/v1/auth/oidc/start">
            {t("oidcSignIn")}
          </a>
        )}
        {oidcFailed && <p role="alert">{t("oidcFailed")}</p>}
        <HealthStrip />
      </section>
    </main>
  );
}

function App() {
  useLanguage();
  useTheme();
  useEffect(() => {
    mountSavedCustomCss();
  }, []);
  const account = useQuery({
    queryKey: accountKey,
    queryFn: async ({ signal }) => {
      const next = await getAccount(signal);
      const previous = client.getQueryData<Account | null>(accountKey);
      if (
        previous &&
        (previous.username !== next?.username || previous.role !== next?.role)
      ) {
        clearPrivateQueries();
      }
      return next;
    },
    refetchInterval: 30000,
    refetchOnWindowFocus: true,
  });
  const signOut = useMutation({
    mutationFn: () => api<void>("/auth/logout", { method: "POST" }),
    onSuccess: clearAccount,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 401) clearAccount();
    },
  });
  const currentIdentity = account.data
    ? account.data.username + ":" + account.data.role
    : null;
  return account.data ? (
    <Dashboard
      key={currentIdentity}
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
