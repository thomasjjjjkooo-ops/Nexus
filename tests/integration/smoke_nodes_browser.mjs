import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const config = JSON.parse(readFileSync(0, "utf8"));
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ locale: "en-US" });
  await page.goto(config.url + "/nodes");
  await page.getByLabel("Username").fill(config.account.username);
  await page.getByLabel("Password").fill(config.account.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Registered nodes" }).waitFor();
  await page.getByRole("button", { name: "View Linux audit node" }).click();
  const managed = page
    .getByRole("listitem")
    .filter({ hasText: config.container });
  await managed.getByRole("button", { name: "Logs", exact: true }).click();
  await page
    .locator("pre")
    .filter({ hasText: config.marker })
    .waitFor({ timeout: 20000 });
} finally {
  await browser.close();
}
