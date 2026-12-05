import { expect, test } from "@playwright/test";

test("filters audit log by action prefix, outcome, and exports JSON/CSV", async ({
  page,
}) => {
  await page.goto("/audit");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(
    page.getByRole("heading", { name: "Audit log", exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/Showing 1–\d+ of \d+ events/)).toBeVisible();

  // Filter by auth. prefix and success outcome.
  await page.getByLabel("Action group").selectOption("auth.");
  await page.getByLabel("Outcome").selectOption("success");
  await expect(page.getByText("auth.login").first()).toBeVisible();

  // Verify CSV & JSON export endpoints succeed with active session cookie.
  const csvRes = await page.request.get(
    "/api/v1/audit/export?format=csv&action_prefix=auth.",
  );
  expect(csvRes.status()).toBe(200);
  expect(csvRes.headers()["content-type"]).toContain("text/csv");
  expect(await csvRes.text()).toContain("auth.login");

  const jsonRes = await page.request.get(
    "/api/v1/audit/export?format=json&action_prefix=auth.",
  );
  expect(jsonRes.status()).toBe(200);
  const rows = (await jsonRes.json()) as Array<{ action: string }>;
  expect(rows.some((r) => r.action === "auth.login")).toBe(true);

  // Switch language to Simplified Chinese.
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "审计日志", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("导出 CSV", { exact: true })).toBeVisible();
  await expect(page.getByText("导出 JSON", { exact: true })).toBeVisible();
});
