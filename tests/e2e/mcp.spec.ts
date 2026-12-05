import { expect, test } from "@playwright/test";

test("MCP gateway registers server, probes tools, issues scoped token, and revokes", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Registered apps" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "MCP gateway", exact: true }).click();
  await expect(page).toHaveURL(/\/mcp$/);
  await expect(page.getByText("http://127.0.0.1:18002/mcp")).toBeVisible();

  await page.getByRole("button", { name: "Register MCP server" }).click();
  await page.getByLabel("Server name").fill("E2E Docs MCP");
  await page.getByLabel("Endpoint URL").fill("http://127.0.0.1:18002/mcp");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText("E2E Docs MCP").first()).toBeVisible();
  await page.getByRole("button", { name: "Probe" }).click();

  await expect(page.getByText("Healthy")).toBeVisible();
  await expect(page.getByText("v2025-03-26")).toBeVisible();
  await page.getByText("Tools (2)").click();
  await expect(page.getByText("query_docs")).toBeVisible();
  await expect(page.getByText("list_projects")).toBeVisible();

  await page.getByLabel("Application / client name").fill("Cursor E2E");
  await page.getByLabel("E2E Docs MCP").check();
  await page.getByRole("button", { name: "Issue client token" }).click();

  await expect(page.getByText(/nxm_/).first()).toBeVisible();
  await expect(page.getByText(/"mcpServers"/)).toBeVisible();
  await expect(page.getByText("Cursor E2E")).toBeVisible();

  await page.getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByText("Revoked")).toBeVisible();

  // Switch to Simplified Chinese
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "MCP 网关" }).first(),
  ).toBeVisible();
  await expect(page.getByText("应用客户端令牌")).toBeVisible();
});
