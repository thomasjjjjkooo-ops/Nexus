import { expect, test } from "@playwright/test";

test("opens global Ctrl+K command palette, navigates pages, switches theme/language, and supports pinyin", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();

  // Open via Ctrl+K keyboard shortcut.
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Command palette" });
  await expect(dialog).toBeVisible();
  const input = dialog.getByRole("combobox");
  await expect(input).toBeFocused();

  // Search for MCP gateway and press Enter to navigate.
  await input.fill("MCP");
  await expect(
    dialog.getByRole("option", { name: /MCP gateway/ }),
  ).toBeVisible();
  await expect(input).toHaveAttribute(
    "aria-activedescendant",
    "cmd-opt-nav-mcpGateway",
  );
  await input.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(
    page.getByRole("heading", { name: "MCP gateway", exact: true }),
  ).toBeVisible();
  expect(new URL(page.url()).pathname).toBe("/mcp");

  // Open via sidebar trigger, navigate with ArrowDown, and close with Escape.
  await page.getByRole("button", { name: /Quick jump/ }).click();
  await expect(dialog).toBeVisible();
  const firstSelected = await input.getAttribute("aria-activedescendant");
  await input.press("ArrowDown");
  const secondSelected = await input.getAttribute("aria-activedescendant");
  expect(secondSelected).not.toBe(firstSelected);
  await input.press("Escape");
  await expect(dialog).toBeHidden();

  // Switch theme to Dark via command palette.
  await page.keyboard.press("Control+k");
  await expect(dialog).toBeVisible();
  await input.fill("Theme: Dark");
  await input.press("Enter");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  // Switch language to Simplified Chinese via command palette.
  await page.keyboard.press("Control+k");
  await expect(dialog).toBeVisible();
  await input.fill("简体中文");
  await input.press("Enter");
  await expect(
    page.getByRole("heading", { name: "MCP 网关", exact: true }),
  ).toBeVisible();

  // Navigate to Audit log using pinyin search in Chinese mode.
  await page.keyboard.press("Control+k");
  const zhDialog = page.getByRole("dialog", { name: "全局命令面板" });
  await expect(zhDialog).toBeVisible();
  const zhInput = zhDialog.getByRole("combobox");
  await zhInput.fill("shenji");
  await expect(
    zhDialog.getByRole("option", { name: /审计日志/ }),
  ).toBeVisible();
  await zhInput.press("Enter");
  await expect(
    page.getByRole("heading", { name: "审计日志", exact: true }),
  ).toBeVisible();
  expect(new URL(page.url()).pathname).toBe("/audit");
});
