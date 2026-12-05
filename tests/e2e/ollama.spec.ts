import { expect, test } from "@playwright/test";

test("manages Ollama instances, model load/unload, pull, and bilingual UI", async ({
  page,
}) => {
  await page.goto("/ollama");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(
    page.getByRole("heading", { name: "Ollama", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Add Ollama instance" }).click();
  await page.getByLabel("Instance name").fill("E2E Ollama");
  await page.getByLabel("Ollama base URL").fill("http://127.0.0.1:18002");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText("0.6.5")).toBeVisible();
  await expect(page.getByText("qwen3:8b")).toBeVisible();

  // Load model into VRAM and then unload
  await page.getByRole("button", { name: "Load", exact: true }).click();
  await expect(page.getByText("Running", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Unload", exact: true }).click();
  await expect(page.getByText("On disk", { exact: true })).toBeVisible();

  // Pull a new model
  await page.getByLabel("Pull model").fill("llama3.2:latest");
  await page.getByRole("button", { name: "Pull model" }).click();
  await expect(page.getByText("llama3.2:latest").first()).toBeVisible();

  // Switch to Chinese and verify localization
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "Ollama 实例", exact: true }),
  ).toBeVisible();
});
