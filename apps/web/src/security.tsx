import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schemas = components["schemas"];
type UserView = Schemas["UserView"];
type SessionView = Schemas["SessionView"];
type MfaStatus = Schemas["MfaStatusView"];
type MfaSetup = Schemas["MfaSetupView"];
type RoleName = UserView["role"];

const en = {
  mfaTitle: "Two-factor authentication (TOTP MFA)",
  mfaHint:
    "Protect your Nexus sign-in with an RFC 6238 authenticator app and single-use recovery codes.",
  mfaEnabled: "MFA enabled",
  mfaDisabled: "MFA not enabled",
  mfaPending: "Setup pending verification",
  mfaRecoveryLeft: "Recovery codes remaining",
  mfaVaultRequired:
    "Configure the Nexus encryption key before enabling TOTP MFA.",
  mfaSetupBtn: "Set up authenticator",
  mfaSecret: "Secret key (Base32)",
  mfaUri: "Provisioning URI",
  mfaRecoveryTitle: "One-time recovery codes (store safely — shown once)",
  mfaVerifyLabel: "6-digit authenticator code",
  mfaEnableBtn: "Verify & enable MFA",
  mfaDisableTitle: "Disable two-factor authentication",
  mfaDisableBtn: "Disable MFA",
  passwordTitle: "Change password",
  passwordHint:
    "Use at least 12 characters. Changing your password revokes all other active sessions.",
  currentPassword: "Current password",
  newPassword: "New password",
  passwordUpdated: "Password updated and other sessions revoked.",
  changePasswordBtn: "Update password",
  sessionsTitle: "Active sessions",
  sessionsHint:
    "Inspect live sign-in sessions and force-revoke compromised or stale browsers.",
  currentSession: "Current",
  user: "User",
  role: "Role",
  client: "Client / IP",
  lastSeen: "Last active",
  expires: "Expires",
  revokeSession: "Revoke",
  noSessions: "No active sessions.",
  usersTitle: "Local user accounts",
  usersHint:
    "Create and govern local Nexus accounts, assign RBAC roles, disable access, or reset MFA.",
  addUser: "Create user",
  username: "Username",
  initialPassword: "Password (min 12 chars)",
  status: "Status",
  mfaCol: "MFA",
  sessionsCol: "Sessions",
  actions: "Actions",
  active: "Active",
  disabled: "Disabled",
  oidc: "OIDC",
  enableUser: "Enable",
  disableUser: "Disable",
  resetMfa: "Reset MFA",
};

const zh: Record<keyof typeof en, string> = {
  mfaTitle: "双因素认证（TOTP MFA）",
  mfaHint: "使用标准 RFC 6238 身份验证器应用与一次性恢复码保护 Nexus 登录。",
  mfaEnabled: "已启用 MFA",
  mfaDisabled: "未启用 MFA",
  mfaPending: "等待验证激活",
  mfaRecoveryLeft: "剩余恢复码",
  mfaVaultRequired: "启用 TOTP MFA 前请先配置 Nexus 加密密钥。",
  mfaSetupBtn: "配置身份验证器",
  mfaSecret: "密钥（Base32）",
  mfaUri: "配置 URI（otpauth）",
  mfaRecoveryTitle: "一次性恢复码（仅展示一次，请妥善保存）",
  mfaVerifyLabel: "6 位动态验证码",
  mfaEnableBtn: "验证并启用 MFA",
  mfaDisableTitle: "停用双因素认证",
  mfaDisableBtn: "停用 MFA",
  passwordTitle: "修改登录密码",
  passwordHint: "新密码至少 12 位；修改密码后会自动吊销其他活跃会话。",
  currentPassword: "当前密码",
  newPassword: "新密码",
  passwordUpdated: "密码已更新，其他活跃会话已自动吊销。",
  changePasswordBtn: "更新密码",
  sessionsTitle: "活跃会话治理",
  sessionsHint: "查看当前有效登录会话，并随时强制吊销异常或闲置设备。",
  currentSession: "当前会话",
  user: "用户",
  role: "角色",
  client: "客户端 / IP",
  lastSeen: "最近活跃",
  expires: "过期时间",
  revokeSession: "强制下线",
  noSessions: "暂无活跃会话。",
  usersTitle: "本地用户管理",
  usersHint:
    "创建并治理本地账户、调整 RBAC 角色、启停账户或为失联账户重置 MFA。",
  addUser: "创建用户",
  username: "用户名",
  initialPassword: "初始密码（至少 12 位）",
  status: "状态",
  mfaCol: "MFA",
  sessionsCol: "会话数",
  actions: "操作",
  active: "正常",
  disabled: "已停用",
  oidc: "OIDC",
  enableUser: "启用",
  disableUser: "停用",
  resetMfa: "重置 MFA",
};

function s(key: keyof typeof en): string {
  return (language === "zh-CN" ? zh : en)[key];
}

const ROLES: RoleName[] = ["administrator", "operator", "developer", "viewer"];

export function SecurityConsole({ administrator }: { administrator: boolean }) {
  const client = useQueryClient();
  const [setupData, setSetupData] = useState<MfaSetup | null>(null);
  const [verifyCode, setVerifyCode] = useState("");
  const [disablePw, setDisablePw] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [pwSaved, setPwSaved] = useState(false);

  const [newUsername, setNewUsername] = useState("");
  const [newUserPw, setNewUserPw] = useState("");
  const [newUserRole, setNewUserRole] = useState<RoleName>("operator");

  const mfa = useQuery({
    queryKey: ["mfa-status"],
    queryFn: ({ signal }) => api<MfaStatus>("/auth/mfa", { signal }),
  });

  const sessions = useQuery({
    queryKey: ["sessions"],
    queryFn: ({ signal }) => api<SessionView[]>("/sessions", { signal }),
  });

  const users = useQuery({
    queryKey: ["users"],
    queryFn: ({ signal }) => api<UserView[]>("/users", { signal }),
    enabled: administrator,
  });

  const startMfa = useMutation({
    mutationFn: () => api<MfaSetup>("/auth/mfa/setup", { method: "POST" }),
    onSuccess: (data) => {
      setSetupData(data);
      setVerifyCode("");
      void client.invalidateQueries({ queryKey: ["mfa-status"] });
    },
  });

  const enableMfa = useMutation({
    mutationFn: (code: string) =>
      api<MfaStatus>("/auth/mfa/enable", { method: "POST", body: { code } }),
    onSuccess: () => {
      setSetupData(null);
      setVerifyCode("");
      void client.invalidateQueries({ queryKey: ["mfa-status"] });
      void client.invalidateQueries({ queryKey: ["users"] });
    },
  });

  const disableMfa = useMutation({
    mutationFn: (body: { password: string; code: string }) =>
      api<void>("/auth/mfa/disable", { method: "POST", body }),
    onSuccess: () => {
      setDisablePw("");
      setDisableCode("");
      void client.invalidateQueries({ queryKey: ["mfa-status"] });
      void client.invalidateQueries({ queryKey: ["users"] });
    },
  });

  const changePassword = useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      api<void>("/auth/password", { method: "POST", body }),
    onSuccess: () => {
      setCurrentPw("");
      setNewPw("");
      setPwSaved(true);
      void client.invalidateQueries({ queryKey: ["sessions"] });
    },
  });

  const revokeSession = useMutation({
    mutationFn: (id: string) =>
      api<void>("/sessions/" + encodeURIComponent(id), { method: "DELETE" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["sessions"] });
      void client.invalidateQueries({ queryKey: ["users"] });
    },
  });

  const createUser = useMutation({
    mutationFn: (body: {
      username: string;
      password: string;
      role: RoleName;
    }) => api<UserView>("/users", { method: "POST", body }),
    onSuccess: () => {
      setNewUsername("");
      setNewUserPw("");
      void client.invalidateQueries({ queryKey: ["users"] });
    },
  });

  const updateUser = useMutation({
    mutationFn: ({
      id,
      body,
    }: {
      id: number;
      body: { role?: RoleName; disabled?: boolean };
    }) => api<UserView>("/users/" + id, { method: "PUT", body }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["users"] });
      void client.invalidateQueries({ queryKey: ["sessions"] });
    },
  });

  const resetUserMfa = useMutation({
    mutationFn: (id: number) =>
      api<void>("/users/" + id + "/reset-mfa", { method: "POST" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["users"] });
      void client.invalidateQueries({ queryKey: ["mfa-status"] });
    },
  });

  function submitPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPwSaved(false);
    changePassword.mutate({
      current_password: currentPw,
      new_password: newPw,
    });
  }

  function submitNewUser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    createUser.mutate({
      username: newUsername,
      password: newUserPw,
      role: newUserRole,
    });
  }

  return (
    <div className="stack">
      <section className="panel editor" aria-labelledby="mfa-section-title">
        <div className="panel-head">
          <div>
            <h2 id="mfa-section-title">{s("mfaTitle")}</h2>
            <p className="muted panel-subtitle">{s("mfaHint")}</p>
          </div>
          {mfa.data && (
            <Badge
              tone={
                mfa.data.enabled ? "good" : mfa.data.pending ? "warn" : "muted"
              }
            >
              {mfa.data.enabled
                ? s("mfaEnabled")
                : mfa.data.pending
                  ? s("mfaPending")
                  : s("mfaDisabled")}
            </Badge>
          )}
        </div>
        {mfa.isError && <ErrorBanner error={mfa.error} />}
        {mfa.data && !mfa.data.vault_enabled && (
          <p className="muted">{s("mfaVaultRequired")}</p>
        )}
        {mfa.data && mfa.data.enabled && (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            <p className="muted">
              {s("mfaRecoveryLeft")}:{" "}
              <strong>{mfa.data.recovery_remaining}</strong>
              {mfa.data.enabled_at && (
                <>
                  {" "}
                  · <Timestamp value={mfa.data.enabled_at} />
                </>
              )}
            </p>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                disableMfa.mutate({ password: disablePw, code: disableCode });
              }}
            >
              <h3>{s("mfaDisableTitle")}</h3>
              <div className="fields">
                <label>
                  {s("currentPassword")}
                  <input
                    type="password"
                    value={disablePw}
                    onChange={(event) => setDisablePw(event.target.value)}
                    required
                  />
                </label>
                <label>
                  {s("mfaVerifyLabel")}
                  <input
                    value={disableCode}
                    onChange={(event) => setDisableCode(event.target.value)}
                    placeholder="123456"
                    required
                  />
                </label>
              </div>
              {disableMfa.isError && <ErrorBanner error={disableMfa.error} />}
              <div className="button-row">
                <button
                  type="submit"
                  className="button"
                  disabled={disableMfa.isPending}
                >
                  {s("mfaDisableBtn")}
                </button>
              </div>
            </form>
          </div>
        )}
        {mfa.data && !mfa.data.enabled && (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            {startMfa.isError && <ErrorBanner error={startMfa.error} />}
            <div>
              <button
                type="button"
                className="button primary"
                disabled={!mfa.data.vault_enabled || startMfa.isPending}
                onClick={() => startMfa.mutate()}
              >
                {s("mfaSetupBtn")}
              </button>
            </div>
            {setupData && (
              <div
                className="panel editor"
                style={{ display: "grid", gap: "0.75rem" }}
              >
                <div>
                  <strong>{s("mfaSecret")}: </strong>
                  <code data-testid="totp-secret">{setupData.secret}</code>
                </div>
                <div>
                  <strong>{s("mfaUri")}: </strong>
                  <code style={{ wordBreak: "break-all" }}>
                    {setupData.otpauth_uri}
                  </code>
                </div>
                <div>
                  <strong>{s("mfaRecoveryTitle")}</strong>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns:
                        "repeat(auto-fill, minmax(120px, 1fr))",
                      gap: "0.4rem",
                      marginTop: "0.4rem",
                    }}
                  >
                    {setupData.recovery_codes.map((code) => (
                      <code key={code}>{code}</code>
                    ))}
                  </div>
                </div>
                <form
                  onSubmit={(event) => {
                    event.preventDefault();
                    enableMfa.mutate(verifyCode);
                  }}
                >
                  <label>
                    {s("mfaVerifyLabel")}
                    <input
                      value={verifyCode}
                      onChange={(event) => setVerifyCode(event.target.value)}
                      placeholder="123456"
                      maxLength={32}
                      required
                    />
                  </label>
                  {enableMfa.isError && <ErrorBanner error={enableMfa.error} />}
                  <button
                    type="submit"
                    className="button primary"
                    style={{ marginTop: "0.5rem" }}
                    disabled={enableMfa.isPending}
                  >
                    {s("mfaEnableBtn")}
                  </button>
                </form>
              </div>
            )}
          </div>
        )}
      </section>

      <section className="panel editor" aria-labelledby="pw-section-title">
        <h2 id="pw-section-title">{s("passwordTitle")}</h2>
        <p className="muted panel-subtitle">{s("passwordHint")}</p>
        <form className="panel-form" onSubmit={submitPassword}>
          <div className="fields">
            <label>
              {s("currentPassword")}
              <input
                type="password"
                value={currentPw}
                onChange={(event) => setCurrentPw(event.target.value)}
                required
              />
            </label>
            <label>
              {s("newPassword")}
              <input
                type="password"
                minLength={12}
                value={newPw}
                onChange={(event) => setNewPw(event.target.value)}
                required
              />
            </label>
          </div>
          {changePassword.isError && (
            <ErrorBanner error={changePassword.error} />
          )}
          {pwSaved && (
            <p role="status" className="appearance-notice">
              {s("passwordUpdated")}
            </p>
          )}
          <div className="button-row">
            <button
              type="submit"
              className="button"
              disabled={changePassword.isPending}
            >
              {s("changePasswordBtn")}
            </button>
          </div>
        </form>
      </section>

      <section
        className="panel editor"
        aria-labelledby="sessions-section-title"
      >
        <h2 id="sessions-section-title">{s("sessionsTitle")}</h2>
        <p className="muted panel-subtitle">{s("sessionsHint")}</p>
        {sessions.isError && <ErrorBanner error={sessions.error} />}
        {revokeSession.isError && <ErrorBanner error={revokeSession.error} />}
        {sessions.data && sessions.data.length === 0 && (
          <p className="empty">{s("noSessions")}</p>
        )}
        {sessions.data && sessions.data.length > 0 && (
          <div className="table-scroll" style={{ marginTop: "0.85rem" }}>
            <table>
              <thead>
                <tr>
                  <th>{s("user")}</th>
                  <th>{s("role")}</th>
                  <th>{s("client")}</th>
                  <th>{s("lastSeen")}</th>
                  <th>{s("expires")}</th>
                  <th>{s("actions")}</th>
                </tr>
              </thead>
              <tbody>
                {sessions.data.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <strong>{item.username}</strong>{" "}
                      {item.current && (
                        <Badge tone="good">{s("currentSession")}</Badge>
                      )}
                    </td>
                    <td>{t(item.role)}</td>
                    <td
                      className="mono"
                      style={{ maxWidth: "28rem", overflowWrap: "anywhere" }}
                    >
                      {[item.client_ip, item.user_agent]
                        .filter(Boolean)
                        .join(" · ") || "—"}
                    </td>
                    <td>
                      {item.last_seen_at ? (
                        <Timestamp value={item.last_seen_at} />
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <Timestamp value={item.expires_at} />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="button compact"
                        disabled={revokeSession.isPending}
                        onClick={() => revokeSession.mutate(item.id)}
                      >
                        {s("revokeSession")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {administrator && (
        <section className="panel editor" aria-labelledby="users-section-title">
          <h2 id="users-section-title">{s("usersTitle")}</h2>
          <p className="muted panel-subtitle">{s("usersHint")}</p>
          <form
            className="panel-form"
            onSubmit={submitNewUser}
            style={{ marginBottom: "1rem" }}
          >
            <div className="fields">
              <label>
                {s("username")}
                <input
                  value={newUsername}
                  onChange={(event) => setNewUsername(event.target.value)}
                  maxLength={64}
                  required
                />
              </label>
              <label>
                {s("initialPassword")}
                <input
                  type="password"
                  minLength={12}
                  value={newUserPw}
                  onChange={(event) => setNewUserPw(event.target.value)}
                  required
                />
              </label>
              <label>
                {s("role")}
                <select
                  value={newUserRole}
                  onChange={(event) =>
                    setNewUserRole(event.target.value as RoleName)
                  }
                >
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {t(r)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {createUser.isError && <ErrorBanner error={createUser.error} />}
            <div className="button-row">
              <button
                type="submit"
                className="button primary"
                disabled={createUser.isPending}
              >
                {s("addUser")}
              </button>
            </div>
          </form>
          {users.isError && <ErrorBanner error={users.error} />}
          {updateUser.isError && <ErrorBanner error={updateUser.error} />}
          {resetUserMfa.isError && <ErrorBanner error={resetUserMfa.error} />}
          {users.data && (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>{s("username")}</th>
                    <th>{s("role")}</th>
                    <th>{s("status")}</th>
                    <th>{s("mfaCol")}</th>
                    <th>{s("sessionsCol")}</th>
                    <th>{s("actions")}</th>
                  </tr>
                </thead>
                <tbody>
                  {users.data.map((u) => (
                    <tr key={u.id}>
                      <td>
                        <strong>{u.username}</strong>{" "}
                        {u.oidc_linked && (
                          <Badge tone="muted">{s("oidc")}</Badge>
                        )}
                      </td>
                      <td>
                        <select
                          aria-label={s("role") + " " + u.username}
                          value={u.role}
                          onChange={(event) =>
                            updateUser.mutate({
                              id: u.id,
                              body: { role: event.target.value as RoleName },
                            })
                          }
                        >
                          {ROLES.map((r) => (
                            <option key={r} value={r}>
                              {t(r)}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <Badge tone={u.disabled ? "bad" : "good"}>
                          {u.disabled ? s("disabled") : s("active")}
                        </Badge>
                      </td>
                      <td>
                        <Badge tone={u.mfa_enabled ? "good" : "muted"}>
                          {u.mfa_enabled ? s("mfaEnabled") : s("mfaDisabled")}
                        </Badge>
                      </td>
                      <td>{u.active_sessions}</td>
                      <td>
                        <div className="actions-cell">
                          <button
                            type="button"
                            className="button compact"
                            disabled={updateUser.isPending}
                            onClick={() =>
                              updateUser.mutate({
                                id: u.id,
                                body: { disabled: !u.disabled },
                              })
                            }
                          >
                            {u.disabled ? s("enableUser") : s("disableUser")}
                          </button>
                          {u.mfa_enabled && (
                            <button
                              type="button"
                              className="button compact"
                              disabled={resetUserMfa.isPending}
                              onClick={() => resetUserMfa.mutate(u.id)}
                            >
                              {s("resetMfa")}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
