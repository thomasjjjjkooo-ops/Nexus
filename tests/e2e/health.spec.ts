import { expect, test } from "@playwright/test";

const healthPath = "/api/v1/health";

test("shows readiness from the live API through the web proxy", async ({
  page,
  request,
}) => {
  const response = await request.get(healthPath);
  expect(response.status()).toBe(200);
  expect(await response.json()).toEqual({ status: "ok", database: "ready" });

  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Control plane" }),
  ).toBeVisible();
  const brandLogo = page.locator("img.brand-mark");
  await expect(brandLogo).toBeVisible();
  expect(
    await brandLogo.evaluate(
      (img: HTMLImageElement) => img.complete && img.naturalWidth > 0,
    ),
  ).toBe(true);
  await expect(
    page.locator('link[rel="icon"][href="/favicon.ico"]'),
  ).toHaveCount(1);
  for (const assetPath of [
    "/favicon.ico",
    "/favicon-32x32.png",
    "/apple-touch-icon.png",
    "/site.webmanifest",
  ]) {
    const assetResponse = await request.get(assetPath);
    expect(assetResponse.status()).toBe(200);
  }
  await expect(page.getByRole("status")).toContainText("Operational");
  await expect(page.locator("time")).toHaveAttribute("datetime", /T/);
});

test("shows a connection failure and can refresh against the live API", async ({
  page,
}) => {
  await page.route(healthPath, (route) => route.abort("connectionfailed"));
  await page.goto("/");
  await expect(page.getByRole("status")).toContainText("Unavailable");

  await page.unroute(healthPath);
  await page.getByRole("button", { name: "Refresh status" }).click();
  await expect(page.getByRole("status")).toContainText("Operational");
});
