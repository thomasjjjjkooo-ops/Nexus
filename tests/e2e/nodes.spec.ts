import { expect, test } from "@playwright/test";

test("toggles node maintenance mode and exposes remote container pause and resume controls", async ({
  page,
}) => {
  await page.goto("/nodes");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page.getByText("GPU Edge Node")).toBeVisible();
  await page.getByRole("button", { name: "View GPU Edge Node" }).click();

  await expect(
    page.getByRole("heading", { name: "GPU Edge Node" }),
  ).toBeVisible();
  await expect(page.getByText(/Update available \(v1\.1\.0\)/)).toBeVisible();

  // Enter maintenance mode with a reason.
  await page.getByRole("button", { name: "Enter maintenance" }).click();
  await page
    .getByLabel("Maintenance reason (optional)")
    .fill("Scheduled GPU maintenance");
  await page.getByRole("button", { name: "Confirm maintenance" }).click();

  await expect(page.getByText("Drained (safe for maintenance)")).toBeVisible();
  await expect(
    page.getByText("Scheduling paused: Scheduled GPU maintenance"),
  ).toBeVisible();

  // Switch to Simplified Chinese and verify localization.
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(page.getByText("已排空（可安全维护）")).toBeVisible();
  await expect(page.getByRole("button", { name: "恢复调度" })).toBeVisible();

  // Resume scheduling.
  await page.getByRole("button", { name: "恢复调度" }).click();
  await expect(page.getByText("已排空（可安全维护）")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "进入维护模式" }),
  ).toBeVisible();

  // Verify pause/resume container buttons based on container state and queue a pause operation.
  const runningRow = page.locator("li", { hasText: "worker-running" });
  const pausedRow = page.locator("li", { hasText: "worker-paused" });
  await expect(runningRow).toContainText("CPU 34.5%");
  await expect(runningRow).toContainText("512 MiB / 2 GiB");
  await expect(runningRow.getByRole("button", { name: "暂停" })).toBeVisible();
  await expect(runningRow.getByRole("button", { name: "恢复" })).toHaveCount(0);
  await expect(pausedRow.getByRole("button", { name: "恢复" })).toBeVisible();
  await expect(pausedRow.getByRole("button", { name: "暂停" })).toHaveCount(0);

  await runningRow.getByRole("button", { name: "暂停" }).click();
  await expect(page.getByText("暂停 · 排队中").first()).toBeVisible();
});
