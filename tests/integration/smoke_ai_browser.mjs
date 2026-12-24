import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const config = JSON.parse(readFileSync(0, "utf8"));
const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage();
  const home = await page.goto(config.url, { waitUntil: "domcontentloaded" });
  if (!home?.ok()) {
    throw new Error(`SillyTavern homepage returned HTTP ${home?.status()}.`);
  }
  await page
    .locator("dialog[open]")
    .filter({ hasText: "Welcome to SillyTavern!" })
    .getByText("Save", { exact: true })
    .click({ timeout: 15000 });
  await page.locator("#API-status-top").click({ timeout: 20000 });
  await page.locator("#main_api").selectOption("openai");
  await page.locator("#chat_completion_source").selectOption("custom");
  await page.locator("#custom_api_url_text").fill("http://api:8000/llm/v1");
  await page.locator("#api_key_custom").fill(config.key);
  await page.locator("#custom_model_id").fill(config.model);
  const models = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/backends/chat-completions/status"),
    { timeout: 15000 },
  );
  await page.locator("#api_button_openai").click();
  const listing = await models;
  if (!listing.ok()) {
    throw new Error(
      `SillyTavern model discovery failed (HTTP ${listing.status()}).`,
    );
  }
  await page.locator("#test_api_button").waitFor({ state: "visible" });
  const completion = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/backends/chat-completions/generate") &&
      response.request().method() === "POST",
    { timeout: 45000 },
  );
  await page.locator("#test_api_button").click();
  const response = await completion;
  const output = await response.json();
  if (!response.ok() || !output.choices?.[0]?.message?.content?.trim()) {
    throw new Error(
      `SillyTavern chat completion failed (HTTP ${response.status()}).`,
    );
  }

  const nexus = await browser.newPage({ locale: "en-US" });
  await nexus.goto(config.nexus.url);
  await nexus.getByLabel("Username").fill(config.nexus.account.username);
  await nexus.getByLabel("Password").fill(config.nexus.account.password);
  await nexus.getByRole("button", { name: "Sign in", exact: true }).click();
  await nexus
    .getByRole("button", { name: "Model gateway", exact: true })
    .click();
  for (const client of ["Open WebUI", "SillyTavern"]) {
    const usage = nexus.getByRole("row", {
      name: new RegExp(client + ".*" + config.model),
    });
    await usage.waitFor({ timeout: 10000 });
  }
  await nexus.getByRole("button", { name: "Workflows", exact: true }).click();
  await nexus
    .getByRole("combobox", { name: "Instance", exact: true })
    .selectOption(config.nexus.instance);
  await nexus
    .getByRole("combobox", { name: "Workflow", exact: true })
    .selectOption(config.nexus.workflow);
  await nexus
    .getByRole("button", { name: "Submit workflow", exact: true })
    .click();
  const progress = nexus.getByRole("region", { name: "Live progress" });
  await progress.getByText(/Upstream events [1-9]/).waitFor({ timeout: 45000 });
  const preview = progress.getByRole("img", { name: /^NexusSmoke/ });
  await preview.scrollIntoViewIfNeeded({ timeout: 45000 });
  const dimensions = await preview.evaluate(async (image) => {
    await image.decode();
    return [image.naturalWidth, image.naturalHeight];
  });
  if (dimensions[0] !== 64 || dimensions[1] !== 48) {
    throw new Error(
      "The Nexus workflow preview did not decode to the expected PNG dimensions.",
    );
  }
} finally {
  await browser.close();
}
