import { expect, test } from "@playwright/test";

test("preserves routes across reload, switches language and theme, and renders AI and network views", async ({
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
    page.getByRole("heading", { name: "Model gateway" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Workflows", exact: true }).click();
  await expect(page).toHaveURL(/\/workflows$/);
  await page.reload();
  await expect(page).toHaveURL(/\/workflows$/);
  await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();

  await page
    .getByRole("button", { name: "Network rules", exact: true })
    .click();
  await expect(page).toHaveURL(/\/network$/);
  await expect(
    page.getByText(/Enable the network Compose profile/),
  ).toBeVisible();

  await page.getByLabel("Theme").selectOption("dark");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(page.getByRole("heading", { name: "网络规则" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "网络规则" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});
