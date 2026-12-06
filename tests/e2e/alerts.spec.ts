import { expect, test } from "@playwright/test";

test("manages alert channels, test push, alert rules, evaluation, and bilingual UI", async ({
  page,
}) => {
  await page.goto("/alerts");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(
    page.getByRole("heading", { name: "Alerts", exact: true }),
  ).toBeVisible();

  // Add allowlisted webhook channel and verify channel-specific adaptation
  await page.getByRole("button", { name: "Add channel" }).click();
  await page.getByLabel("Channel type").selectOption("discord");
  await expect(page.getByLabel("Discord Webhook URL")).toBeVisible();
  await expect(page.getByLabel("Bot display name (optional)")).toBeVisible();
  await expect(
    page.getByLabel("Signing secret / Bearer token (optional)"),
  ).toHaveCount(0);

  await page.getByLabel("Channel type").selectOption("telegram");
  await expect(page.getByLabel("Telegram Bot API base URL")).toBeVisible();
  await expect(page.getByLabel("Bot token")).toBeVisible();

  await page.getByLabel("Channel type").selectOption("webhook");
  await page.getByLabel("Channel name").fill("E2E Ops Webhook");
  await page
    .getByLabel("Webhook URL")
    .fill("http://127.0.0.1:18001/hook");
  await page
    .getByLabel("Signing secret / Bearer token (optional)")
    .fill("e2e-webhook-secret");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText("E2E Ops Webhook")).toBeVisible();
  await expect(page.getByText("Secret saved")).toBeVisible();

  // Trigger test push and verify Sent delivery record appears
  await page.getByRole("button", { name: "Send test" }).click();
  await expect(
    page.getByText("Test notification · E2E Ops Webhook"),
  ).toBeVisible();

  // Add an alert rule linked to the channel
  await page.getByRole("button", { name: "Add rule" }).click();
  await page.getByLabel("Rule name").fill("High CPU Alert");
  await page.getByLabel("Trigger event").selectOption("cpu_high");
  await page.getByLabel("Threshold (optional)").fill("0");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("High CPU Alert")).toBeVisible();

  // Run rule evaluation now
  await page.getByRole("button", { name: "Evaluate rules now" }).click();
  await expect(page.getByText(/Evaluation complete/)).toBeVisible();
  await expect(page.getByText("High host CPU usage")).toBeVisible();

  // Switch to Chinese and verify localized headings
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "告警通知", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "通知渠道", exact: true }),
  ).toBeVisible();
});
