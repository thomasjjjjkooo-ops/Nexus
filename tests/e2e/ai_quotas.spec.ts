import { expect, test } from "@playwright/test";

test("manages AI client key quotas and displays cost & usage trends", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Registered apps" }),
  ).toBeVisible();

  await page
    .getByRole("button", { name: "Model gateway", exact: true })
    .click();
  await expect(page).toHaveURL(/\/ai-gateway$/);
  await expect(
    page.getByRole("heading", { name: "Cost & usage trends" }),
  ).toBeVisible();

  // Create an application key with daily token limit and USD budget
  const keysPanel = page
    .locator("section.panel")
    .filter({ has: page.getByRole("heading", { name: "Application keys" }) });
  await keysPanel.getByLabel("Name").fill("Budgeted Client");
  await keysPanel.getByLabel("Daily token limit").fill("250000");
  await keysPanel.getByLabel("Daily budget (USD)").fill("2.50");
  await keysPanel.getByRole("button", { name: "Create key" }).click();

  await expect(keysPanel.getByText("Budgeted Client")).toBeVisible();
  await expect(keysPanel.getByText("0 / 250,000")).toBeVisible();
  await expect(keysPanel.getByText("$0.00 / $2.50")).toBeVisible();

  // Edit quota inline
  await keysPanel.getByRole("button", { name: "Edit quota" }).first().click();
  await keysPanel.getByLabel("Daily budget (USD)").fill("10.00");
  await keysPanel.getByRole("button", { name: "Save" }).click();
  await expect(keysPanel.getByText("$0.00 / $10.00")).toBeVisible();

  // Switch trend window and verify bilingual support
  await page.getByRole("button", { name: "24h", exact: true }).click();
  await page.getByRole("button", { name: "30d", exact: true }).click();

  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "费用与用量趋势" }),
  ).toBeVisible();
  await expect(page.getByText("今日 Token")).toBeVisible();
});
