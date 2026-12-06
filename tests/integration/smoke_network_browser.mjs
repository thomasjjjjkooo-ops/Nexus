import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const config = JSON.parse(readFileSync(0, "utf8"));
const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ locale: "en-US" });
  await page.goto(config.url);
  await page.getByLabel("Username").fill(config.account.username);
  await page.getByLabel("Password").fill(config.account.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page
    .getByRole("button", { name: "Network rules", exact: true })
    .click();
  if (config.egress) {
    const egress = page.locator("section", {
      has: page.getByRole("heading", { name: "Quick application egress" }),
    });
    await egress.getByLabel("App to configure").selectOption("code-server");
    await egress.getByLabel("Egress preset").selectOption("direct");
    await egress
      .getByRole("button", { name: "Stage application egress" })
      .click();
    await page.getByRole("button", { name: "Review changes" }).click();
    await page
      .locator("pre")
      .filter({ hasText: '"outbound": "direct"' })
      .waitFor();
    await page.getByRole("button", { name: "Apply configuration" }).click();
    await page.getByText("Active revision 3", { exact: true }).waitFor();
  } else {
    const ingress = page
      .locator("section")
      .filter({ has: page.getByRole("heading", { name: "Ingress routes" }) });
    await ingress.getByLabel("Domain", { exact: true }).fill(config.domain);
    await ingress.getByLabel("Target service").selectOption("origin");
    await ingress.getByLabel("TLS mode").selectOption("http");
    await ingress.getByRole("button", { name: "Save to draft" }).click();
    const appAccess = page.locator("section", {
      has: page.getByRole("heading", { name: "Quick app access" }),
    });
    await appAccess.getByLabel("App to publish").selectOption("comfy");
    await appAccess
      .getByRole("button", { name: "Stage app access rule" })
      .click();
    await page.getByRole("button", { name: "Review changes" }).click();
    await page
      .locator("pre")
      .filter({ hasText: "reverse_proxy http://network-origin:8080" })
      .waitFor();
    await page.getByRole("button", { name: "Apply configuration" }).click();
    await page.getByText("Active revision 1", { exact: true }).waitFor();
  }
} finally {
  await browser.close();
}
