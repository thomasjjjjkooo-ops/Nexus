import { expect, test } from "@playwright/test";

test("governs local users, sessions, TOTP MFA setup, and bilingual security console", async ({
  page,
}) => {
  await page.goto("/security");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(
    page.getByRole("heading", { name: "Security", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", {
      name: "Two-factor authentication (TOTP MFA)",
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.getByText("Current", { exact: true })).toBeVisible();

  // Start MFA setup and verify Base32 secret & otpauth URI are rendered.
  await page
    .getByRole("button", { name: "Set up authenticator", exact: true })
    .click();
  await expect(page.getByTestId("totp-secret")).toBeVisible();
  await expect(
    page.getByText(/otpauth:\/\/totp\/Nexus:nexus-e2e/),
  ).toBeVisible();

  // Create a local operator account and disable it.
  const usersPanel = page.locator("section", {
    has: page.getByRole("heading", {
      name: "Local user accounts",
      exact: true,
    }),
  });
  await usersPanel.getByLabel("Username", { exact: true }).fill("ops-e2e");
  await usersPanel
    .getByLabel("Password (min 12 chars)", { exact: true })
    .fill("ops-e2e-strong-pass-123");
  await usersPanel
    .getByRole("button", { name: "Create user", exact: true })
    .click();

  const opsRow = usersPanel.getByRole("row", { name: /ops-e2e/ });
  await expect(opsRow).toBeVisible();
  await opsRow.getByRole("button", { name: "Disable", exact: true }).click();
  await expect(opsRow.getByText("Disabled", { exact: true })).toBeVisible();

  // Verify Simplified Chinese parity.
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "账户与安全", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "双因素认证（TOTP MFA）", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "活跃会话治理", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "本地用户管理", exact: true }),
  ).toBeVisible();
});
