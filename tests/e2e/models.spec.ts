import { expect, test } from "@playwright/test";

test("displays multi-node model inventory, detects duplicates, rescans local directories, and switches language", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Registered apps" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Model assets", exact: true }).click();
  await expect(page).toHaveURL(/\/models$/);

  await expect(page.getByText("qwen3-8b.gguf").first()).toBeVisible();
  await expect(page.getByText("GPU Edge Node").first()).toBeVisible();
  await expect(page.getByText("2 copies").first()).toBeVisible();

  // Trigger local rescan
  await page.getByRole("button", { name: "Rescan local directories" }).click();
  await expect(page.getByText(/Local scan complete: 1 files/)).toBeVisible();

  // Filter duplicates only
  await page.getByLabel("Duplicates only").check();
  await expect(page.getByText("qwen3-8b.gguf", { exact: true })).toHaveCount(2);

  // Switch to Chinese
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "模型资产" }).first(),
  ).toBeVisible();
  await expect(page.getByText("按节点存储分布")).toBeVisible();
});
