import { expect, test } from "@playwright/test";

test("renders host and GPU historical time-series trend charts across windows", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(
    page.getByRole("heading", { name: "Host & node resource trends" }),
  ).toBeVisible();
  await expect(
    page.getByRole("img", { name: "Host & node resource trends" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "24 hours" }).click();
  await expect(page.getByRole("button", { name: "24 hours" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  // Navigate to GPU & tasks and check GPU trend chart
  await page.getByRole("button", { name: "GPU & tasks", exact: true }).click();
  await expect(page).toHaveURL(/\/gpu$/);
  await expect(page.getByText("Radeon RX 7900 XTX · AMD ROCm")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "GPU telemetry trends" }),
  ).toBeVisible();
  await expect(
    page.getByRole("img", { name: "GPU telemetry trends" }),
  ).toBeVisible();
  await expect(page.getByText("64.0%")).toBeVisible();

  // Switch to Simplified Chinese
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "GPU 遥测历史曲线" }),
  ).toBeVisible();
});
