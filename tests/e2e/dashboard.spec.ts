import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

async function register(page: Page, name: string, path: string) {
  await page.getByRole("button", { name: "Register application" }).click();
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Web UI URL").fill("http://127.0.0.1:18001/" + path);
  await page
    .getByLabel("Health check URL")
    .fill("http://127.0.0.1:18001/" + path);
  await page.getByRole("button", { name: "Save", exact: true }).click();
}

test("signs in, registers services, and keeps the dashboard usable when a service fails", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "System resources" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "CPU" })).toBeVisible();
  await page.getByRole("button", { name: "Applications", exact: true }).click();
  await register(page, "Ready fixture", "ready");
  const ready = page.getByRole("row", { name: /Ready fixture/ });
  await expect(ready.getByText("Healthy", { exact: true })).toBeVisible();
  await expect(ready.getByRole("link", { name: "Open" })).toHaveAttribute(
    "href",
    "http://127.0.0.1:18001/ready",
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(ready.getByRole("link", { name: "Open" })).toBeInViewport();
  await page.setViewportSize({ width: 1280, height: 720 });
  await register(page, "Offline fixture", "down");
  await expect(
    page
      .getByRole("row", { name: /Offline fixture/ })
      .getByText("Unhealthy", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "System resources" }),
  ).toBeVisible();
  await expect(ready).toBeVisible();
  await page.reload();
  await expect(ready).toBeVisible();
  await page.getByRole("button", { name: "Audit log" }).click();
  await expect(
    page.getByRole("row", { name: /app.register.*Offline fixture/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
});
