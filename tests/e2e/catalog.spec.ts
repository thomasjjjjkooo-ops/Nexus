import { expect, test } from "@playwright/test";

test("shows pinned templates and a Compose preview while withholding deployment without Docker", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: "Catalog", exact: true }).click();
  const caddy = page
    .getByRole("article")
    .filter({ has: page.getByRole("heading", { name: "Caddy", exact: true }) });
  await caddy.getByRole("button", { name: "Configure" }).click();
  await page
    .getByRole("combobox", { name: "Version", exact: true })
    .selectOption("2.10.2");
  await page.getByRole("spinbutton").fill("18085");
  await page.getByRole("button", { name: "Check and preview" }).click();
  await expect(
    page.getByRole("heading", { name: "Deployment plan" }),
  ).toBeVisible();
  await expect(page.locator("pre")).toContainText("18085");
  await expect(page.locator("pre")).toContainText("@sha256:");
  await expect(page.locator("pre")).toContainText("caddy:2.10.2-alpine");
  await expect(
    page.getByRole("button", { name: "Deploy", exact: true }),
  ).toBeDisabled();
});
