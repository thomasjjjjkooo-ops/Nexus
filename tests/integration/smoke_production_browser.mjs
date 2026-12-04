import { Buffer } from "node:buffer";
import process from "node:process";
import { X509Certificate, createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import assert from "node:assert/strict";
import { chromium } from "@playwright/test";

const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const {
  console: origin,
  idp,
  certificate,
  viewerPassword,
  app,
} = JSON.parse(Buffer.concat(input));
const key = new X509Certificate(await readFile(certificate)).publicKey;
const hash = createHash("sha256")
  .update(key.export({ type: "spki", format: "der" }))
  .digest("base64");
const browser = await chromium.launch({
  args: [
    `--ignore-certificate-errors-spki-list=${hash}`,
    `--host-resolver-rules=MAP ${idp} 127.0.0.1`,
    "--no-proxy-server",
  ],
});
try {
  const page = await browser.newPage({ locale: "en-US" });
  await page.goto(origin);
  await page
    .getByRole("link", { name: "Sign in with your identity provider" })
    .click();
  await page.locator("#username").fill("production-viewer");
  await page.locator("#password").fill(viewerPassword);
  await page.locator("#kc-login").click();
  await page.getByRole("heading", { name: "Overview" }).waitFor();
  assert.equal(await page.getByText("production-viewer").count(), 1);
  assert.equal(
    await page.getByRole("button", { name: "Network rules" }).count(),
    0,
  );
  await page.getByRole("button", { name: "Applications" }).click();
  await page.getByText("Production fixture 000").waitFor();
  assert.equal(
    await page.getByRole("button", { name: "Register application" }).count(),
    0,
  );
  const denied = await page.evaluate(async (id) => {
    const response = await globalThis.fetch("/api/v1/apps/" + id, {
      method: "DELETE",
      headers: { "X-Nexus-Request": "1" },
    });
    return response.status;
  }, app);
  assert.equal(denied, 403);
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
} finally {
  await browser.close();
}
