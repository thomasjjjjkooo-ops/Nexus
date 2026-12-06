import { expect, test } from "@playwright/test";
import type { components } from "@nexus/contracts";

type Schema = components["schemas"];
const hubId = "AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA";
const laptopId =
  "BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB";

test("pairs a SillyTavern device, pauses it, rescans and unpairs it", async ({
  page,
}) => {
  const devices: Schema["SyncDeviceView"][] = [];
  const datasets: Schema["SyncDatasetView"][] = [
    { id: "st-chats", directory: "chats" },
    { id: "st-worlds", directory: "worlds" },
  ];
  await page.route(/\/api\/v1\/tavern-sync(?:\/.*)?$/, async (route) => {
    const request = route.request();
    switch (request.method()) {
      case "GET":
        await route.fulfill({
          json: { configured: true, hub_id: hubId, devices, datasets },
        });
        return;
      case "POST":
        if (request.url().endsWith("/devices")) {
          const body = request.postDataJSON() as Schema["PairSyncDevice"];
          expect(body).toEqual({
            name: "Laptop",
            device_id: laptopId,
            datasets: ["st-chats"],
          });
          devices.push({
            id: body.device_id,
            name: body.name,
            datasets: body.datasets,
            connected: true,
            paused: false,
          });
          datasets[0].state = "idle";
          datasets[0].pending_items = 0;
        }
        break;
      case "PUT":
        devices[0].paused = (
          request.postDataJSON() as Schema["SyncDeviceState"]
        ).paused;
        break;
      case "DELETE":
        devices.pop();
        break;
    }
    expect(request.headers()["x-nexus-request"]).toBe("1");
    await route.fulfill({ status: 204 });
  });

  await page.goto("/tavern-sync");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "SillyTavern sync" }),
  ).toBeVisible();
  await expect(page.getByText(hubId, { exact: true })).toBeVisible();
  await page.getByLabel("Device name").fill("Laptop");
  await page.getByLabel("Syncthing device ID").fill(laptopId.toLowerCase());
  await page.getByRole("checkbox", { name: "worlds", exact: true }).uncheck();
  await page.getByRole("button", { name: "Pair device" }).click();
  await expect(page.getByText("Laptop", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(page.getByText("Paused", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Resume", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Pause", exact: true }),
  ).toBeVisible();

  const scan = page.waitForResponse(
    (response) =>
      response.url().endsWith("/datasets/st-chats/scan") &&
      response.status() === 204,
  );
  await page.getByRole("button", { name: "Rescan chats", exact: true }).click();
  await scan;
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "Unpair", exact: true }).click();
  await expect(page.getByText("Laptop", { exact: true })).toBeHidden();
  await expect(page.getByRole("row", { name: /st-chats/ })).toBeVisible();
});
