import { expect, test } from "@playwright/test";
import type { components } from "@nexus/contracts";

type Schema = components["schemas"];

test("manages OpenList instances, storage health, tasks, WebDAV guides and read-only files", async ({
  page,
}) => {
  const now = Math.floor(Date.now() / 1000);
  const instances: Schema["OpenListInstanceView"][] = [];
  const storages: Schema["OpenListStorageView"][] = [
    {
      id: 1,
      mount_path: "/onedrive",
      driver: "Onedrive",
      status: "work",
      healthy: true,
      disabled: false,
      remark: "Primary cloud",
      modified: "2026-12-06T00:00:00Z",
      order: 0,
    },
    {
      id: 2,
      mount_path: "/gdrive",
      driver: "GoogleDrive",
      status: "token expired",
      healthy: false,
      disabled: false,
      remark: "Reauth needed",
      modified: "2026-12-06T00:00:00Z",
      order: 1,
    },
  ];
  const tasks: Schema["OpenListTaskView"][] = [
    {
      id: "dl-1",
      kind: "offline_download",
      name: "qwen.gguf",
      state: "failed",
      status: "error",
      progress: 35,
      error: "timeout",
      done: false,
    },
  ];
  let retried = false;

  await page.route(/\/api\/v1\/openlist(?:\/.*)?$/, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const pathname = url.pathname;
    if (req.method() === "GET" && pathname === "/api/v1/openlist/instances") {
      await route.fulfill({
        json: {
          allowed_targets: ["http://127.0.0.1:5244"],
          poll_interval_seconds: 60,
          instances,
        },
      });
      return;
    }
    if (req.method() === "POST" && pathname === "/api/v1/openlist/instances") {
      expect(req.headers()["x-nexus-request"]).toBe("1");
      const body = req.postDataJSON() as Schema["OpenListInstanceInput"];
      const created: Schema["OpenListInstanceView"] = {
        id: "11111111-1111-4111-8111-111111111111",
        name: body.name,
        base_url: body.base_url,
        webdav_url: `${body.base_url}/dav`,
        auth_mode: body.auth_mode ?? "token",
        username: body.username ?? "admin",
        has_secret: true,
        poll_enabled: body.poll_enabled ?? true,
        last_checked_at: null,
        last_status: null,
        last_error: null,
        storage_total: 0,
        storage_healthy: 0,
        storage_unhealthy: 0,
        unhealthy_mounts: [],
        created_at: now,
        updated_at: now,
      };
      instances.push(created);
      await route.fulfill({ status: 201, json: created });
      return;
    }
    if (req.method() === "POST" && pathname.endsWith("/check")) {
      instances[0] = {
        ...instances[0],
        last_checked_at: now,
        last_status: "degraded",
        last_error: "/gdrive: token expired",
        storage_total: 2,
        storage_healthy: 1,
        storage_unhealthy: 1,
        unhealthy_mounts: ["/gdrive"],
      };
      await route.fulfill({
        json: {
          instance: instances[0],
          reachable: true,
          latency_ms: 14,
          storages,
          alerts_triggered: 1,
        },
      });
      return;
    }
    if (req.method() === "GET" && pathname.endsWith("/storages")) {
      await route.fulfill({ json: storages });
      return;
    }
    if (req.method() === "GET" && pathname.endsWith("/tasks")) {
      await route.fulfill({ json: tasks });
      return;
    }
    if (req.method() === "POST" && pathname.endsWith("/retry")) {
      retried = true;
      await route.fulfill({ status: 204 });
      return;
    }
    if (req.method() === "GET" && pathname.endsWith("/webdav")) {
      await route.fulfill({
        json: {
          instance_id: instances[0].id,
          webdav_url: "http://127.0.0.1:5244/dav",
          username_hint: "admin",
          guides: [
            {
              client: "macOS Finder",
              endpoint: "http://127.0.0.1:5244/dav",
              instructions:
                "Finder -> Connect to Server -> http://127.0.0.1:5244/dav",
            },
          ],
        },
      });
      return;
    }
    if (req.method() === "GET" && pathname.endsWith("/files")) {
      const path = url.searchParams.get("path") ?? "/";
      if (path === "/") {
        await route.fulfill({
          json: [
            {
              name: "models",
              size: 0,
              is_dir: true,
              modified: "2026-12-06T00:00:00Z",
              type: 1,
            },
          ],
        });
      } else {
        await route.fulfill({
          json: [
            {
              name: "qwen.gguf",
              size: 4096,
              is_dir: false,
              modified: "2026-12-06T00:00:00Z",
              type: 0,
            },
          ],
        });
      }
      return;
    }
    await route.fulfill({ status: 204 });
  });

  await page.goto("/openlist");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "OpenList", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Add instance" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Home OpenList");
  await page
    .getByLabel("API base URL (allowlisted)")
    .fill("http://127.0.0.1:5244");
  await page
    .getByLabel("API token", { exact: true })
    .fill("openlist-token-fixture");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(
    page.getByRole("button", { name: "Home OpenList" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByText("1 alert(s) dispatched")).toBeVisible();
  await expect(page.getByText("/onedrive")).toBeVisible();
  await expect(page.getByText("token expired", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Retry" }).click();
  await expect.poll(() => retried).toBe(true);

  await expect(page.getByText("macOS Finder")).toBeVisible();
  await page.getByRole("button", { name: /models/ }).click();
  await expect(page.getByText("qwen.gguf").last()).toBeVisible();
});
