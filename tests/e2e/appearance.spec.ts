import { expect, test } from "@playwright/test";

test("customizes console appearance with presets, tokens, live preview, safe mode, and persistence", async ({
  page,
}) => {
  await page.goto("/appearance");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "Appearance", exact: true }),
  ).toBeVisible();

  // Select built-in Ocean Cobalt preset and verify live preview updates computed CSS variable immediately
  await page.getByRole("button", { name: /Ocean Cobalt/ }).click();
  await expect
    .poll(() =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement)
          .getPropertyValue("--accent")
          .trim(),
      ),
    )
    .toMatch(/#1d4ed8|#60a5fa/i);

  // Verify quick visual tokens generator writes a managed token block into CSS
  await page.getByText("Quick visual tokens").click();
  await page.getByRole("button", { name: "Sync tokens to CSS" }).click();
  const editor = page.getByRole("textbox", { name: "Custom CSS" });
  await expect(editor).toHaveValue(/nexus-tokens:start/);

  // Verify editor rejects unsafe @import rule inline and disables Save
  await editor.fill('@import url("https://evil.example/a.css");');
  await expect(
    page.getByText("External @import rules are blocked for security."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();

  // Apply custom CSS rule and save
  const customRule =
    ":root, :root[data-theme='light'], :root[data-theme='dark'] { --accent: #7c3aed; --accent-fill: #7c3aed; }\n";
  await editor.fill(customRule);
  await expect(page.getByRole("button", { name: "Save" })).toBeEnabled();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Appearance settings saved.")).toBeVisible();

  // Confirm saved CSS loads through a same-origin <link> stylesheet
  await expect(page.locator("link#nexus-custom-css")).toHaveAttribute(
    "href",
    /^\/api\/v1\/appearance\/custom\.css\?v=[0-9a-f]{16}$/,
  );

  // Reload page and confirm custom CSS persists via same-origin stylesheet
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Appearance", exact: true }),
  ).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement)
          .getPropertyValue("--accent")
          .trim(),
      ),
    )
    .toBe("#7c3aed");

  // Verify ?safe-css=1 bypasses custom CSS rendering
  await page.goto("/appearance?safe-css=1");
  await expect(page.getByText(/Safe mode is active/)).toBeVisible();
  await expect(page.locator("link#nexus-custom-css")).toHaveCount(0);
  await expect
    .poll(() =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement)
          .getPropertyValue("--accent")
          .trim(),
      ),
    )
    .not.toBe("#7c3aed");

  // Exit safe mode and confirm custom CSS applies again
  await page.getByRole("button", { name: "Exit safe mode" }).click();
  await expect(page.getByText(/Safe mode is active/)).toHaveCount(0);
  await expect
    .poll(() =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement)
          .getPropertyValue("--accent")
          .trim(),
      ),
    )
    .toBe("#7c3aed");

  // Switch to Chinese and verify localized UI
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "界面自定义", exact: true }),
  ).toBeVisible();

  // Reset to default
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "恢复默认" }).click();
  await expect(
    page.getByText("已清除自定义 CSS 并恢复默认主题。"),
  ).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement)
          .getPropertyValue("--accent")
          .trim(),
      ),
    )
    .not.toBe("#7c3aed");

  // Verify audit trail recorded update and reset
  await page.getByRole("button", { name: "审计日志" }).click();
  await expect(
    page.getByRole("row", { name: /appearance\.update.*custom_css/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("row", { name: /appearance\.reset.*custom_css/ }),
  ).toBeVisible();
});

test("same-origin custom stylesheet and constructable preview respect strict production CSP", async ({
  page,
}) => {
  const cspViolations: string[] = [];
  page.on("console", (msg) => {
    if (msg.text().includes("Content Security Policy")) {
      cspViolations.push(msg.text());
    }
  });

  await page.route("**/__csp-probe", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/html; charset=utf-8",
      headers: {
        "Content-Security-Policy":
          "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
      },
      body: '<!doctype html><html><head><link rel="stylesheet" href="/api/v1/appearance/custom.css"></head><body>ok</body></html>',
    });
  });

  await page.goto("/__csp-probe");
  const accent = await page.evaluate(() => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(":root { --accent: #0f766e; }");
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
    return getComputedStyle(document.documentElement)
      .getPropertyValue("--accent")
      .trim();
  });
  expect(accent).toBe("#0f766e");
  expect(cspViolations).toEqual([]);
});
