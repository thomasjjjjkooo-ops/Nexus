import { expect, test } from "@playwright/test";

test("creates, verifies, schedules, and syncs encrypted backups with bilingual UI", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Registered apps" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Backups", exact: true }).click();
  await expect(page).toHaveURL(/\/backups$/);
  await expect(page.getByText("Encryption key configured")).toBeVisible();

  // Create encrypted snapshot and verify it
  await page.getByRole("button", { name: "Create encrypted backup" }).click();
  await expect(page.getByText("nexus-backup-")).toBeVisible();
  await page.getByRole("button", { name: "Verify" }).first().click();
  await expect(page.getByText("Verified", { exact: true })).toBeVisible();

  // Add a schedule with allowlisted WebDAV sync and run it now
  await page.getByRole("button", { name: "Add schedule" }).click();
  await page.getByLabel("Schedule name").fill("Daily Lab Sync");
  await page.getByLabel("Interval (hours)").fill("12");
  await page.getByLabel("Retention count").fill("3");
  await page.getByLabel("Remote target type").selectOption("webdav");
  await page
    .getByLabel("Remote base URL (allowlisted)")
    .fill("http://127.0.0.1:18001/dav");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText("Daily Lab Sync")).toBeVisible();
  await page.getByRole("button", { name: "Run now" }).first().click();
  await expect(page.getByText("Synced", { exact: true })).toBeVisible();

  // Switch to Chinese and verify labels
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "备份管理" }).first(),
  ).toBeVisible();
  await expect(page.getByText("备份密钥已就绪")).toBeVisible();
  await expect(page.getByText("已同步")).toBeVisible();
});
