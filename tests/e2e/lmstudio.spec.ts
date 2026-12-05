import { expect, test } from "@playwright/test";

test("manages LM Studio instances, advanced model loading, downloads, and native inference", async ({
  page,
}) => {
  await page.goto("/lmstudio");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "LM Studio", exact: true }),
  ).toBeVisible();

  await page.getByLabel("Name").fill("Local LM Studio");
  await page.getByLabel("Server URL").fill("http://127.0.0.1:18002");
  await page.getByRole("button", { name: "Register LM Studio" }).click();

  await expect(
    page.getByRole("heading", { name: "Local LM Studio" }),
  ).toBeVisible();
  await expect(page.getByText(/Native v1 API/)).toBeVisible();
  await expect(
    page.locator(".lms-model-card").getByText("Qwen3 8B Instruct"),
  ).toBeVisible();

  try {
    // Load model with advanced parameters and verify active instance row
    await page.getByRole("button", { name: "Advanced load" }).click();
    await page
      .locator(".lms-inline-form input[name='context_length']")
      .fill("16384");
    await page
      .locator(".lms-inline-form select[name='flash_attention']")
      .selectOption("true");
    await page.getByRole("button", { name: "Load model", exact: true }).click();

    await expect(page.getByText("Model loaded")).toBeVisible();
    await expect(
      page.locator(".lms-instance-row").getByText("qwen/qwen3-8b#1"),
    ).toBeVisible();

    // Unload loaded instance
    await page.getByRole("button", { name: "Unload" }).click();
    await expect(
      page.locator(".lms-instance-row").getByText("qwen/qwen3-8b#1"),
    ).toHaveCount(0);

    // Trigger model download and verify tracked job appears
    await page
      .getByLabel("Model identifier or Hugging Face repo")
      .fill("ibm/granite-4-micro");
    await page.getByLabel("Quantization (optional)").fill("Q4_K_M");
    await page.getByRole("button", { name: "Download model" }).click();
    await expect(page.getByText("ibm/granite-4-micro")).toBeVisible();

    // Run native stateful inference with reasoning & telemetry
    await page.getByLabel("Reasoning effort").selectOption("medium");
    await page.getByLabel("Prompt", { exact: true }).fill("Ping LM Studio");
    await page.getByRole("button", { name: "Run inference" }).click();

    await expect(page.getByText("Local LM Studio is ready.")).toBeVisible();
    await expect(page.getByText("72.5 tok/s")).toBeVisible();
    await expect(page.getByText(/Active thread:/)).toBeVisible();

    // Switch to Simplified Chinese and verify localization
    await page.getByLabel("Language").selectOption("zh-CN");
    await expect(
      page.getByRole("heading", { name: "模型清单与生命周期" }),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "原生推理与测速工作台" }),
    ).toBeVisible();
  } finally {
    const listed = await page.request.get("/api/v1/ai/lmstudio/instances");
    if (listed.ok()) {
      const items = (await listed.json()) as { id: string }[];
      for (const item of items) {
        await page.request.delete(`/api/v1/ai/lmstudio/instances/${item.id}`, {
          headers: { "X-Nexus-Request": "1" },
        });
      }
    }
  }
});
