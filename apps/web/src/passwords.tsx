import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import type { RegisteredApp } from "./api";
import { ErrorBanner, Timestamp } from "./common";
import { t } from "./copy";

type Schema = components["schemas"];
type Entry = Schema["PasswordEntry"];
const root = "/passwords";
const queryKey = ["passwords"];

function PasswordEditor({
  entry,
  applications,
  onClose,
  onSaved,
}: {
  entry?: Entry;
  applications: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password"));
    const fields = {
      application: String(form.get("application")).trim(),
      username: String(form.get("username")),
    };
    setSaving(true);
    setError(undefined);
    try {
      if (entry) {
        const body: Schema["PasswordUpdate"] = {
          ...fields,
          ...(password && { password }),
        };
        await api<Entry>(root + "/" + entry.id, { method: "PUT", body });
      } else {
        const body: Schema["PasswordInput"] = { ...fields, password };
        await api<Entry>(root, { method: "POST", body });
      }
      onSaved();
    } catch (error) {
      setError(error);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="panel editor" aria-labelledby="password-editor-title">
      <h2 id="password-editor-title">
        {t(entry ? "editPassword" : "addPassword")}
      </h2>
      <form onSubmit={(event) => void submit(event)} autoComplete="off">
        <div className="fields">
          <label>
            {t("passwordApp")}
            <input
              name="application"
              defaultValue={entry?.application}
              list="password-app-names"
              required
              maxLength={100}
            />
          </label>
          <datalist id="password-app-names">
            {applications.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
          <label>
            {t("username")}
            <input
              name="username"
              defaultValue={entry?.username}
              maxLength={160}
            />
          </label>
          <label>
            {t("password")}
            <input
              name="password"
              type="password"
              autoComplete="new-password"
              required={!entry}
              maxLength={4096}
              aria-describedby={entry ? "password-editor-hint" : undefined}
            />
            {entry && (
              <small className="muted" id="password-editor-hint">
                {t("keepPassword")}
              </small>
            )}
          </label>
        </div>
        {Boolean(error) && <ErrorBanner error={error} />}
        <div className="button-row">
          <button className="button primary" type="submit" disabled={saving}>
            {t(saving ? "fetching" : "save")}
          </button>
          <button
            className="button"
            type="button"
            onClick={onClose}
            disabled={saving}
          >
            {t("cancel")}
          </button>
        </div>
      </form>
    </section>
  );
}

export function Passwords({ apps }: { apps: RegisteredApp[] }) {
  const client = useQueryClient();
  const list = useQuery({
    queryKey,
    queryFn: ({ signal }) => api<Schema["PasswordList"]>(root, { signal }),
    gcTime: 0,
  });
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Entry | "new" | null>(null);
  const [visible, setVisible] = useState<{ id: string; value: string } | null>(
    null,
  );
  const [pending, setPending] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<unknown>();
  const [clipboard, setClipboard] = useState<"copied" | "failed" | null>(null);
  const reading = useRef<AbortController | null>(null);

  const hide = useCallback(() => {
    reading.current?.abort();
    reading.current = null;
    setVisible(null);
    setPending(null);
    setClipboard(null);
  }, []);

  useEffect(() => {
    function hideWhenBackgrounded() {
      if (document.hidden) hide();
    }
    document.addEventListener("visibilitychange", hideWhenBackgrounded);
    window.addEventListener("pagehide", hide);
    return () => {
      document.removeEventListener("visibilitychange", hideWhenBackgrounded);
      window.removeEventListener("pagehide", hide);
      reading.current?.abort();
    };
  }, [hide]);

  useEffect(() => {
    if (!visible) return;
    const timeout = window.setTimeout(hide, 30000);
    return () => window.clearTimeout(timeout);
  }, [hide, visible]);

  async function reveal(id: string) {
    hide();
    setError(undefined);
    const controller = new AbortController();
    reading.current = controller;
    setPending(id);
    try {
      const result = await api<Schema["RevealedPassword"]>(
        root + "/" + id + "/reveal",
        {
          method: "POST",
          signal: controller.signal,
        },
      );
      if (!controller.signal.aborted && !document.hidden)
        setVisible({ id, value: result.password });
    } catch (error) {
      if (!controller.signal.aborted) setError(error);
    } finally {
      if (reading.current === controller) {
        reading.current = null;
        setPending(null);
      }
    }
  }

  async function copy() {
    if (!visible) return;
    try {
      await navigator.clipboard.writeText(visible.value);
      setClipboard("copied");
    } catch {
      setClipboard("failed");
    }
  }

  async function remove(entry: Entry) {
    hide();
    if (!window.confirm(t("confirmDeletePassword"))) return;
    setDeleting(true);
    setError(undefined);
    try {
      await api<void>(root + "/" + entry.id, { method: "DELETE" });
      await client.invalidateQueries({ queryKey });
    } catch (error) {
      setError(error);
    } finally {
      setDeleting(false);
    }
  }

  const entries = list.data?.entries ?? [];
  const applications = [
    ...new Set([
      ...apps.map(({ name }) => name),
      ...entries.map(({ application }) => application),
    ]),
  ].sort();
  const filter = search.trim().toLocaleLowerCase();
  const matches = entries.filter((entry) =>
    [entry.application, entry.username].some((value) =>
      value.toLocaleLowerCase().includes(filter),
    ),
  );
  const enabled = list.data?.enabled ?? false;

  return (
    <>
      <section className="panel editor" aria-label={t("passwords")}>
        <p className="muted">{t("passwordManagerHint")}</p>
        <div className="password-toolbar">
          <input
            type="search"
            aria-label={t("searchPasswords")}
            placeholder={t("searchPasswords")}
            value={search}
            onChange={(event) => {
              hide();
              setSearch(event.target.value);
            }}
          />
          <button
            className="button primary"
            type="button"
            disabled={!enabled || editing !== null || deleting}
            onClick={() => {
              hide();
              setEditing("new");
            }}
          >
            {t("addPassword")}
          </button>
        </div>
        {list.isPending && (
          <p role="status" className="muted">
            {t("loading")}
          </p>
        )}
        {list.isError && <ErrorBanner error={list.error} />}
        {list.data && !enabled && (
          <p role="status" className="muted">
            {t("passwordVaultDisabled")}
          </p>
        )}
        {Boolean(error) && <ErrorBanner error={error} />}
        {list.data && matches.length === 0 && (
          <p className="empty">
            {t(entries.length ? "noPasswordMatches" : "noPasswords")}
          </p>
        )}
        {matches.length > 0 && (
          <div className="table-scroll">
            <table className="password-table">
              <thead>
                <tr>
                  <th scope="col">{t("passwordApp")}</th>
                  <th scope="col">{t("username")}</th>
                  <th scope="col">{t("password")}</th>
                  <th scope="col">{t("passwordUpdated")}</th>
                  <th scope="col">{t("actions")}</th>
                </tr>
              </thead>
              <tbody>
                {matches.map((entry) => {
                  const shown = visible?.id === entry.id;
                  return (
                    <tr key={entry.id}>
                      <th scope="row">{entry.application}</th>
                      <td>{entry.username || "—"}</td>
                      <td>
                        {shown ? (
                          <input
                            className="mono password-value"
                            readOnly
                            autoComplete="off"
                            aria-label={t("password")}
                            value={visible.value}
                          />
                        ) : (
                          "••••••••"
                        )}
                        {shown && clipboard && (
                          <small className="muted" role="status">
                            {t(
                              clipboard === "copied"
                                ? "passwordCopied"
                                : "passwordCopyFailed",
                            )}
                          </small>
                        )}
                      </td>
                      <td>
                        <Timestamp value={entry.updated_at} />
                      </td>
                      <td>
                        <div className="row-actions">
                          <button
                            className="small-button"
                            type="button"
                            disabled={
                              !enabled ||
                              deleting ||
                              pending !== null ||
                              editing !== null
                            }
                            onClick={() =>
                              shown ? hide() : void reveal(entry.id)
                            }
                          >
                            {t(
                              shown
                                ? "hidePassword"
                                : pending === entry.id
                                  ? "fetching"
                                  : "revealPassword",
                            )}
                          </button>
                          {shown && (
                            <button
                              className="small-button"
                              type="button"
                              onClick={() => void copy()}
                            >
                              {t("copyPassword")}
                            </button>
                          )}
                          <button
                            className="small-button"
                            type="button"
                            disabled={!enabled || deleting || editing !== null}
                            onClick={() => {
                              hide();
                              setEditing(entry);
                            }}
                          >
                            {t("editPassword")}
                          </button>
                          <button
                            className="small-button muted"
                            type="button"
                            disabled={deleting || editing !== null}
                            onClick={() => void remove(entry)}
                          >
                            {t("deletePassword")}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {editing && (
        <PasswordEditor
          entry={editing === "new" ? undefined : editing}
          applications={applications}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void client.invalidateQueries({ queryKey });
          }}
        />
      )}
    </>
  );
}
