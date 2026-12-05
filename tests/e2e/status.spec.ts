import { expect, test } from "@playwright/test";

test("displays visual runtime status with heartbeat bars, latency chart, and incidents", async ({
  page,
}) => {
  await page.goto("/status");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "Status", exact: true }),
  ).toBeVisible();

  const healthyRes = await page.request.post("/api/v1/apps", {
    headers: { "X-Nexus-Request": "1" },
    data: {
      name: "Monitor ready app",
      kind: "external",
      ui_url: "http://127.0.0.1:18001/ready",
      health_url: "http://127.0.0.1:18001/ready",
    },
  });
  expect(healthyRes.status()).toBe(201);
  const healthyApp = (await healthyRes.json()) as { id: string };

  const downRes = await page.request.post("/api/v1/apps", {
    headers: { "X-Nexus-Request": "1" },
    data: {
      name: "Monitor down app",
      kind: "external",
      ui_url: "http://127.0.0.1:18001/down",
      health_url: "http://127.0.0.1:18001/down",
    },
  });
  expect(downRes.status()).toBe(201);
  const downApp = (await downRes.json()) as { id: string };

  try {
    await page.reload();
    await page
      .locator(".status-hero")
      .getByRole("button", { name: "Check now" })
      .click();

    await expect(
      page.getByRole("heading", { name: "Service disruption detected" }),
    ).toBeVisible();

    const readyCard = page.getByRole("button", { name: /Monitor ready app/ });
    const downCard = page.getByRole("button", { name: /Monitor down app/ });
    await expect(readyCard).toBeVisible();
    await expect(downCard).toBeVisible();

    await readyCard.click();
    await expect(
      page.getByRole("heading", { name: "Monitor ready app" }),
    ).toBeVisible();
    await expect(
      page.getByRole("img", { name: "Response time" }),
    ).toBeVisible();
    await expect(
      page.getByText("No incidents recorded in this window."),
    ).toBeVisible();

    await downCard.click();
    await expect(
      page.getByRole("heading", { name: "Monitor down app" }),
    ).toBeVisible();
    await expect(
      page.locator(".status-detail").getByText("Ongoing").first(),
    ).toBeVisible();

    await page.getByRole("button", { name: "7d", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: /Response time · 7d/ }),
    ).toBeVisible();

    await page.getByLabel("Language").selectOption("zh-CN");
    await expect(
      page.getByRole("heading", { name: "运行状态", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "检测到服务中断" }),
    ).toBeVisible();
  } finally {
    await page.request.delete(`/api/v1/apps/${healthyApp.id}`, {
      headers: { "X-Nexus-Request": "1" },
    });
    await page.request.delete(`/api/v1/apps/${downApp.id}`, {
      headers: { "X-Nexus-Request": "1" },
    });
  }
});
