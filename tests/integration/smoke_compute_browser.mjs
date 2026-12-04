import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const config = JSON.parse(readFileSync(0, "utf8"));
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ locale: "en-US" });
  await page.goto(config.url + "/gpu");
  await page.getByLabel("Username").fill(config.account.username);
  await page.getByLabel("Password").fill(config.account.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page
    .getByText(config.gpuName ?? /^Apple .* · METAL$/, { exact: false })
    .waitFor();
  await page.getByLabel("Compute mode", { exact: true }).selectOption("cpu");
  await page.getByLabel("Input", { exact: true }).fill("Say hello briefly.");
  await page.getByLabel("Output token limit").fill("16");
  const submitted = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/v1/gpu/jobs") &&
      response.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Submit compute task", exact: true })
    .click();
  const response = await submitted;
  if (!response.ok()) throw new Error("Compute submission did not return 202.");
  const job = await response.json();
  await page
    .getByText(job.id + " · Succeeded", { exact: true })
    .waitFor({ timeout: 35000 });
  await page.locator("pre").filter({ hasText: '"outputs"' }).waitFor();
} finally {
  await browser.close();
}
